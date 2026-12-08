# -*- coding: utf-8 -*-
"""联读门闩 · 轮胎硫化台 · 硫化总闸（TC08：三红之一，总灯走 cert_seal 单读模型）。"""
from __future__ import annotations
from typing import Any

from db import connect
from services import cert_seal


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "greens": conn.execute("SELECT * FROM green_tire ORDER BY id DESC LIMIT 8").fetchall(),
        "batches": conn.execute("SELECT * FROM cure_batch ORDER BY id DESC LIMIT 8").fetchall(),
        "curves": conn.execute("SELECT * FROM press_curve ORDER BY id DESC LIMIT 8").fetchall(),
        "rheos": conn.execute("SELECT * FROM rheometer_point ORDER BY id DESC LIMIT 8").fetchall(),
        "cools": conn.execute("SELECT * FROM demold_cool ORDER BY id DESC LIMIT 8").fetchall(),
        "unifys": conn.execute("SELECT * FROM uniformity_check ORDER BY id DESC LIMIT 8").fetchall(),
        "balances": conn.execute("SELECT * FROM balance_recheck ORDER BY id DESC LIMIT 8").fetchall(),
        "certs": conn.execute("SELECT * FROM cure_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })

    # TC08 硫化总闸真门闩：CERT-08 必须指纹+时长戳+齐套边齐备且正式，才算总灯绿
    tc = cert_seal.tc08_state()
    v08 = tc.get("cert08") or {}
    tc_ok = bool(v08.get("seal_lit"))
    if tc_ok:
        tc_detail = (
            f"CERT-08 已正式且齐套：指纹={v08.get('fingerprint')}，"
            f"硫化时长={v08.get('duration_s')}s"
        )
    else:
        reasons = "；".join(v08.get("missing_reasons", ["CERT-08 不存在"]))
        tc_detail = f"CERT-08 缺戳/边空，正式集合不得立：{reasons}"
    checks.append({"title": "TC08签章齐套(CERT-08)", "ok": tc_ok, "detail": tc_detail, "tc08": True})

    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "tc08": tc,
        "readiness": {
            "summary_zh": "联读齐套概览：TC08 签章门闩已钉死（指纹+硫化时长戳+齐套边同事务）",
            "checks": checks,
        },
    }


def tc08_state() -> dict[str, Any]:
    """硫化总闸 TC08 状态：聚合签章册/动平衡挂签灯/均匀席读签三个分服务的同模型结论。"""
    state = cert_seal.tc08_state()
    # 懒导入避免服务包间循环
    from services import balances_svc, unifys_svc
    bal = balances_svc.hanging_lamp_for_batch(cert_seal.BATCH08_NO)
    uni = unifys_svc.read_bound_cert(cert_seal.BATCH08_NO)
    state["balance_lamp"] = bal
    state["uniformity_read"] = uni
    state["lights"] = {
        "seal_ledger": bool(state["lights"].get("seal_ledger")),
        "balance_hanging": bal["lamp"] == "green",
        "uniformity_read": bool(uni["bound"]),
        "cure_gate": bool(state["cert08"] and state["cert08"].get("seal_lit")),
    }
    return state


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            if c.get("tc08"):
                items.append({"kind": "签章齐套", "ref": cert_seal.CERT08_NO, "text": c["detail"]})
            else:
                items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    # TC08 下游两盏灯的红态单独入分诊（假绿三红分服务可见）
    try:
        tc = tc08_state()
        bal = tc.get("balance_lamp") or {}
        if bal.get("lamp") == "red":
            items.append({
                "kind": "动平衡挂签灯", "ref": cert_seal.BATCH08_NO,
                "text": "挂签对账灯红：" + "；".join(bal.get("reasons", [])),
            })
        uni = tc.get("uniformity_read") or {}
        if not uni.get("bound") and tc.get("cert08") and tc["cert08"].get("formal"):
            items.append({
                "kind": "均匀席读签", "ref": cert_seal.BATCH08_NO,
                "text": "均匀席读到正式档缺戳签却无齐套边，读签口径必须为空："
                        + "；".join(uni.get("reasons", [])),
            })
    except Exception:
        pass
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试硫", "试排", "试压", "试灰", "试酸", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '轮胎硫化台', "triage": t, "chain": '生胎入模 → 硫化批 → 温压曲线 → 硫变仪读点 → 出模冷却 → 均匀性测 → 动平衡复检 → 出厂硫化签', "rules": rules_bundle()}
