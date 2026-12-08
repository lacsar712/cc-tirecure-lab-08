#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TC08 · 升签并发双请求核验脚本（交付工件，被 tests/test_tc08_race.py::test_race_00 钉住）。

场景：核验台扫到 CERT-08（BATC-08）草稿缺戳签，两个核验会话同时对
``POST /api/certs/<id>/promote`` 发起升签（同一套指纹+时长戳，Barrier 同时放行）。

铁律断言：
  1. 两路都不得 500；恰好一路 200（升正成功），另一路必须 400/409（门闩/争用拒绝）；
  2. 签章主表 cure_cert 仅一条 CERT-08 且 status=正式；指纹边表、时长戳表各恰好一条；
  3. /api/certs/tc08/reconcile 跨表对账 balanced=true、seal_lit_total=1；
  4. 可选 --db 直连 SQLite 做“签章主表 × 指纹齐套边 × 时长戳”跨表联查账实；
  5. 第三路补枪必须冲突（409/400），不得产生第二条正式/第二组边；
  6. 耗时自检：并发墙钟 < 10000ms，单路请求 < 5000ms。

用法：
  python scripts/race_tc08_draft_cert.py \
      --base-url http://127.0.0.1:14400 \
      --db /tmp/tc08-live-data/tirecure.sqlite3 \
      --report /workspace/.tc08-evidence/race-live.json
环境变量：TIRECURE_BASE_URL / TIRECURE_USER / TIRECURE_PASS / TIRECURE_DB。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

CERT_NO = "CERT-08"
BATCH_NO = "BATC-08"
DURATION_S = 188.8
WALL_LIMIT_MS = 10000.0
CALL_LIMIT_MS = 5000.0


def log(msg: str = "") -> None:
    print(msg, flush=True)


class HttpError(Exception):
    def __init__(self, status: int, payload: dict):
        super().__init__(f"HTTP {status}: {payload}")
        self.status = status
        self.payload = payload


def http_call(base_url: str, method: str, path: str, token: str | None = None,
             body: dict | None = None, timeout: float = 15.0) -> tuple[int, dict]:
    url = base_url.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["X-Tirecure-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"_raw": raw}
        return e.code, payload
    except urllib.error.URLError as e:
        raise HttpError(0, {"error": f"无法连接 {url}: {e}"}) from e


def login(base_url: str, username: str, password: str) -> str:
    st, data = http_call(base_url, "POST", "/api/login",
                         body={"username": username, "password": password})
    if st != 200 or not data.get("token"):
        raise RuntimeError(f"登录 {username} 失败: status={st} data={data}")
    return data["token"]


def find_cert_id(base_url: str, token: str, cert_no: str) -> int:
    st, data = http_call(base_url, "GET", "/api/certs", token=token)
    if st != 200:
        raise RuntimeError(f"读取签发列表失败: {st} {data}")
    for item in data.get("items", []):
        if item.get("cert_no") == cert_no:
            return int(item["id"])
    raise RuntimeError(f"签发列表中找不到 {cert_no}: {[i.get('cert_no') for i in data.get('items', [])]}")


def direct_db_reconcile(db_path: str) -> dict:
    """直连 SQLite 只读联查：主表正式条数 + 两边表条数 + 跨表批号/签号一致。"""
    uri = f"file:{Path(db_path).resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=8)
    conn.row_factory = sqlite3.Row
    try:
        cert = conn.execute(
            "SELECT id, cert_no, batch_no, status FROM cure_cert WHERE cert_no=?",
            (CERT_NO,),
        ).fetchone()
        fp = conn.execute(
            "SELECT cert_no, batch_no, fingerprint FROM cert_fingerprint_edge WHERE cert_no=?",
            (CERT_NO,),
        ).fetchone()
        dur = conn.execute(
            "SELECT cert_no, batch_no, duration_s, stamped_at FROM cert_duration_stamp WHERE cert_no=?",
            (CERT_NO,),
        ).fetchone()
        formal_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM cure_cert WHERE status IN ('正式','已签发')"
        ).fetchone()["c"]
        fp_total = conn.execute("SELECT COUNT(*) AS c FROM cert_fingerprint_edge").fetchone()["c"]
        dur_total = conn.execute("SELECT COUNT(*) AS c FROM cert_duration_stamp").fetchone()["c"]
    finally:
        conn.close()

    problems: list[str] = []
    if cert is None:
        problems.append("主表无 CERT-08")
    else:
        if cert["status"] != "正式":
            problems.append(f"主表状态={cert['status']}（应为 正式）")
        if formal_cnt != 1:
            problems.append(f"正式档签条数={formal_cnt}（应恰为 1）")
    if fp is None or not fp["fingerprint"]:
        problems.append("指纹齐套边缺行或指纹空")
    elif fp["batch_no"] != BATCH_NO:
        problems.append(f"指纹边批号={fp['batch_no']} 与主表 {BATCH_NO} 不一致")
    if dur is None or not dur["stamped_at"] or float(dur["duration_s"]) <= 0:
        problems.append("时长戳缺行/非法")
    elif dur["batch_no"] != BATCH_NO:
        problems.append(f"时长戳批号={dur['batch_no']} 与主表 {BATCH_NO} 不一致")
    if fp_total != 1 or dur_total != 1:
        problems.append(f"边表总行数 fp={fp_total} dur={dur_total}（应各为 1）")
    return {
        "db_path": db_path,
        "cert": dict(cert) if cert else None,
        "fingerprint_edge": dict(fp) if fp else None,
        "duration_stamp": dict(dur) if dur else None,
        "formal_count": formal_cnt,
        "fp_edge_total": fp_total,
        "dur_stamp_total": dur_total,
        "cross_table_balanced": not problems,
        "problems": problems,
    }


