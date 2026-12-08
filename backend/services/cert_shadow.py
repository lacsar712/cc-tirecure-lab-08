# -*- coding: utf-8 -*-
"""TC08 · 乙案影子升签匣（旁路凭证双写两轨）。

命运择边之乙案：升签意图不直接动正式签章台账 cure_cert，而是沉入
cert_promote_shadow，同一事务写两条轨道：
  - bypass_voucher：旁路凭证轨（核验台/接入写口收到的升签意图凭证）；
  - shadow_ledger ：影子升签台账轨（匣内账，与凭证同 box_no 对账）。

规则：
  - 载荷缺模次指纹或缺硫化时长戳 -> 两轨均落 archived_empty_stamp，
    空戳匣沉只读归档：不得 bind、不得再改；
  - 戳边齐套 -> 两轨落 open_ready，等待甲案 promote_cert 正式升正；
  - 升正成功后 bind_box 把两轨置 bound_complete 并回填 formal_cert_id；
    此后外发核验改绑 cert_seal 的“指纹+时长齐套边集合”，影子匣不参与亮灯。

纪律：本模块只写 cert_promote_shadow，绝不写 cure_cert / 边表；
亮灯/外发判定唯一读模型是 services.cert_seal（禁止两套读引用并写）。
"""
from __future__ import annotations

import json
import secrets
from typing import Any

from db import connect, now_iso
from services import cert_seal

TRACK_VOUCHER = "bypass_voucher"
TRACK_LEDGER = "shadow_ledger"
TRACKS: tuple[str, ...] = (TRACK_VOUCHER, TRACK_LEDGER)

STATUS_OPEN = "open_ready"                    # 戳边齐套，待正式升正
STATUS_BOUND = "bound_complete"               # 已随甲案升正绑定齐套集合
STATUS_ARCHIVED = "archived_empty_stamp"      # 空戳匣只读归档


def _resolve_cert(conn, *, cert_no: str | None, cert_id: int | None) -> dict[str, Any]:
    if cert_id is not None:
        r = conn.execute("SELECT * FROM cure_cert WHERE id=?", (int(cert_id),)).fetchone()
    elif cert_no:
        r = conn.execute("SELECT * FROM cure_cert WHERE cert_no=?", (str(cert_no),)).fetchone()
    else:
        r = conn.execute(
            "SELECT * FROM cure_cert WHERE cert_no=?", (cert_seal.CERT08_NO,)
        ).fetchone()
    if r is None:
        raise cert_seal.PromotionRejected("影子匣意图找不到对应签章")
    return dict(r)


def _box_no(cert_no: str) -> str:
    return f"SHADOW-{cert_no}-{now_iso().replace(':', '').replace('+', 'Z')}-{secrets.token_hex(3)}"


def sink_intent(
    *,
    cert_no: str | None = None,
    cert_id: int | None = None,
    payload: dict[str, Any] | None = None,
    actor: str = "system",
    intent: str = "promote_request",
    reason: str = "",
) -> dict[str, Any]:
    """把一次升签意图双写两轨影子匣。返回匣视图。"""
    payload = dict(payload or {})
    _fp, _dur, _stamped, missing = cert_seal.parse_stamp_payload(payload)
    archived = bool(missing)
    status = STATUS_ARCHIVED if archived else STATUS_OPEN
    missing_text = "；".join(missing)
    if reason:
        missing_text = (missing_text + "；" if missing_text else "") + str(reason)
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    now = now_iso()

    with connect() as conn:
        cert = _resolve_cert(conn, cert_no=cert_no, cert_id=cert_id)
        box_no = _box_no(str(cert["cert_no"]))
        for track in TRACKS:
            conn.execute(
                "INSERT INTO cert_promote_shadow("
                "box_no,track,cert_id,cert_no,batch_no,intent,status,missing,"
                "payload_json,formal_cert_id,actor,created_at,updated_at,archived_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    box_no, track, int(cert["id"]), str(cert["cert_no"]), str(cert["batch_no"]),
                    intent, status, missing_text or None, payload_json, None, actor or "system",
                    now, now, now if archived else None,
                ),
            )
        conn.commit()

    return get_box(box_no)


def _rows_for_box(conn, box_no: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM cert_promote_shadow WHERE box_no=? ORDER BY id", (box_no,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_box(box_no: str) -> dict[str, Any]:
    with connect() as conn:
        rows = _rows_for_box(conn, box_no)
    if not rows:
        raise ValueError(f"影子升签匣不存在: {box_no}")
    tracks = {r["track"]: r for r in rows}
    return {
        "box_no": box_no,
        "cert_no": rows[0]["cert_no"],
        "batch_no": rows[0]["batch_no"],
        "status": rows[0]["status"],
        "archived": rows[0]["status"] == STATUS_ARCHIVED,
        "missing": rows[0]["missing"],
        "tracks": {t: (tracks.get(t) or {}).get("status") for t in TRACKS},
        "track_rows": rows,
    }


def list_boxes(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM cert_promote_shadow ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def shadow_summary() -> dict[str, Any]:
    with connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM cert_promote_shadow").fetchall()]
    boxes = {r["box_no"] for r in rows}
    return {
        "box_total": len(boxes),
        "track_total": len(rows),
        "open_track_total": sum(1 for r in rows if r["status"] == STATUS_OPEN),
        "bound_track_total": sum(1 for r in rows if r["status"] == STATUS_BOUND),
        "archived_track_total": sum(1 for r in rows if r["status"] == STATUS_ARCHIVED),
        "boxes": sorted(boxes),
    }


def bind_box(box_no: str, formal_cert_id: int, actor: str = "system") -> dict[str, Any]:
    """甲案升正成功后把齐套影子匣绑到正式签；空戳归档匣只读，禁止绑定。"""
    now = now_iso()
    with connect() as conn:
        rows = _rows_for_box(conn, box_no)
        if not rows:
            raise ValueError(f"影子升签匣不存在: {box_no}")
        if any(r["status"] == STATUS_ARCHIVED for r in rows):
            raise cert_seal.PromotionRejected(
                f"空戳匣 {box_no} 已沉只读归档，不得绑定升正；请用齐套戳边重新发起升签"
            )
        conn.execute(
            "UPDATE cert_promote_shadow SET status=?, formal_cert_id=?, updated_at=? "
            "WHERE box_no=?",
            (STATUS_BOUND, int(formal_cert_id), now, box_no),
        )
        conn.commit()
    return get_box(box_no)
