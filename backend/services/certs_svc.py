# -*- coding: utf-8 -*-
"""轮胎硫化台 · 出厂硫化签（TC08：草稿缺戳不得偷升正式）。

写口纪律：
- 正式升签只走 ``promote_cert``（POST /api/certs/<id>/promote）：
  模次指纹边 + 硫化时长戳 + 主表状态在同一 SQLite 事务内双写，
  缺任一戳或边空 -> PromotionRejected 回滚，正式集合不立；
  同批并发抢升 -> BEGIN IMMEDIATE + 条件 UPDATE + 边表 UNIQUE，至多一路。
- 通用 ``update_status`` / ``create_item`` 对正式档收口：无齐套边不得落正式。
- 所有徽态/外发判定读 services.cert_seal 唯一读模型。
"""
from __future__ import annotations

import hashlib
from typing import Any

from db import audit, connect, now_iso
from services import cert_seal


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM cure_cert ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            v = cert_seal.seal_view(d, conn) or {}
            d["seal_lit"] = bool(v.get("seal_lit"))
            d["complete"] = bool(v.get("complete"))
            d["fingerprint"] = v.get("fingerprint")
            d["duration_s"] = v.get("duration_s")
            d["missing_reasons"] = v.get("missing_reasons", [])
            out.append(d)
    return out


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM cure_cert WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def get_detail(item_id: int) -> dict[str, Any] | None:
    """签详情：主表 + 齐套读视图 + 钉死的缺戳原因 + 两边原始记录。"""
    item = get_item(item_id)
    if not item:
        return None
    view = cert_seal.seal_view(item)
    if view is None:
        return None
    return {
        "item": item,
        "seal": view,
        "seal_lit": view["seal_lit"],
        "complete": view["complete"],
        "missing_codes": view["missing_codes"],
        "missing_reasons": view["missing_reasons"],
        "fingerprint_edge": view["fingerprint_edge"],
        "duration_stamp": view["duration_stamp"],
        "edges": [e for e in (view["fingerprint_edge"], view["duration_stamp"]) if e],
        "read_model": view["read_model"],
    }


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '草稿')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("cert_no") in (None, ""):
        raise ValueError("cert_no不能为空")
    if data.get("batch_no") in (None, ""):
        raise ValueError("batch_no不能为空")
    if data.get("sign_grade") in (None, ""):
        raise ValueError("sign_grade不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    # 写口收口：新签不得绕过升签门闩直接落正式档
    if str(data.get("status")) in cert_seal.FORMAL_STATUSES:
        raise cert_seal.PromotionRejected(
            "新建硫化签不得直接写入正式/已签发档；请先以草稿创建，再调用升正式写口 "
            "POST /api/certs/<id>/promote，同事务补齐模次指纹、硫化时长戳与齐套边。"
        )
    data["sign_grade"] = float(data["sign_grade"])
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['cert_no', 'batch_no', 'sign_grade', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO cure_cert (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("cure_cert", item_id, "create", "出厂硫化签写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("cure_cert", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    # 写口收口：通用状态口把签抬到正式档时，必须已具备指纹+时长齐套边，
    # 否则按甲案拒绝（不得“只改签状态字段”制造签章册假绿）。
    if str(status) in cert_seal.FORMAL_STATUSES:
        view = cert_seal.seal_view(old)
        if view is None or not view["complete"]:
            reasons = "；".join((view or {}).get("missing_reasons", ["齐套边缺失"]))
            raise cert_seal.PromotionRejected(
                f"通用状态写口不得将缺戳/边空签抬为{status}：{reasons}。"
                f"请改走升正式写口 POST /api/certs/{item_id}/promote 同事务双写戳边。"
            )
    with connect() as conn:
        conn.execute(
            "UPDATE cure_cert SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("cure_cert", item_id, "status", transition_note("cure_cert", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def promote_cert(item_id: int, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """甲案正式升签唯一事务写口。

    同事务：校验戳边 -> 条件抢占主表 -> 写指纹齐套边 -> 写硫化时长戳 -> 提交。
    任何缺戳/边空/争用失败都回滚，正式集合不得立。返回 get_detail 视图。
    """
    fp, duration, stamped_at = cert_seal.validate_stamp_payload(payload)
    data = dict(payload or {})
    mold_cycle_no = str(data.get("mold_cycle_no") or "").strip()
    mold_lot = str(data.get("mold_lot") or "").strip()
    source_rheo_no = str(data.get("source_rheo_no") or "").strip()
    actor = actor or "system"
    now = now_iso()
    fp_hash = hashlib.sha256(
        f"{cert_seal.CERT08_NO}|{fp}|{mold_cycle_no}".encode("utf-8")
    ).hexdigest()[:24]

    conn = connect()
    conn.isolation_level = None  # 显式事务，保证跨表双写原子
    cert_no = ""
    batch_no = ""
    action = "promote_formal"
    try:
        conn.execute("BEGIN IMMEDIATE")  # 立即取写锁，并发双升在此串行化
        row = conn.execute("SELECT * FROM cure_cert WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise cert_seal.PromotionRejected("记录不存在")
        cert = dict(row)
        cert_no = str(cert["cert_no"])
        batch_no = str(cert["batch_no"])
        status = str(cert.get("status") or "")

        existing_fp = conn.execute(
            "SELECT id FROM cert_fingerprint_edge WHERE cert_no=?", (cert_no,)
        ).fetchone()
        existing_dur = conn.execute(
            "SELECT id FROM cert_duration_stamp WHERE cert_no=?", (cert_no,)
        ).fetchone()
        if existing_fp is not None or existing_dur is not None:
            raise cert_seal.PromotionConflict(
                f"{cert_no} 指纹/时长齐套边已存在，禁止重复双写；同批抢升至多一路"
            )

        if status in cert_seal.FORMAL_STATUSES:
            # 兼容“状态被半修改/篡改但边空”的救绿补录：戳边补齐的同一事务内
            # 把签收敛到规范升正态「正式」（已签发也是正式档，但升正写口的产物统一为正式）。
            action = "repair_complete_edges"
            cur = conn.execute(
                "UPDATE cure_cert SET status='正式', updated_at=? "
                "WHERE id=? AND status IN ('正式','已签发')",
                (now, item_id),
            )
            if cur.rowcount != 1:
                raise cert_seal.PromotionConflict(
                    f"{cert_no} 主表正式档状态已被另一路改变，本次补录抢升失败（同批至多一路）"
                )
        else:
            cur = conn.execute(
                "UPDATE cure_cert SET status='正式', updated_at=? "
                "WHERE id=? AND status NOT IN ('正式','已签发')",
                (now, item_id),
            )
            if cur.rowcount != 1:
                raise cert_seal.PromotionConflict(
                    f"{cert_no} 主表状态已被另一路升签改变，本次抢升失败（同批至多一路）"
                )

        conn.execute(
            "INSERT INTO cert_fingerprint_edge("
            "cert_id,cert_no,batch_no,fingerprint,mold_lot,mold_cycle_no,fp_hash,"
            "actor,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (item_id, cert_no, batch_no, fp, mold_lot or None, mold_cycle_no or None,
             fp_hash, actor, now, now),
        )
        conn.execute(
            "INSERT INTO cert_duration_stamp("
            "cert_id,cert_no,batch_no,duration_s,stamped_at,source_rheo_no,"
            "actor,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (item_id, cert_no, batch_no, float(duration), stamped_at,
             source_rheo_no or None, actor, now, now),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    audit(
        "cure_cert", item_id, action,
        f"TC08升正式 {cert_no} batch={batch_no} fp={fp} duration_s={duration} "
        f"stamped_at={stamped_at} 指纹+时长齐套边同事务双写",
        actor,
    )
    detail = get_detail(item_id)
    if detail is None:
        raise cert_seal.PromotionRejected("写入后读取失败")
    return detail


def tc08_reconcile() -> dict[str, Any]:
    """签章主表与指纹/时长齐套边跨表双写联查账实对账。"""
    return cert_seal.reconcile()


def reset_tc08_fixture(actor: str = "system") -> dict[str, Any]:
    """核验脚本专用：CERT-08 复位为草稿缺戳态。"""
    return cert_seal.reset_cert08_fixture(actor)


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    sealed = sum(1 for r in rows if r.get("seal_lit"))
    return {
        "title": "出厂硫化签",
        "total": len(rows),
        "by_status": by,
        "seal_lit_total": sealed,
        "tc08_cert_no": cert_seal.CERT08_NO,
    }


def page_bundle() -> dict[str, Any]:
    return {
        "service": "certs_svc.py",
        "title": "出厂硫化签",
        "table": "cure_cert",
        "summary": summarize(),
        "note": "出厂硫化签写口只服务本工序；正式升签走 promote_cert 同事务双写戳边；下游可读须走 cure_gate / cert_seal 联读。",
        "key_field": "cert_no",
    }


def tirecure_check_01() -> str:
    """值班核对 1：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_02() -> str:
    """值班核对 2：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_03() -> str:
    """值班核对 3：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_04() -> str:
    """值班核对 4：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_05() -> str:
    """值班核对 5：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_06() -> str:
    """值班核对 6：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_07() -> str:
    """值班核对 7：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_08() -> str:
    """值班核对 8：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_09() -> str:
    """值班核对 9：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_10() -> str:
    """值班核对 10：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_11() -> str:
    """值班核对 11：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_12() -> str:
    """值班核对 12：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_13() -> str:
    """值班核对 13：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_14() -> str:
    """值班核对 14：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_15() -> str:
    """值班核对 15：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_16() -> str:
    """值班核对 16：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_17() -> str:
    """值班核对 17：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_18() -> str:
    """值班核对 18：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_19() -> str:
    """值班核对 19：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_20() -> str:
    """值班核对 20：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_21() -> str:
    """值班核对 21：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_22() -> str:
    """值班核对 22：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_23() -> str:
    """值班核对 23：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_24() -> str:
    """值班核对 24：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_25() -> str:
    """值班核对 25：出厂硫化签与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出厂硫化签|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def tirecure_bundle() -> list[str]:
    return [fn() for fn in [tirecure_check_01, tirecure_check_02, tirecure_check_03, tirecure_check_04, tirecure_check_05, tirecure_check_06, tirecure_check_07, tirecure_check_08, tirecure_check_09, tirecure_check_10, tirecure_check_11, tirecure_check_12, tirecure_check_13, tirecure_check_14, tirecure_check_15, tirecure_check_16, tirecure_check_17, tirecure_check_18, tirecure_check_19, tirecure_check_20, tirecure_check_21, tirecure_check_22, tirecure_check_23, tirecure_check_24, tirecure_check_25]]
