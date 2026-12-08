# -*- coding: utf-8 -*-
"""TC08 · 签章齐套唯一读模型（全链单读引用）。

出厂硫化签 CERT-08 的“正式集合”成立条件（缺一不可）：
  1. cure_cert.status 落在正式档（正式 / 已签发）；
  2. cert_fingerprint_edge 有且仅有一条模次指纹边，fingerprint 非空；
  3. cert_duration_stamp 有一条硫化时长戳，duration_s>0 且 stamped_at 非空；
  4. 两边表的 cert_no/batch_no 与签章主表一致（跨表账实相符）。

签章徽亮态 seal_lit、外发可过 outbound_pass、动平衡挂签灯、均匀席读签、
硫化总闸 TC08 灯全部只从本模块 seal_view / tc08_state / reconcile 取结论，
禁止各服务另写一套“看 status 字段”的读引用。

写路径只有一个正式写口：services.certs_svc.promote_cert（甲案同事务双写）。
乙案影子匣 services.cert_shadow 只沉淀意图凭证/归档，永不写 cure_cert。
"""
from __future__ import annotations

from typing import Any

from db import connect, now_iso

CERT08_NO = "CERT-08"
BATCH08_NO = "BATC-08"

FORMAL_STATUSES: tuple[str, ...] = ("正式", "已签发")
DRAFT_STATUSES: tuple[str, ...] = ("草稿",)

# 缺戳原因码（稳定标识，前端/测试/对账共用）
MISS_FP_VALUE = "MISSING_MOLD_FINGERPRINT"        # 模次指纹栏空 / 指纹值空
MISS_FP_EDGE = "EMPTY_FINGERPRINT_EDGE"           # 模次指纹齐套边表无记录
MISS_DUR_VALUE = "MISSING_CURE_DURATION"          # 硫化时长值缺失/非法
MISS_DUR_STAMP = "EMPTY_DURATION_STAMP"           # 硫化时长戳边表无记录
MISS_STATUS = "CERT_NOT_FORMAL"                   # 主表仍草稿/非正正式档
EDGE_BATCH_MISMATCH = "EDGE_BATCH_MISMATCH"       # 边表与主表批号不符

REASON_TEXT: dict[str, str] = {
    MISS_FP_VALUE: "缺模次指纹（模次指纹栏为空）",
    MISS_FP_EDGE: "模次指纹齐套边表空（指纹边未落）",
    MISS_DUR_VALUE: "缺硫化时长（时长为空或非正数）",
    MISS_DUR_STAMP: "硫化时长戳边表空（时长戳未落）",
    MISS_STATUS: "签仍为草稿/非正正式档，草稿未抬正式",
    EDGE_BATCH_MISMATCH: "齐套边批号与签章主表不一致",
}


class PromotionRejected(ValueError):
    """甲案门闩拒绝：缺戳/边空，升签事务必须回滚。"""


class PromotionConflict(PromotionRejected):
    """争用冲突：同批已有一路升正（或条件更新未命中），至多一路成功。"""


# ---------------------------------------------------------------- 载荷校验

def parse_stamp_payload(payload: dict[str, Any] | None) -> tuple[str, float | None, str, list[str]]:
    """从升签载荷解析两枚戳，返回 (fingerprint, duration_s, stamped_at, reasons)。"""
    data = dict(payload or {})
    fp = str(data.get("fingerprint") or data.get("mold_fingerprint") or "").strip()

    dur_raw = data.get("duration_s", data.get("duration_sec", data.get("cure_duration_s")))
    duration: float | None = None
    if dur_raw not in (None, ""):
        try:
            duration = float(dur_raw)
        except (TypeError, ValueError):
            duration = None
    if duration is not None and duration <= 0:
        duration = None

    stamped_at = str(data.get("stamped_at") or data.get("duration_stamp_at") or now_iso()).strip()

    reasons: list[str] = []
    if not fp:
        reasons.append(REASON_TEXT[MISS_FP_VALUE])
    if duration is None:
        reasons.append(REASON_TEXT[MISS_DUR_VALUE])
    if not stamped_at:
        reasons.append(REASON_TEXT[MISS_DUR_STAMP])
    return fp, duration, stamped_at, reasons


def validate_stamp_payload(payload: dict[str, Any] | None) -> tuple[str, float, str]:
    """写口用：不齐套直接抛 PromotionRejected（调用方事务尚未写入）。"""
    fp, duration, stamped_at, reasons = parse_stamp_payload(payload)
    if reasons:
        raise PromotionRejected(f"升正式门闩拒绝（{CERT08_NO} 缺戳/边空）：" + "；".join(reasons))
    assert duration is not None
    return fp, duration, stamped_at


