# -*- coding: utf-8 -*-
"""TC08 · 甲案：缺模次指纹 / 缺硫化时长戳 / 边空 —— 升签必须同事务回滚。

红态复现（修复前）：CERT-08 是种子里的草稿缺戳签，旧通用状态写口
``POST /api/certs/{id}/status {"status":"已签发"}`` 只改 status 字段即可偷升，
于是“已签徽在而模次指纹边表空”的假正式成立。

本文件钉死甲案不变量：
  1. 缺任一戳或齐套边空 -> promote 拒绝且事务回滚，主表仍草稿、正式条数不涨、边表无残行；
  2. 戳边齐套 -> 签章主表 + 指纹边 + 时长戳同一事务双写，徽亮、跨表对账平衡；
  3. 即使 status 被直接篡改/半修改成正式档，只要边空，签章徽与外发判定仍必须不亮；
  4. 旧状态写口 / 新建写口均不得绕过门闩偷升；HTTP 层缺戳原因钉在签详情。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

CERT_NO = "CERT-08"
BATCH_NO = "BATC-08"
FP = "FP-MOLD-08-MC08-20261208-008"
DURATION_S = 186.5
STAMPS = {
    "fingerprint": FP,
    "duration_s": DURATION_S,
    "mold_cycle_no": "MC-08",
    "mold_lot": "MOLD-08",
    "source_rheo_no": "RHEO-08",
}


def _formal_complete_count(lab) -> int:
    from services import cert_seal
    return int(cert_seal.reconcile()["seal_lit_total"])


# ---------------------------------------------------------------- 红态夹具

def test_jia_01_seed_cert08_is_draft_without_stamp_edge_tables(lab):
    """夹具 CERT-08：草稿、缺戳、新齐套边表已建但为空。"""
    cert = lab.cert_row(CERT_NO)
    assert cert["status"] == "草稿"
    assert cert["batch_no"] == BATCH_NO

    tables = {
        r[0]
        for r in lab.connect().execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert "cert_fingerprint_edge" in tables
    assert "cert_duration_stamp" in tables
    assert "cert_promote_shadow" in tables
    assert lab.fp_edge_count(CERT_NO) == 0
    assert lab.dur_stamp_count(CERT_NO) == 0


def test_jia_02_red_repro_legacy_status_port_must_not_steal_promote(lab):
    """先复现挂红：旧状态写口对缺戳草稿的“偷升”必须被门闩拒绝（修复前此测试红）。"""
    from services import certs_svc

    cid = lab.cert_id(CERT_NO)
    with pytest.raises(ValueError) as ei:
        certs_svc.update_status(cid, "已签发", "dispatcher")
    assert "指纹" in str(ei.value) or "时长" in str(ei.value) or "齐套" in str(ei.value)

    # 拒绝后不得留痕：草稿未抬、边表空
    assert lab.cert_row(CERT_NO)["status"] == "草稿"
    assert lab.fp_edge_count(CERT_NO) == 0
    assert lab.dur_stamp_count(CERT_NO) == 0


# ---------------------------------------------------------------- 甲案回滚

def test_jia_03_promote_missing_fingerprint_rolls_back_everything(lab):
    """缺模次指纹：同事务回滚，正式条数不涨，主表/边表全无痕。"""
    from services import certs_svc

    cid = lab.cert_id(CERT_NO)
    before = _formal_complete_count(lab)
    with pytest.raises(ValueError) as ei:
        certs_svc.promote_cert(cid, {"duration_s": DURATION_S}, "dispatcher")
    assert "模次指纹" in str(ei.value) or "指纹" in str(ei.value)

    assert lab.cert_row(CERT_NO)["status"] == "草稿"
    assert _formal_complete_count(lab) == before
    assert lab.fp_edge_count(CERT_NO) == 0
    assert lab.dur_stamp_count(CERT_NO) == 0


def test_jia_04_promote_missing_duration_stamp_rolls_back_everything(lab):
    """缺硫化时长戳：同事务回滚。"""
    from services import certs_svc

    cid = lab.cert_id(CERT_NO)
    with pytest.raises(ValueError) as ei:
        certs_svc.promote_cert(cid, {"fingerprint": FP}, "dispatcher")
    assert "时长" in str(ei.value)

    assert lab.cert_row(CERT_NO)["status"] == "草稿"
    assert lab.fp_edge_count(CERT_NO) == 0
    assert lab.dur_stamp_count(CERT_NO) == 0


def test_jia_05_promote_blank_values_and_bad_duration_rejected(lab):
    """空串/零/负时长视同缺戳，不得写入。"""
    from services import certs_svc

    cid = lab.cert_id(CERT_NO)
    for bad_payload in (
        {"fingerprint": "   ", "duration_s": DURATION_S},
        {"fingerprint": FP, "duration_s": 0},
        {"fingerprint": FP, "duration_s": -1.0},
        {"fingerprint": FP, "duration_s": "not-a-number"},
    ):
        with pytest.raises(ValueError):
            certs_svc.promote_cert(cid, bad_payload, "dispatcher")
    assert lab.cert_row(CERT_NO)["status"] == "草稿"
    assert lab.table_count("cert_fingerprint_edge") == 0
    assert lab.table_count("cert_duration_stamp") == 0


# ---------------------------------------------------------------- 甲案成功路径

def test_jia_06_promote_writes_main_and_both_edges_in_one_transaction(lab):
    """戳边齐套：主表置正式 + 指纹边 + 时长戳同事务双写，徽亮、账实平衡。"""
    from services import certs_svc
    from services import cert_seal

    cid = lab.cert_id(CERT_NO)
    detail = certs_svc.promote_cert(cid, STAMPS, "dispatcher")

    assert detail["item"]["status"] == "正式"
    seal = detail["seal"]
    assert seal["complete"] is True
    assert seal["seal_lit"] is True
    assert seal["outbound_pass"] is True
    assert seal["fingerprint"] == FP
    assert abs(float(seal["duration_s"]) - DURATION_S) < 1e-6

    # 跨表联查：主表一条正式 CERT-08，两边各一条，批号一致
    rec = cert_seal.reconcile()
    assert rec["balanced"] is True
    assert rec["fp_edge_total"] == 1
    assert rec["dur_stamp_total"] == 1
    matched_nos = {m["cert_no"] for m in rec["matched"]}
    assert CERT_NO in matched_nos

    # 边表关键字段落库
    fp_row = lab.connect().execute(
        "SELECT * FROM cert_fingerprint_edge WHERE cert_no=?", (CERT_NO,)
    ).fetchone()
    dur_row = lab.connect().execute(
        "SELECT * FROM cert_duration_stamp WHERE cert_no=?", (CERT_NO,)
    ).fetchone()
    assert fp_row["fingerprint"] == FP
    assert fp_row["batch_no"] == BATCH_NO
    assert fp_row["mold_cycle_no"] == "MC-08"
    assert dur_row["duration_s"] == DURATION_S
    assert dur_row["stamped_at"]
    assert dur_row["source_rheo_no"] == "RHEO-08"


def test_jia_07_seal_badge_dark_when_edge_table_empty_even_if_status_tampered(lab):
    """失败测甲原题：徽标状态被旧路径/半修改成“已签发”，但模次指纹边表空 -> 徽必须不亮。"""
    from services import certs_svc
    from services import cert_seal

    cid = lab.cert_id(CERT_NO)
    lab.raw_execute("UPDATE cure_cert SET status='已签发' WHERE id=?", (cid,))

    view = cert_seal.seal_view(lab.cert_row(CERT_NO))
    assert view["formal"] is True          # 状态字段确实亮着“已签发”
    assert view["complete"] is False       # 边表是空的
    assert view["seal_lit"] is False       # 签章徽不得亮
    assert view["outbound_pass"] is False

    detail = certs_svc.get_detail(cid)
    assert detail is not None
    joined = "；".join(detail["missing_reasons"])
    assert "模次指纹" in joined
    assert "硫化时长" in joined
    # 签详情同时带回空边证据
    assert detail["fingerprint_edge"] is None
    assert detail["duration_stamp"] is None


# ---------------------------------------------------------------- 写口收口 + HTTP

def test_jia_08_create_port_cannot_insert_formal_cert_without_stamps(lab):
    """新建写口也不得直接落正式档（防止从签发列表旁路偷升）。"""
    from services import certs_svc

    with pytest.raises(ValueError):
        certs_svc.create_item(
            {"cert_no": "CERT-EVIL", "batch_no": "BATC-EVIL",
             "sign_grade": 18.0, "status": "已签发"},
            "dispatcher",
        )
    assert lab.table_count("cure_cert", "cert_no=?", ("CERT-EVIL",)) == 0


def test_jia_09_http_promote_route_rejects_and_pins_reason_in_detail(lab):
    """接入写口：POST /api/certs/<id>/promote 缺戳 -> 400 + 原因；GET detail 钉原因。"""
    cid = lab.cert_id(CERT_NO)
    token = lab.login("dispatcher")

    st, data = lab.http("POST", f"/api/certs/{cid}/promote", {"duration_s": DURATION_S}, token)
    assert st == 400, data
    assert "指纹" in data["error"]

    st, detail = lab.http("GET", f"/api/certs/{cid}/detail", token=token)
    assert st == 200, detail
    assert detail["seal"]["seal_lit"] is False
    assert any("模次指纹" in r for r in detail["missing_reasons"])
    assert detail["item"]["status"] == "草稿"

    # 只读账号不可写
    observer = lab.login("observer", "tirecure")
    st, data = lab.http("POST", f"/api/certs/{cid}/promote", STAMPS, observer)
    assert st == 403, data


def test_jia_10_http_promote_happy_path_and_reconcile_route(lab):
    """HTTP 全链路：升正 200 -> detail 徽亮 -> reconcile 账实平衡。"""
    cid = lab.cert_id(CERT_NO)
    token = lab.login("dispatcher")

    st, data = lab.http("POST", f"/api/certs/{cid}/promote", STAMPS, token)
    assert st == 200, data
    assert data["seal"]["seal_lit"] is True

    st, rec = lab.http("GET", "/api/certs/tc08/reconcile", token=token)
    assert st == 200, rec
    assert rec["balanced"] is True
    assert rec["seal_lit_total"] == 1
