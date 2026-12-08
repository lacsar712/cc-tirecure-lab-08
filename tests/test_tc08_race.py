# -*- coding: utf-8 -*-
"""TC08 · 争用失败测：同批 CERT-08 两侧会话同时抢升签 —— 至多一路成功。

覆盖三层：
  1. HTTP 双会话并发（进程内 http_core.handle + 真线程 + Barrier）；
  2. 服务层双线程直调 promote_cert（SQLite BEGIN IMMEDIATE + 条件更新 + UNIQUE 边）；
  3. 双路都缺戳时两路皆拒、零写入（门闩先于锁竞争）。
另钉住交付脚本 scripts/race_tc08_draft_cert.py 存在且可编译、内含双会话并发。
"""
from __future__ import annotations

import py_compile
import sys
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

CERT_NO = "CERT-08"
BATCH_NO = "BATC-08"
FP = "FP-MOLD-08-RACE-20261208-008"
DURATION_S = 188.8
STAMPS = {"fingerprint": FP, "duration_s": DURATION_S, "mold_cycle_no": "MC-08"}
RACE_SCRIPT = REPO_ROOT / "scripts" / "race_tc08_draft_cert.py"


# ---------------------------------------------------------------- 交付脚本工件

def test_race_00_race_script_artifact_exists_and_is_compilable():
    assert RACE_SCRIPT.is_file(), "缺少 scripts/race_tc08_draft_cert.py"
    py_compile.compile(str(RACE_SCRIPT), doraise=True)
    text = RACE_SCRIPT.read_text(encoding="utf-8")
    assert "threading" in text or "Thread" in text
    assert "Barrier" in text
    assert "/api/login" in text
    assert "/promote" in text
    assert "耗时自检" in text


# ---------------------------------------------------------------- HTTP 双会话

def test_race_01_http_two_sessions_concurrent_promote_at_most_one_winner(lab):
    cid = lab.cert_id(CERT_NO)
    token_a = lab.login("dispatcher")
    token_b = lab.login("dispatcher")

    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, int, dict, float]] = []

    def shoot(tag: str, token: str) -> None:
        barrier.wait()
        t0 = time.perf_counter()
        st, data = lab.http("POST", f"/api/certs/{cid}/promote", dict(STAMPS), token)
        outcomes.append((tag, st, data, (time.perf_counter() - t0) * 1000.0))

    t1 = threading.Thread(target=shoot, args=("A", token_a))
    t2 = threading.Thread(target=shoot, args=("B", token_b))
    wall0 = time.perf_counter()
    t1.start(); t2.start()
    t1.join(20); t2.join(20)
    wall_ms = (time.perf_counter() - wall0) * 1000.0
    assert not t1.is_alive() and not t2.is_alive(), "并发请求超时未结束"

    for tag, st, data, ms in outcomes:
        assert st != 500, (tag, st, data)
    wins = [o for o in outcomes if o[1] == 200]
    rejected = [o for o in outcomes if o[1] in (400, 409)]
    assert len(outcomes) == 2, outcomes
    assert len(wins) == 1, f"同批双升签必须至多一路成功: {outcomes}"
    assert len(rejected) == 1, f"败方必须拿到 400/409 冲突拒绝: {outcomes}"

    # 库表账实：主表一条正式、指纹边一条、时长戳一条，跨表对账平衡
    cert = lab.cert_row(CERT_NO)
    assert cert["status"] == "正式"
    assert lab.fp_edge_count(CERT_NO) == 1
    assert lab.dur_stamp_count(CERT_NO) == 1
    from services import cert_seal
    rec = cert_seal.reconcile()
    assert rec["balanced"] is True
    assert rec["seal_lit_total"] == 1

    # 耗时自检：双路并发在本地 SQLite 上应秒级完成
    assert wall_ms < 10000, wall_ms
    assert max(o[3] for o in outcomes) < 5000


def test_race_02_second_race_after_winner_is_conflict_not_second_formal(lab):
    """胜者落定后，第三路再抢必须冲突，不得产生第二条正式/第二组边。"""
    from services import certs_svc

    cid = lab.cert_id(CERT_NO)
    first = certs_svc.promote_cert(cid, STAMPS, "dispatcher-A")
    assert first["seal"]["seal_lit"] is True

    with pytest.raises(Exception) as ei:
        certs_svc.promote_cert(cid, {**STAMPS, "fingerprint": FP + "-DUP"}, "dispatcher-B")
    assert "抢" in str(ei.value) or "已" in str(ei.value) or "冲突" in str(ei.value)

    assert lab.cert_row(CERT_NO)["status"] == "正式"
    assert lab.fp_edge_count(CERT_NO) == 1
    assert lab.dur_stamp_count(CERT_NO) == 1


# ---------------------------------------------------------------- 服务层真并发

def test_race_03_service_layer_threads_real_db_contention_one_winner(lab):
    from services import certs_svc

    cid = lab.cert_id(CERT_NO)
    barrier = threading.Barrier(2)
    results: list[tuple[str, str]] = []

    def worker(tag: str) -> None:
        barrier.wait()
        try:
            detail = certs_svc.promote_cert(cid, dict(STAMPS), f"dispatcher-{tag}")
            results.append((tag, "ok:" + detail["item"]["status"]))
        except Exception as e:  # 败方预期
            results.append((tag, f"rej:{type(e).__name__}:{e}"))

    threads = [threading.Thread(target=worker, args=(t,)) for t in ("A", "B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
        assert not t.is_alive()

    oks = [r for r in results if r[1].startswith("ok:")]
    rejs = [r for r in results if r[1].startswith("rej:")]
    assert len(oks) == 1, results
    assert len(rejs) == 1, results
    assert lab.table_count("cure_cert", "status='正式'") == 1
    assert lab.table_count("cert_fingerprint_edge") == 1
    assert lab.table_count("cert_duration_stamp") == 1


def test_race_04_concurrent_missing_stamps_both_rejected_zero_writes(lab):
    """争用发生在缺戳签上：两路都被门闩同事务回滚，不存在“谁先偷成”。"""
    from services import certs_svc

    cid = lab.cert_id(CERT_NO)
    barrier = threading.Barrier(2)
    results: list[str] = []

    def worker(tag: str) -> None:
        barrier.wait()
        try:
            certs_svc.promote_cert(cid, {"duration_s": DURATION_S}, f"dispatcher-{tag}")
            results.append("unexpected-ok")
        except ValueError:
            results.append("rejected")

    threads = [threading.Thread(target=worker, args=(t,)) for t in ("A", "B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert results == ["rejected", "rejected"] or sorted(results) == ["rejected", "rejected"]
    assert lab.cert_row(CERT_NO)["status"] == "草稿"
    assert lab.table_count("cert_fingerprint_edge") == 0
    assert lab.table_count("cert_duration_stamp") == 0