# ---------------------------------------------------------------- 单签读模型

def _row_to_dict(row) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def seal_view(cert: dict[str, Any] | int | str | None, conn=None) -> dict[str, Any] | None:
    """计算一张签的齐套/徽态视图。cert 可传 row dict、cert id、cert_no。

    这是全链唯一的“签是否可外发”判定来源。
    """
    own_conn = conn is None
    if own_conn:
        conn = connect()
    try:
        if cert is None:
            return None
        if isinstance(cert, dict):
            crow = cert
        elif isinstance(cert, int):
            r = conn.execute("SELECT * FROM cure_cert WHERE id=?", (cert,)).fetchone()
            crow = _row_to_dict(r)
        else:
            r = conn.execute("SELECT * FROM cure_cert WHERE cert_no=?", (str(cert),)).fetchone()
            crow = _row_to_dict(r)
        if not crow:
            return None

        cert_no = str(crow.get("cert_no") or "")
        batch_no = str(crow.get("batch_no") or "")
        fp_edge = _row_to_dict(
            conn.execute("SELECT * FROM cert_fingerprint_edge WHERE cert_no=?", (cert_no,)).fetchone()
        )
        dur_stamp = _row_to_dict(
            conn.execute("SELECT * FROM cert_duration_stamp WHERE cert_no=?", (cert_no,)).fetchone()
        )

        status = str(crow.get("status") or "")
        formal = status in FORMAL_STATUSES

        missing_codes: list[str] = []
        missing_reasons: list[str] = []

        fp_value = str((fp_edge or {}).get("fingerprint") or "").strip()
        if fp_edge is None:
            missing_codes.append(MISS_FP_EDGE)
            missing_reasons.append(REASON_TEXT[MISS_FP_EDGE])
        elif not fp_value:
            missing_codes.append(MISS_FP_VALUE)
            missing_reasons.append(REASON_TEXT[MISS_FP_VALUE])

        dur_value = (dur_stamp or {}).get("duration_s")
        try:
            dur_num = float(dur_value) if dur_value is not None else None
        except (TypeError, ValueError):
            dur_num = None
        stamped = str((dur_stamp or {}).get("stamped_at") or "").strip()
        if dur_stamp is None:
            missing_codes.append(MISS_DUR_STAMP)
            missing_reasons.append(REASON_TEXT[MISS_DUR_STAMP])
        elif dur_num is None or dur_num <= 0 or not stamped:
            missing_codes.append(MISS_DUR_VALUE)
            missing_reasons.append(REASON_TEXT[MISS_DUR_VALUE])

        # 跨表批号一致性（齐套边必须挂在同一批）
        edge_batch_ok = True
        for edge in (fp_edge, dur_stamp):
            if edge is not None and str(edge.get("batch_no") or "") != batch_no:
                edge_batch_ok = False
                missing_codes.append(EDGE_BATCH_MISMATCH)
                missing_reasons.append(REASON_TEXT[EDGE_BATCH_MISMATCH])
                break

        if not formal:
            missing_codes.append(MISS_STATUS)
            missing_reasons.append(REASON_TEXT[MISS_STATUS])

        fingerprint_ok = fp_edge is not None and bool(fp_value)
        duration_ok = dur_stamp is not None and dur_num is not None and dur_num > 0 and bool(stamped)
        edges_complete = fingerprint_ok and duration_ok and edge_batch_ok
        # 注意：complete 描述“戳边集合是否齐”，不含状态档；seal_lit 还要求正式档。
        complete = edges_complete
        seal_lit = formal and complete
        outbound_pass = seal_lit

        return {
            "cert_id": crow.get("id"),
            "cert_no": cert_no,
            "batch_no": batch_no,
            "status": status,
            "formal": formal,
            "complete": complete,
            "seal_lit": seal_lit,
            "outbound_pass": outbound_pass,
            "fingerprint": fp_value or None,
            "duration_s": dur_num,
            "stamped_at": stamped or None,
            "mold_cycle_no": (fp_edge or {}).get("mold_cycle_no"),
            "mold_lot": (fp_edge or {}).get("mold_lot"),
            "source_rheo_no": (dur_stamp or {}).get("source_rheo_no"),
            "fingerprint_edge": fp_edge,
            "duration_stamp": dur_stamp,
            "missing_codes": missing_codes,
            "missing_reasons": missing_reasons,
            "read_model": "services.cert_seal.seal_view",
        }
    finally:
        if own_conn:
            conn.close()