def run(base_url: str, user: str, password: str, db_path: str | None,
        do_reset: bool, report_path: str | None) -> int:
    report: dict = {"base_url": base_url, "cert_no": CERT_NO, "batch_no": BATCH_NO}
    failures: list[str] = []

    log("=" * 72)
    log("TC08 升签并发双请求核验 · 双会话抢升 CERT-08（BATC-08）")
    log("=" * 72)
    log(f"服务地址：{base_url}")

    # 0) 健康/登录：两个独立会话
    try:
        token_a = login(base_url, user, password)
        token_b = login(base_url, user, password)
    except Exception as e:
        log(f"[FATAL] 双会话登录失败：{e}")
        report["fatal"] = str(e)
        _write_report(report_path, report)
        return 2
    log(f"[1/6] 双会话登录成功：session-A={token_a[:8]}… session-B={token_b[:8]}…（/api/login ×2）")

    # 1) 复位夹具（可重复演练）
    if do_reset:
        st, data = http_call(base_url, "POST", "/api/tc08/reset", token=token_a, body={})
        if st != 200:
            failures.append(f"复位夹具失败 status={st} data={data}")
            log(f"[2/6] 复位失败：{st} {data}")
        else:
            log(f"[2/6] 夹具已复位为草稿缺戳态：{data.get('reset')}")
    else:
        log("[2/6] 跳过复位（--no-reset）")

    cid = find_cert_id(base_url, token_a, CERT_NO)
    log(f"       解析 {CERT_NO} -> id={cid}（GET /api/certs）")
    report["cert_id"] = cid

    # 2) Barrier 双线程并发抢升（同一套戳，同一批）
    run_fp = f"FP-MOLD-08-RACE-LIVE-{time.strftime('%Y%m%d%H%M%S')}"
    stamps = {
        "fingerprint": run_fp,
        "duration_s": DURATION_S,
        "mold_cycle_no": "MC-08",
        "mold_lot": "MOLD-08",
        "source_rheo_no": "RHEO-08",
    }
    barrier = threading.Barrier(2)
    outcomes: list[dict] = []
    out_lock = threading.Lock()

    def shoot(tag: str, token: str) -> None:
        barrier.wait()  # 两个请求同一刻发出
        t0 = time.perf_counter()
        st, data = http_call(
            base_url, "POST", f"/api/certs/{cid}/promote", token=token, body=stamps,
            timeout=20.0,
        )
        ms = (time.perf_counter() - t0) * 1000.0
        with out_lock:
            outcomes.append({"tag": tag, "status": st, "ms": round(ms, 1),
                             "error": data.get("error"), "conflict": bool(data.get("conflict")),
                             "seal_lit": (data.get("seal") or {}).get("seal_lit")})

    threads = [threading.Thread(target=shoot, args=("A", token_a), name="race-A"),
               threading.Thread(target=shoot, args=("B", token_b), name="race-B")]
    wall0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    wall_ms = (time.perf_counter() - wall0) * 1000.0

    alive = [t.name for t in threads if t.is_alive()]
    if alive:
        failures.append(f"并发线程超时未结束：{alive}")
    outcomes.sort(key=lambda o: o["tag"])
    report["race"] = {"wall_ms": round(wall_ms, 1), "outcomes": outcomes, "fingerprint": run_fp}

    log("[3/6] 并发抢升结果（Barrier 同时放行，POST /api/certs/%d/promote）：" % cid)
    for o in outcomes:
        log(f"       会话{o['tag']}: HTTP {o['status']}  耗时 {o['ms']}ms"
            + (f"  conflict={o['conflict']}" if o.get("conflict") else "")
            + (f"  seal_lit={o['seal_lit']}" if o["status"] == 200 else "")
            + (f"  拒绝原因：{o['error']}" if o.get("error") else ""))

    wins = [o for o in outcomes if o["status"] == 200]
    rejects = [o for o in outcomes if o["status"] in (400, 409)]
    server_errs = [o for o in outcomes if o["status"] >= 500]
    if len(outcomes) != 2:
        failures.append(f"并发结果数={len(outcomes)}，应为 2")
    if server_errs:
        failures.append(f"出现 5xx：{server_errs}")
    if len(wins) != 1:
        failures.append(f"成功路数={len(wins)}，必须恰好 1（同批双升签至多一路）")
    if len(rejects) != 1:
        failures.append(f"拒绝路数={len(rejects)}，败方必须拿到 400/409")

    max_call_ms = max((o["ms"] for o in outcomes), default=0.0)
    timing_ok = wall_ms < WALL_LIMIT_MS and max_call_ms < CALL_LIMIT_MS
    report["timing"] = {"wall_ms": round(wall_ms, 1), "wall_limit_ms": WALL_LIMIT_MS,
                        "max_call_ms": max_call_ms, "call_limit_ms": CALL_LIMIT_MS, "pass": timing_ok}
    log(f"[4/6] 耗时自检：并发墙钟 {wall_ms:.1f}ms（限 <{WALL_LIMIT_MS:.0f}ms）；"
        f"单路最大 {max_call_ms:.1f}ms（限 <{CALL_LIMIT_MS:.0f}ms）"
        + ("  -> 通过" if timing_ok else "  -> 不通过"))
    if not timing_ok:
        failures.append("耗时自检未通过（超过阈值）")

    # 3) HTTP 跨表对账
    st, rec = http_call(base_url, "GET", "/api/certs/tc08/reconcile", token=token_a)
    report["reconcile_api"] = rec if st == 200 else {"status": st, "data": rec}
    if st != 200:
        failures.append(f"对账接口失败 status={st}")
    else:
        log("[5/6] 跨表双写联查账实对账（GET /api/certs/tc08/reconcile）：")
        for line in rec.get("lines", []):
            log(f"       · {line}")
        if not rec.get("balanced"):
            failures.append(f"HTTP 对账不平衡：mismatches={rec.get('mismatches')} orphan={rec.get('orphan_edges')}")
        if rec.get("seal_lit_total") != 1:
            failures.append(f"seal_lit_total={rec.get('seal_lit_total')}，应为 1")
        if rec.get("fp_edge_total") != 1 or rec.get("dur_stamp_total") != 1:
            failures.append(f"边表行数 fp={rec.get('fp_edge_total')} dur={rec.get('dur_stamp_total')}，应各为 1")

    # 4) 第三路补枪：必须冲突
    st3, data3 = http_call(
        base_url, "POST", f"/api/certs/{cid}/promote", token=token_b,
        body={**stamps, "fingerprint": run_fp + "-THIRD"}, timeout=20.0,
    )
    report["third_shot"] = {"status": st3, "error": data3.get("error"), "conflict": data3.get("conflict")}
    log(f"       第三路补枪（异指纹再抢）：HTTP {st3} {data3.get('error') or ''}")
    if st3 not in (400, 409):
        failures.append(f"第三路补枪应被 400/409 拒绝，实际 {st3}")

    # 5) 直连 SQLite 跨表联查（可选）
    if db_path and Path(db_path).is_file():
        dbrec = direct_db_reconcile(db_path)
        report["db_cross_check"] = dbrec
        log("[6/6] 直连 SQLite 跨表账实联查：")
        log(f"       主表：{dbrec['cert']}")
        log(f"       指纹边：{dbrec['fingerprint_edge']}")
        log(f"       时长戳：{dbrec['duration_stamp']}")
        log(f"       计数：正式档={dbrec['formal_count']} 指纹边={dbrec['fp_edge_total']} 时长戳={dbrec['dur_stamp_total']}")
        if not dbrec["cross_table_balanced"]:
            failures.extend("DB 跨表联查：" + p for p in dbrec["problems"])
    elif db_path:
        log(f"[6/6] 指定的 --db 不存在，跳过直连联查：{db_path}")
    else:
        log("[6/6] 未提供 --db/TIRECURE_DB，以 HTTP 对账为准（跨表联查由 reconcile 完成）")

    # 汇总
    log("-" * 72)
    if failures:
        log("核验结论：不通过 ❌")
        for f in failures:
            log(f"  - {f}")
        report["pass"] = False
        _write_report(report_path, report)
        log("耗时自检：失败")
        return 1
    log("核验结论：通过 ✅ —— 双会话抢升恰一路成功，主表/指纹边/时长戳跨表账实平衡，败方与补枪均被拒。")
    log(f"耗时自检：通过（并发墙钟 {wall_ms:.0f}ms < {WALL_LIMIT_MS:.0f}ms；单路最大 {max_call_ms:.0f}ms < {CALL_LIMIT_MS:.0f}ms）")
    report["pass"] = True
    _write_report(report_path, report)
    return 0


def _write_report(report_path: str | None, report: dict) -> None:
    if not report_path:
        return
    try:
        p = Path(report_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"报告已写入：{p}")
    except Exception as e:  # 报告写入失败不影响核验结论
        log(f"[warn] 报告写入失败：{e}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TC08 同批双会话抢升签并发核验")
    ap.add_argument("--base-url", default=os.environ.get("TIRECURE_BASE_URL", "http://127.0.0.1:14400"))
    ap.add_argument("--user", default=os.environ.get("TIRECURE_USER", "dispatcher"))
    ap.add_argument("--password", default=os.environ.get("TIRECURE_PASS", "tirecure"))
    ap.add_argument("--db", default=os.environ.get("TIRECURE_DB") or None,
                    help="可选：tirecure.sqlite3 路径，用于直连跨表联查")
    ap.add_argument("--report", default=os.environ.get("TC08_RACE_REPORT") or None)
    ap.add_argument("--no-reset", action="store_true", help="发起前不调用 /api/tc08/reset")
    args = ap.parse_args(argv)
    try:
        return run(args.base_url, args.user, args.password, args.db,
                   not args.no_reset, args.report)
    except KeyboardInterrupt:
        log("\n中断")
        return 130


if __name__ == "__main__":
    sys.exit(main())
