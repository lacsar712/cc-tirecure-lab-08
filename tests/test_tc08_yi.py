# -*- coding: utf-8 -*-
"""TC08 · 乙案：旁路凭证双写两轨影子升签匣 + 下游改绑“指纹时长齐套边集合”。

失败测乙原题：动平衡挂签对账灯把“缺戳签”误涂成外发可过的假绿。
假绿分属三处，须分服务救绿：
  - 签章册 services.certs_svc / cert_seal（徽态由齐套边推导，不认裸 status）；
  - 动平衡挂签灯 services.balances_svc.hanging_lamp_for_batch；
  - 硫化总闸 services.cure_gate.tc08_state / snapshot / triage；
  - 均匀席 services.unifys_svc.read_bound_cert（读签空）同读一个读模型。

乙案落库命运：升签意图沉 cert_promote_shadow，一匣双轨
（bypass_voucher 旁路凭证 + shadow_ledger 影子台账）同事务双写；
正式签章台账 cure_cert 不动；空戳匣沉 archived_empty_stamp 只读归档；
戳边齐套并经甲案升正后，影子匣绑 bound_complete，外发核验只认齐套边集合。
禁止两套读引用并写：四处灯/读口全部经由 services.cert_seal.seal_view。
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
FP = "FP-MOLD-08-MC08-20261208-YI"
DURATION_S = 191.0
STAMPS = {"fingerprint": FP, "duration_s": DURATION_S, "mold_cycle_no": "MC-08"}


# ---------------------------------------------------------------- 乙案影子匣

def test_yi_01_empty_stamp_intent_dual_writes_two_tracks_and_archives_readonly(lab):
    """缺戳意图：双轨凭证落匣、正式台账不动、空戳匣只读归档、不得绑定升正。"""
    from services import cert_shadow

    cid = lab.cert_id(CERT_NO)
    box = cert_shadow.sink_intent(
        cert_id=cid,
        payload={"fingerprint": "", "duration_s": None},
        actor="dispatcher",
        reason="核验台扫到草稿缺戳",
    )
    assert box["archived"] is True
    assert box["status"] == "archived_empty_stamp"
    assert set(box["tracks"].keys()) == {"bypass_voucher", "shadow_ledger"}
    assert all(r["status"] == "archived_empty_stamp" for r in box["track_rows"])

    # 正式签章台账纹丝不动
    assert lab.cert_row(CERT_NO)["status"] == "草稿"
    assert lab.fp_edge_count(CERT_NO) == 0
    assert lab.dur_stamp_count(CERT_NO) == 0

    # 归档匣只读：绑定必须被拒
    with pytest.raises(ValueError):
        cert_shadow.bind_box(box["box_no"], cid, "dispatcher")

    # 对账里能数到两轨归档
    summary = cert_shadow.shadow_summary()
    assert summary["box_total"] == 1
    assert summary["track_total"] == 2
    assert summary["archived_track_total"] == 2


def test_yi_02_complete_intent_sinks_shadow_without_touching_formal_ledger(lab):
    """齐套意图先沉影子匣（两轨 open_ready），此时正式台账仍不动。"""
    from services import cert_shadow

    cid = lab.cert_id(CERT_NO)
    box = cert_shadow.sink_intent(cert_id=cid, payload=STAMPS, actor="dispatcher")
    assert box["archived"] is False
    assert box["status"] == "open_ready"
    assert set(box["tracks"].keys()) == {"bypass_voucher", "shadow_ledger"}

    assert lab.cert_row(CERT_NO)["status"] == "草稿"  # 正式签章台账不动
    assert lab.fp_edge_count(CERT_NO) == 0           # 影子匣不写齐套边


def test_yi_03_promote_then_bind_shadow_rebinds_outbound_to_complete_edge_set(lab):
    """升正（甲案事务双写）后影子匣绑正式；外发核验改绑指纹时长齐套边集合。"""
    from services import cert_shadow
    from services import certs_svc, cert_seal

    cid = lab.cert_id(CERT_NO)
    box = cert_shadow.sink_intent(cert_id=cid, payload=STAMPS, actor="dispatcher")

    detail = certs_svc.promote_cert(cid, STAMPS, "dispatcher")
    assert detail["seal"]["seal_lit"] is True

    bound = cert_shadow.bind_box(box["box_no"], cid, "dispatcher")
    assert all(r["status"] == "bound_complete" for r in bound["track_rows"])
    assert all(r["formal_cert_id"] == cid for r in bound["track_rows"])

    rec = cert_seal.reconcile()
    assert rec["balanced"] is True
    assert rec["shadow"]["bound_track_total"] == 2


# ---------------------------------------------------------------- 假绿三红

def test_yi_04_balance_hanging_lamp_must_not_fake_green_for_missing_stamp(lab):
    """失败测乙原题：状态被偷改成已签发（半修只改 status 字段）而边表空，
    动平衡挂签对账灯必须红，不得把缺戳签涂成外发可过假绿。"""
    from services import balances_svc

    cid = lab.cert_id(CERT_NO)
    lab.raw_execute("UPDATE cure_cert SET status='已签发' WHERE id=?", (cid,))

    lamp = balances_svc.hanging_lamp_for_batch(BATCH_NO)
    assert lamp["cert_no"] == CERT_NO
    assert lamp["lamp"] == "red", lamp
    assert lamp["outbound_pass"] is False
    assert lamp["seal"]["seal_lit"] is False
    assert any("指纹" in r for r in lamp["reasons"])
    assert any("时长" in r for r in lamp["reasons"])

    board = balances_svc.hanging_board()
    item = next(i for i in board["items"] if i["batch_no"] == BATCH_NO)
    assert item["lamp"] == "red"
    assert board["summary"]["red"] >= 1


def test_yi_05_uniformity_station_reads_empty_for_incomplete_cert(lab):
    """均匀性测台读签：缺戳/篡改态一律读签空（bound=False）。"""
    from services import unifys_svc

    # 草稿缺戳：读签空
    read = unifys_svc.read_bound_cert(BATCH_NO)
    assert read["bound"] is False
    assert read["read_empty"] is True
    assert read["cert"] is None or read["seal"]["seal_lit"] is False

    # 偷改状态后仍然读空（不认裸状态）
    lab.raw_execute("UPDATE cure_cert SET status='正式' WHERE cert_no=?", (CERT_NO,))
    read = unifys_svc.read_bound_cert(BATCH_NO)
    assert read["bound"] is False
    assert read["seal"]["complete"] is False


def test_yi_06_cure_master_gate_shows_red_and_triage_names_cert08(lab):
    """硫化总闸：TC08 总灯红、snapshot 带 tc08 齐套检查、triage 钉出 CERT-08。"""
    from services import cure_gate

    lab.raw_execute("UPDATE cure_cert SET status='已签发' WHERE cert_no=?", (CERT_NO,))

    state = cure_gate.tc08_state()
    assert state["cert08"]["seal_lit"] is False
    assert state["lights"]["seal_ledger"] is False
    assert state["lights"]["balance_hanging"] is False
    assert state["lights"]["uniformity_read"] is False
    assert state["lights"]["cure_gate"] is False

    snap = cure_gate.snapshot(BATCH_NO)
    assert snap["tc08"]["cert08"]["seal_lit"] is False
    tc_check = next(c for c in snap["readiness"]["checks"] if c["title"] == "TC08签章齐套(CERT-08)")
    assert tc_check["ok"] is False

    triage = cure_gate.triage()
    refs = {(i["kind"], i["ref"]) for i in triage["items"]}
    assert ("签章齐套", CERT_NO) in refs
    assert ("动平衡挂签灯", BATCH_NO) in refs


def test_yi_07_half_fix_status_field_only_keeps_all_lights_red(lab):
    """半修反例：只把 status 在 正式/草稿 之间改来改去，边表始终空 ->
    挂签灯/均匀席/总闸/签章徽没有任何一个可以变绿。"""
    from services import balances_svc, unifys_svc, cure_gate
    from services import cert_seal

    for fake_status in ("正式", "已签发", "草稿", "已签发"):
        lab.raw_execute("UPDATE cure_cert SET status=? WHERE cert_no=?", (fake_status, CERT_NO))
        view = cert_seal.seal_view(CERT_NO)
        lamp = balances_svc.hanging_lamp_for_batch(BATCH_NO)
        uni = unifys_svc.read_bound_cert(BATCH_NO)
        gate = cure_gate.tc08_state()
        assert view["seal_lit"] is False, fake_status
        assert lamp["lamp"] != "green", fake_status
        assert lamp["outbound_pass"] is False, fake_status
        assert uni["bound"] is False, fake_status
        assert gate["lights"]["cure_gate"] is False, fake_status


def test_yi_08_three_services_rescue_green_after_single_transaction_dual_write(lab):
    """三红分服务救绿：certs 服务一次事务补齐主表+两边后，
    balances / unifys / cure_gate 三个独立服务的灯各自转绿，且读的是同一模型。"""
    from services import certs_svc, balances_svc, unifys_svc, cure_gate

    cid = lab.cert_id(CERT_NO)
    lab.raw_execute("UPDATE cure_cert SET status='已签发' WHERE id=?", (cid,))
    assert balances_svc.hanging_lamp_for_batch(BATCH_NO)["lamp"] == "red"

    # 签章册服务完成事务双写（修复动作只发生在 certs_svc 写口）
    detail = certs_svc.promote_cert(cid, STAMPS, "dispatcher")
    assert detail["seal"]["seal_lit"] is True

    lamp = balances_svc.hanging_lamp_for_batch(BATCH_NO)
    read = unifys_svc.read_bound_cert(BATCH_NO)
    gate = cure_gate.tc08_state()
    assert lamp["lamp"] == "green"
    assert lamp["seal"]["fingerprint"] == FP
    assert abs(lamp["seal"]["duration_s"] - DURATION_S) < 1e-6
    assert read["bound"] is True
    assert read["seal"]["fingerprint"] == FP
    assert gate["lights"] == {
        "seal_ledger": True,
        "balance_hanging": True,
        "uniformity_read": True,
        "cure_gate": True,
    }


def test_yi_09_http_downstream_lamp_and_read_cert_endpoints(lab):
    """HTTP 读口：挂签灯板 / 单批灯 / 均匀读签 / 总闸 TC08 同结论。"""
    token = lab.login("dispatcher")
    cid = lab.cert_id(CERT_NO)
    lab.raw_execute("UPDATE cure_cert SET status='已签发' WHERE id=?", (cid,))

    st, lamp = lab.http("GET", f"/api/balances/hanging?batch_no={BATCH_NO}", token=token)
    assert st == 200 and lamp["lamp"] == "red"

    st, board = lab.http("GET", "/api/balances/hanging-board", token=token)
    assert st == 200 and any(i["batch_no"] == BATCH_NO and i["lamp"] == "red" for i in board["items"])

    st, read = lab.http("GET", f"/api/unifys/read-cert?batch_no={BATCH_NO}", token=token)
    assert st == 200 and read["bound"] is False

    st, state = lab.http("GET", "/api/gate/tc08", token=token)
    assert st == 200 and state["lights"]["balance_hanging"] is False

    # 未登录一律 401
    st, _ = lab.http("GET", "/api/balances/hanging?batch_no=" + BATCH_NO)
    assert st == 401


def test_yi_10_shadow_box_never_appears_in_formal_cert_list(lab):
    """禁止两套读引用并写：影子匣是凭证/归档轨，绝不混入签章签发列表。"""
    from services import cert_shadow, certs_svc

    cert_shadow.sink_intent(cert_id=lab.cert_id(CERT_NO), payload={}, actor="dispatcher")
    items = certs_svc.list_items()
    assert all("box_no" not in r for r in items)
    assert [r["cert_no"] for r in items] == [CERT_NO]