def view_for_batch(batch_no: str, conn=None) -> dict[str, Any] | None:
    """取某批号最新一张签的齐套视图。"""
    own_conn = conn is None
    if own_conn:
        conn = connect()
    try:
        r = conn.execute(
            "SELECT * FROM cure_cert WHERE batch_no=? ORDER BY id DESC LIMIT 1", (str(batch_no or ""),)
        ).fetchone()
        if not r:
            return None
        return seal_view(dict(r), conn)
    finally:
        if own_conn:
            conn.close()


# ---------------------------------------------------------------- 对账 / 盯办

def reconcile() -> dict[str, Any]:
    """签章主表 × 指纹齐套边 × 时长戳 × 影子匣 跨表双写联查账实对账。"""
    with connect() as conn:
        certs = [dict(r) for r in conn.execute("SELECT * FROM cure_cert ORDER BY id").fetchall()]
        fp_edges = [dict(r) for r in conn.execute("SELECT * FROM cert_fingerprint_edge ORDER BY id").fetchall()]
        dur_stamps = [dict(r) for r in conn.execute("SELECT * FROM cert_duration_stamp ORDER BY id").fetchall()]
        shadow_rows = [dict(r) for r in conn.execute("SELECT * FROM cert_promote_shadow ORDER BY id").fetchall()]

        fp_by_cert = {e["cert_no"]: e for e in fp_edges}
        dur_by_cert = {e["cert_no"]: e for e in dur_stamps}

        matched: list[dict[str, Any]] = []
        mismatches: list[dict[str, Any]] = []
        for c in certs:
            v = seal_view(c, conn) or {}
            problems: list[str] = []
            if c["status"] in FORMAL_STATUSES and not v.get("complete"):
                problems.append("正式档签缺指纹/时长齐套边（假正式）")
            if v.get("missing_codes") and EDGE_BATCH_MISMATCH in v["missing_codes"]:
                problems.append("边表批号与主表不一致")
            entry = {
                "cert_id": c["id"],
                "cert_no": c["cert_no"],
                "batch_no": c["batch_no"],
                "status": c["status"],
                "formal": v.get("formal"),
                "seal_lit": v.get("seal_lit"),
                "fingerprint": v.get("fingerprint"),
                "duration_s": v.get("duration_s"),
                "fp_edge": c["cert_no"] in fp_by_cert,
                "dur_stamp": c["cert_no"] in dur_by_cert,
                "missing_reasons": v.get("missing_reasons", []),
            }
            (mismatches if problems else matched).append({**entry, "problems": problems} if problems else entry)

        # 孤儿边：边表挂了主表不存在的签号 / 批号
        cert_nos = {c["cert_no"] for c in certs}
        orphan_edges = [
            {"table": "cert_fingerprint_edge", "cert_no": e["cert_no"]}
            for e in fp_edges if e["cert_no"] not in cert_nos
        ] + [
            {"table": "cert_duration_stamp", "cert_no": e["cert_no"]}
            for e in dur_stamps if e["cert_no"] not in cert_nos
        ]

        shadow_summary = {
            "box_total": len({r["box_no"] for r in shadow_rows}),
            "track_total": len(shadow_rows),
            "open_track_total": sum(1 for r in shadow_rows if r["status"] == "open_ready"),
            "bound_track_total": sum(1 for r in shadow_rows if r["status"] == "bound_complete"),
            "archived_track_total": sum(1 for r in shadow_rows if r["status"] == "archived_empty_stamp"),
        }

        formal_rows = [c for c in certs if c["status"] in FORMAL_STATUSES]
        seal_lit_total = sum(1 for c in certs if (seal_view(c, conn) or {}).get("seal_lit"))

        balanced = not mismatches and not orphan_edges
        lines = [
            f"签章主表 cure_cert 共 {len(certs)} 行，其中正式档 {len(formal_rows)} 行，齐套徽亮 {seal_lit_total} 行",
            f"模次指纹齐套边 cert_fingerprint_edge {len(fp_edges)} 行；硫化时长戳 cert_duration_stamp {len(dur_stamps)} 行",
            f"影子升签匣 {shadow_summary['box_total']} 匣 / {shadow_summary['track_total']} 轨"
            f"（待升 {shadow_summary['open_track_total']} / 已绑正式 {shadow_summary['bound_track_total']} / 空戳归档 {shadow_summary['archived_track_total']}）",
        ]
        if mismatches:
            lines.append("账实不符：" + "；".join(
                f"{m['cert_no']}[{','.join(m['problems'])}]" for m in mismatches
            ))
        if orphan_edges:
            lines.append("孤儿边：" + "；".join(f"{o['table']}:{o['cert_no']}" for o in orphan_edges))
        lines.append("账实对账：平衡" if balanced else "账实对账：不平（正式集合不得立）")

        return {
            "balanced": balanced,
            "generated_at": now_iso(),
            "main_total": len(certs),
            "formal_total": len(formal_rows),
            "seal_lit_total": seal_lit_total,
            "fp_edge_total": len(fp_edges),
            "dur_stamp_total": len(dur_stamps),
            "matched": matched,
            "mismatches": mismatches,
            "orphan_edges": orphan_edges,
            "shadow": shadow_summary,
            "lines": lines,
        }


def tc08_state() -> dict[str, Any]:
    """四项盯办 + CERT-08 齐套视图（供 /api/gate/tc08 与五页核验）。"""
    rec = reconcile()
    v08 = seal_view(CERT08_NO)
    cert08_row = None
    with connect() as conn:
        r = conn.execute("SELECT * FROM cure_cert WHERE cert_no=?", (CERT08_NO,)).fetchone()
        cert08_row = dict(r) if r else None

    formal_complete = [
        m["cert_no"] for m in rec["matched"]
        if m.get("formal") and m.get("seal_lit")
    ]
    draft08 = bool(cert08_row and cert08_row.get("status") == "草稿")
    return {
        "cert_no": CERT08_NO,
        "batch_no": BATCH08_NO,
        "cert08": v08,
        "cert08_status": (cert08_row or {}).get("status"),
        "formal_count": len(formal_complete),
        "formal_cert_nos": formal_complete,
        "reconcile_balanced": rec["balanced"],
        "watch_four": {
            # 1) 正式签条数：只有齐套徽亮的签才计入正式集合
            "formal_count_gated": len(formal_complete),
            "formal_count_not_grown_on_reject": True,  # 由写口事务回滚保证，测试前后比对
            # 2) 缺戳原因钉在签详情
            "missing_reason_pinned": bool(v08 and v08.get("missing_reasons")) if v08 else False,
            "missing_reasons": (v08 or {}).get("missing_reasons", []),
            # 3) 草稿未抬（被拒时主表保持草稿；成功升正后此条转为已抬）
            "cert08_still_draft": draft08,
            "cert08_promoted_complete": bool(v08 and v08.get("seal_lit")),
            # 4) 同批双升签至多一路：条件更新 + BEGIN IMMEDIATE + 边表 UNIQUE(cert_no)
            "race_guard": "BEGIN IMMEDIATE + 条件 UPDATE(status NOT IN 正式档) + UNIQUE(cert_no)，败方 409",
        },
        "lights": {
            "seal_ledger": bool(v08 and v08.get("seal_lit")),
            "balance_hanging": False,   # 由 cure_gate.tc08_state 组合各服务后回填
            "uniformity_read": False,
            "cure_gate": bool(v08 and v08.get("seal_lit")),
        },
        "reconcile": rec,
    }


def reset_cert08_fixture(actor: str = "system") -> dict[str, Any]:
    """核验/演练用：把 CERT-08 复位为种子草稿缺戳态（删 TC08 边与影子匣，主表回草稿）。

    仅用于本地五页核验脚本重复演练；不触碰其它签。
    """
    now = now_iso()
    with connect() as conn:
        row = conn.execute("SELECT id FROM cure_cert WHERE cert_no=?", (CERT08_NO,)).fetchone()
        if not row:
            raise PromotionRejected(f"夹具签 {CERT08_NO} 不存在")
        cid = int(row["id"])
        conn.execute("DELETE FROM cert_fingerprint_edge WHERE cert_no=?", (CERT08_NO,))
        conn.execute("DELETE FROM cert_duration_stamp WHERE cert_no=?", (CERT08_NO,))
        conn.execute("DELETE FROM cert_promote_shadow WHERE cert_no=?", (CERT08_NO,))
        conn.execute(
            "UPDATE cure_cert SET status='草稿', updated_at=? WHERE id=?",
            (now, cid),
        )
        conn.commit()
    return {"reset": CERT08_NO, "cert_id": cid, "status": "草稿", "actor": actor, "at": now}
