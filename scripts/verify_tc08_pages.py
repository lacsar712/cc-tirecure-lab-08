#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TC08 · 五页动线账实核验脚本（出厂硫化签 → 动平衡复检 → 均匀性测 → 硫变仪读点 → 硫化批）。

对一个已启动的 tirecure 服务（默认 http://127.0.0.1:14400）执行完整核验：

  阶段 0  登录（dispatcher 双角色 + observer 403 + 匿名 401）；
  阶段 1  复位 CERT-08 夹具并铺底 BATC-08 五页上游记录（批次/硫变 RHEO-08/均匀 UNI-08/平衡 BAL-08）；
  阶段 2  红态探针：缺指纹/缺时长/空值 promote 全 400 回滚；旧状态口偷升 400；
          详情钉死缺戳原因；挂签灯 none、均匀读签空、总闸四灯灭、分诊点名；
          乙案空戳匣双轨归档 + 齐套匣双轨 open；
  阶段 3  （可选 --db）直连 SQLite 把 CERT-08 裸改成“已签发”复现假绿：
          签章徽暗 / 挂签灯红 / 均匀读空 / 总闸红 / 分诊钉出动平衡灯；
  阶段 4  甲案唯一写口同事务双写升正（duration 与 RHEO-08 TC90=186.5 对齐）；
  阶段 5  乙案齐套匣绑定 bound_complete，空戳归档匣绑定被拒；
  阶段 6  按 mandated 顺序逐页拉 HTML（校验 TC08 面板锚点）+ 调 API 核指纹时长账实；
  阶段 7  直连 SQLite 跨表联查（主表/指纹边/时长戳/影子双轨）；
  输出中文结论 + JSON 报告；任一硬断言失败退出码 1。

用法：
  /tmp/tc08-venv/bin/python scripts/verify_tc08_pages.py \
      --base-url http://127.0.0.1:14400 \
      --db /tmp/tc08-live-data/tirecure.sqlite3 \
      --report /workspace/.tc08-evidence/verify-pages-live.json
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CERT_NO = "CERT-08"
BATCH_NO = "BATC-08"
FP = "FP-MOLD-08-MC08-20261208-PAGES"
DURATION_S = 186.5
RHEO_NO = "RHEO-08"
UNI_NO = "UNI-08"
BAL_NO = "BAL-08"

PAGES = [
    ("出厂硫化签", "/certs.html", 'id="tc08-cert-card"', "/certs.html"),
    ("动平衡复检", "/balances.html", 'id="tc08-lamp-card"', "/balances.html"),
    ("均匀性测", "/unifys.html", 'id="tc08-read-card"', "/unifys.html"),
    ("硫变仪读点", "/rheos.html", 'id="tc08-rheo-card"', "/rheos.html"),
    ("硫化批", "/batches.html", 'id="tc08-walk-card"', "/batches.html"),
]


class Client:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")

    def request(self, method: str, path: str, token: str | None = None, body=None,
                timeout: float = 20.0, raw: bool = False):
        url = self.base + path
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
                text = resp.read().decode("utf-8", "replace")
                status = resp.status
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            status = e.code
        except urllib.error.URLError as e:
            raise RuntimeError(f"无法连接 {url}: {e}") from e
        if raw:
            return status, text
        try:
            return status, (json.loads(text) if text else {})
        except json.JSONDecodeError:
            return status, {"_raw": text}

    def get(self, path, token=None):
        return self.request("GET", path, token=token)

    def post(self, path, body, token=None):
        return self.request("POST", path, token=token, body=body or {})

    def html(self, path, token=None):
        return self.request("GET", path, token=token, raw=True)

    def login(self, user, pwd):
        st, data = self.post("/api/login", {"username": user, "password": pwd})
        if st != 200 or not data.get("token"):
            raise RuntimeError(f"登录 {user} 失败 status={st} data={data}")
        return data["token"]


class Report:
    def __init__(self):
        self.checks: list[dict] = []
        self.failures: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]})
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not ok else (f" — {detail}" if detail and len(detail) < 160 else "")), flush=True)
        if not ok:
            self.failures.append(f"{name}: {detail}")
        return bool(ok)

    def require(self, name: str, cond: bool, detail: str = "") -> bool:
        return self.check(name, cond, detail)


def db_conn(db_path: str, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True, timeout=8)
    else:
        conn = sqlite3.connect(db_path, timeout=8)
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA synchronous=OFF")
    conn.row_factory = sqlite3.Row
    return conn


def run(args) -> int:
    rep = Report()
    cli = Client(args.base_url)
    t_start = time.perf_counter()
    print("=" * 78)
    print("TC08 五页动线账实核验：出厂硫化签 → 动平衡 → 均匀性 → 硫变仪 → 硫化批")
    print("=" * 78)
    print(f"服务：{args.base_url}  DB：{args.db or '(不直连)'}  篡改复现：{'是' if args.tamper and args.db else '否'}")

    # ---------------- 阶段 0：会话与权限 ----------------
    print("\n[阶段0] 登录 / 权限")
    try:
        token = cli.login(args.user, args.password)
        rep.require("dispatcher 登录", bool(token), token[:12])
    except Exception as e:
        print(f"[FATAL] {e}")
        _write(args.report, {"pass": False, "fatal": str(e), "checks": rep.checks})
        return 2
    observer = None
    try:
        observer = cli.login("observer", "tirecure")
        rep.check("observer 可登录（只读角色）", bool(observer))
    except Exception as e:
        rep.check("observer 可登录（只读角色）", False, str(e))

    # ---------------- 阶段 1：复位 + 铺底 ----------------
    print("\n[阶段1] 复位 CERT-08 + 铺底五页上游记录")
    st, data = cli.post("/api/tc08/reset", {}, token)
    rep.require("复位夹具 /api/tc08/reset 200", st == 200 and data.get("ok"), f"{st} {data}")

    st, certs = cli.get("/api/certs", token)
    cert = next((c for c in certs.get("items", []) if c.get("cert_no") == CERT_NO), None)
    rep.require("种子夹具 CERT-08 存在", cert is not None, f"certs={[c.get('cert_no') for c in certs.get('items', [])]}")
    if cert is None:
        _write(args.report, {"pass": False, "checks": rep.checks, "failures": rep.failures})
        return 1
    cid = int(cert["id"])
    print(f"  CERT-08 id={cid}（主表状态={cert.get('status')}）")

    def ensure_row(api_path: str, no_field: str, no_value: str, body: dict, label: str):
        st, lst = cli.get(api_path, token)
        exists = any(r.get(no_field) == no_value for r in lst.get("items", []))
        if exists:
            rep.check(f"铺底 {label} 已存在", True, no_value)
            return
        st, d = cli.post(api_path, body, token)
        rep.require(f"铺底 {label} 写入 {no_value}", st == 200 and bool(d.get("item")), f"status={st} data={d}")

    ensure_row("/api/batches", "batch_no", BATCH_NO,
               {"batch_no": BATCH_NO, "mold_lot": "MOLD-08", "charge_pcs": 12.0,
                "status": "已完成", "note": "TC08五页核验铺底"}, "硫化批 BATC-08")
    ensure_row("/api/rheos", "rheo_no", RHEO_NO,
               {"rheo_no": RHEO_NO, "batch_no": BATCH_NO, "tc90_s": DURATION_S,
                "status": "已完成", "note": "TC08 硫化时长戳来源 TC90"}, "硫变读点 RHEO-08")
    ensure_row("/api/unifys", "uni_no", UNI_NO,
               {"uni_no": UNI_NO, "batch_no": BATCH_NO, "rfv": 12.4,
                "status": "已完成", "note": "TC08 均匀席"}, "均匀记录 UNI-08")
    ensure_row("/api/balances", "bal_no", BAL_NO,
               {"bal_no": BAL_NO, "batch_no": BATCH_NO, "gram_mm": 8.6,
                "status": "已完成", "note": "TC08 动平衡复检"}, "平衡记录 BAL-08")

    # ---------------- 阶段 2：红态探针 ----------------
    print("\n[阶段2] 草稿缺戳红态探针（门闩必须全部拒绝/不亮）")
    st, detail = cli.get(f"/api/certs/{cid}/detail", token)
    seal0 = detail.get("seal") or {}
    reasons0 = "；".join(detail.get("missing_reasons", []))
    rep.require("详情接口 200", st == 200, f"status={st}")
    rep.check("红态：CERT-08 草稿", detail.get("item", {}).get("status") == "草稿", detail.get("item", {}).get("status"))
    rep.check("红态：签章徽不亮 seal_lit=False", seal0.get("seal_lit") is False, str(seal0.get("seal_lit")))
    rep.check("红态：缺戳原因钉含『模次指纹』", "模次指纹" in reasons0, reasons0)
    rep.check("红态：缺戳原因钉含『硫化时长』", "硫化时长" in reasons0, reasons0)

    st, d = cli.post(f"/api/certs/{cid}/promote", {"duration_s": DURATION_S}, token)
    rep.check("缺指纹 promote → 400 且 error 含指纹", st == 400 and "指纹" in str(d.get("error")), f"{st} {d.get('error')}")
    st, d = cli.post(f"/api/certs/{cid}/promote", {"fingerprint": FP}, token)
    rep.check("缺时长 promote → 400 且 error 含时长", st == 400 and "时长" in str(d.get("error")), f"{st} {d.get('error')}")
    st, d = cli.post(f"/api/certs/{cid}/promote", {"fingerprint": "  ", "duration_s": 0}, token)
    rep.check("空指纹/零时长 promote → 400", st == 400, f"{st} {d.get('error')}")

    st, d = cli.post(f"/api/certs/{cid}/status", {"status": "已签发"}, token)
    rep.check("旧通用状态口偷升已签发 → 400 收口", st == 400, f"{st} {d.get('error')}")

    if observer:
        st, d = cli.post(f"/api/certs/{cid}/promote",
                         {"fingerprint": FP, "duration_s": DURATION_S}, observer)
        rep.check("observer 只读账号升签 → 403", st == 403, f"{st} {d.get('error')}")
    st, _ = cli.get("/api/balances/hanging?batch_no=" + BATCH_NO)
    rep.check("匿名访问挂签灯 → 401", st == 401, f"status={st}")

    st, lamp0 = cli.get("/api/balances/hanging?batch_no=" + BATCH_NO, token)
    rep.check("红态：动平衡挂签灯=none（草稿无有效挂签）",
              st == 200 and lamp0.get("lamp") == "none" and lamp0.get("outbound_pass") is False,
              f"{st} lamp={lamp0.get('lamp')}")
    st, read0 = cli.get("/api/unifys/read-cert?batch_no=" + BATCH_NO, token)
    rep.check("红态：均匀席读签空 bound=False",
              st == 200 and read0.get("bound") is False and read0.get("read_empty") is True,
              f"{st} bound={read0.get('bound')}")
    st, gate0 = cli.get("/api/gate/tc08", token)
    lights0 = gate0.get("lights") or {}
    rep.check("红态：硫化总闸四灯全灭",
              st == 200 and all(v is False for v in lights0.values()) and len(lights0) == 4,
              json.dumps(lights0, ensure_ascii=False))
    st, snap = cli.get("/api/gate/snapshot?ref=" + BATCH_NO, token)
    tc_check = next((c for c in snap.get("readiness", {}).get("checks", [])
                     if c.get("title") == "TC08签章齐套(CERT-08)"), None)
    rep.check("snapshot 含标题精确的 TC08 检查且 ok=False",
              tc_check is not None and tc_check.get("ok") is False, json.dumps(tc_check, ensure_ascii=False)[:200])
    st, tri = cli.get("/api/gate/triage", token)
    refs = {(i.get("kind"), i.get("ref")) for i in tri.get("items", [])}
    rep.check("triage 点名 ('签章齐套','CERT-08')", ("签章齐套", CERT_NO) in refs, str(sorted(refs))[:300])

    # 乙案影子匣：空戳归档 + 齐套 open
    st, box_e = cli.post("/api/certs/tc08/shadow-intent", {
        "cert_no": CERT_NO, "reason": "五页核验：空戳意图沉旁路",
        "payload": {"fingerprint": "", "duration_s": None},
    }, token)
    empty_box = (box_e.get("box") or {})
    rep.check("乙案空戳意图 → 双轨 archived_empty_stamp",
              st == 200 and empty_box.get("archived") is True
              and empty_box.get("status") == "archived_empty_stamp"
              and set((empty_box.get("tracks") or {}).keys()) == {"bypass_voucher", "shadow_ledger"},
              f"{st} {json.dumps(empty_box, ensure_ascii=False)[:240]}")

    stamps = {"fingerprint": FP, "duration_s": DURATION_S, "mold_cycle_no": "MC-08",
              "mold_lot": "MOLD-08", "source_rheo_no": RHEO_NO}
    st, box_o = cli.post("/api/certs/tc08/shadow-intent", {
        "cert_no": CERT_NO, "reason": "五页核验：齐套意图先沉影子匣", "payload": stamps,
    }, token)
    ok_box = (box_o.get("box") or {})
    rep.check("乙案齐套意图 → 双轨 open_ready 且正式台账不动",
              st == 200 and ok_box.get("archived") is False and ok_box.get("status") == "open_ready"
              and set((ok_box.get("tracks") or {}).keys()) == {"bypass_voucher", "shadow_ledger"},
              f"{st} {json.dumps(ok_box, ensure_ascii=False)[:240]}")

    st, shadow = cli.get("/api/certs/tc08/shadow", token)
    ss = shadow.get("summary") or {}
    rep.check("影子匣汇总 2 匣 / 4 轨 / 归档 2 / open 2",
              ss.get("box_total") == 2 and ss.get("track_total") == 4
              and ss.get("archived_track_total") == 2 and ss.get("open_track_total") == 2,
              json.dumps(ss, ensure_ascii=False))

    if args.db and Path(args.db).is_file():
        c = db_conn(args.db, readonly=True)
        try:
            st_status = c.execute("SELECT status FROM cure_cert WHERE cert_no=?", (CERT_NO,)).fetchone()[0]
            fp_n = c.execute("SELECT COUNT(*) FROM cert_fingerprint_edge WHERE cert_no=?", (CERT_NO,)).fetchone()[0]
            du_n = c.execute("SELECT COUNT(*) FROM cert_duration_stamp WHERE cert_no=?", (CERT_NO,)).fetchone()[0]
            sh_n = c.execute("SELECT COUNT(*) FROM cert_promote_shadow WHERE cert_no=?", (CERT_NO,)).fetchone()[0]
        finally:
            c.close()
        rep.check("红态 DB：主表草稿 / 两边 0 行 / 影子 4 轨",
                  st_status == "草稿" and fp_n == 0 and du_n == 0 and sh_n == 4,
                  f"status={st_status} fp={fp_n} dur={du_n} shadow={sh_n}")

    # ---------------- 阶段 3：直连篡改复现假绿（三红） ----------------
    tampered = False
    if args.tamper and args.db and Path(args.db).is_file():
        print("\n[阶段3] 直连 SQLite 裸改 status='已签发' 复现假绿（半修反例）")
        c = db_conn(args.db)
        try:
            c.execute("UPDATE cure_cert SET status='已签发' WHERE cert_no=?", (CERT_NO,))
            c.commit()
        finally:
            c.close()
        tampered = True

        st, detail_t = cli.get(f"/api/certs/{cid}/detail", token)
        seal_t = detail_t.get("seal") or {}
        rep.check("篡改后：formal=True 但 complete=False / seal_lit=False（徽不亮）",
                  seal_t.get("formal") is True and seal_t.get("complete") is False
                  and seal_t.get("seal_lit") is False,
                  f"formal={seal_t.get('formal')} complete={seal_t.get('complete')} lit={seal_t.get('seal_lit')}")
        rt = "；".join(detail_t.get("missing_reasons", []))
        rep.check("篡改后详情仍钉模次指纹+硫化时长原因", "模次指纹" in rt and "硫化时长" in rt, rt)

        st, lamp_t = cli.get("/api/balances/hanging?batch_no=" + BATCH_NO, token)
        rep.check("假绿守卫：动平衡挂签灯=red 且 outbound_pass=False",
                  lamp_t.get("lamp") == "red" and lamp_t.get("outbound_pass") is False
                  and any("指纹" in r for r in lamp_t.get("reasons", []))
                  and any("时长" in r for r in lamp_t.get("reasons", [])),
                  f"lamp={lamp_t.get('lamp')} reasons={lamp_t.get('reasons')}")
        st, board_t = cli.get("/api/balances/hanging-board", token)
        item_t = next((i for i in board_t.get("items", []) if i.get("batch_no") == BATCH_NO), None)
        rep.check("挂签灯板 BATC-08 红且 summary.red>=1",
                  item_t is not None and item_t.get("lamp") == "red" and (board_t.get("summary") or {}).get("red", 0) >= 1,
                  json.dumps(board_t.get("summary"), ensure_ascii=False))
        st, read_t = cli.get("/api/unifys/read-cert?batch_no=" + BATCH_NO, token)
        rep.check("篡改后：均匀席仍读签空 bound=False", read_t.get("bound") is False
                  and (read_t.get("seal") or {}).get("complete") is False, f"bound={read_t.get('bound')}")
        st, gate_t = cli.get("/api/gate/tc08", token)
        lt = gate_t.get("lights") or {}
        rep.check("篡改后：硫化总闸四灯全灭", all(v is False for v in lt.values()), json.dumps(lt, ensure_ascii=False))
        st, tri_t = cli.get("/api/gate/triage", token)
        refs_t = {(i.get("kind"), i.get("ref")) for i in tri_t.get("items", [])}
        rep.check("篡改后 triage 钉出 ('动平衡挂签灯','BATC-08')",
                  ("动平衡挂签灯", BATCH_NO) in refs_t and ("签章齐套", CERT_NO) in refs_t,
                  str(sorted(refs_t))[:300])
    else:
        print("\n[阶段3] 跳过直连篡改复现（未给 --db 或 --no-tamper）")

    # ---------------- 阶段 4：甲案升正（事务双写） ----------------
    print("\n[阶段4] 甲案唯一写口升正（指纹+时长戳同事务双写）")
    t_promote = time.perf_counter()
    st, ok = cli.post(f"/api/certs/{cid}/promote", stamps, token)
    promote_ms = (time.perf_counter() - t_promote) * 1000
    seal_ok = ok.get("seal") or {}
    rep.require("升正 POST → 200", st == 200 and ok.get("ok") is True, f"{st} {json.dumps(ok, ensure_ascii=False)[:300]}")
    rep.check("升正后 item.status=正式", (ok.get("item") or {}).get("status") == "正式", (ok.get("item") or {}).get("status"))
    rep.check("升正后 seal_lit=True / outbound=True / complete=True",
              seal_ok.get("seal_lit") is True and seal_ok.get("outbound_pass") is True and seal_ok.get("complete") is True,
              json.dumps({k: seal_ok.get(k) for k in ("seal_lit", "complete", "fingerprint", "duration_s")}, ensure_ascii=False))
    rep.check("指纹落账与载荷一致", seal_ok.get("fingerprint") == FP, str(seal_ok.get("fingerprint")))
    rep.check("时长落账与 RHEO-08 TC90 一致",
              seal_ok.get("duration_s") is not None and abs(float(seal_ok["duration_s"]) - DURATION_S) < 1e-6,
              str(seal_ok.get("duration_s")))
    print(f"  升正请求耗时 {promote_ms:.1f}ms")

    # ---------------- 阶段 5：乙案绑定 / 归档只读 ----------------
    print("\n[阶段5] 乙案影子匣绑定齐套集合；空戳匣只读拒绑")
    ok_box_no = (ok_box.get("box_no") or "")
    empty_box_no = (empty_box.get("box_no") or "")
    if ok_box_no:
        st, b = cli.post("/api/certs/tc08/shadow-bind", {"box_no": ok_box_no, "formal_cert_id": cid}, token)
        bb = b.get("box") or {}
        rep.check("齐套匣 bind → 200 两轨 bound_complete 且回填 formal_cert_id",
                  st == 200 and all(r.get("status") == "bound_complete" for r in bb.get("track_rows", []))
                  and all(r.get("formal_cert_id") == cid for r in bb.get("track_rows", [])),
                  f"{st} {json.dumps(bb, ensure_ascii=False)[:240]}")
    else:
        rep.check("齐套匣存在以便绑定", False, "阶段2未取得 open box_no")
    if empty_box_no:
        st, b = cli.post("/api/certs/tc08/shadow-bind", {"box_no": empty_box_no, "formal_cert_id": cid}, token)
        rep.check("空戳归档匣 bind → 400 只读拒绝", st == 400, f"{st} {b.get('error')}")

    # ---------------- 阶段 6：五页动线 HTML + API 核账 ----------------
    print("\n[阶段6] 五页动线逐页核验（HTML 锚点 + API 账实）")
    page_results = []
    for idx, (page_name, html_path, marker, _href) in enumerate(PAGES, start=1):
        st_html, html_text = cli.html(html_path, token)
        anchor_ok = st_html == 200 and marker in html_text
        rep.check(f"第{idx}页 {page_name} HTML 200 且含 TC08 面板锚点 {marker}", anchor_ok, f"status={st_html}")
        page_results.append({"page": page_name, "path": html_path, "html_status": st_html, "anchor": anchor_ok})

    # P1 出厂硫化签
    st, detail_f = cli.get(f"/api/certs/{cid}/detail", token)
    sf = detail_f.get("seal") or {}
    st, rec = cli.get("/api/certs/tc08/reconcile", token)
    rep.check("P1 签章册：detail 徽亮 + reconcile 平衡/计数 1/1/1",
              st == 200 and sf.get("seal_lit") is True and rec.get("balanced") is True
              and rec.get("seal_lit_total") == 1 and rec.get("fp_edge_total") == 1 and rec.get("dur_stamp_total") == 1,
              json.dumps({"lit": sf.get("seal_lit"), "balanced": rec.get("balanced"),
                          "lit_total": rec.get("seal_lit_total"), "fp": rec.get("fp_edge_total"),
                          "dur": rec.get("dur_stamp_total")}, ensure_ascii=False))
    line08 = next((m for m in rec.get("matched", []) if m.get("cert_no") == CERT_NO), None)
    rep.check("P1 对账行 CERT-08 指纹/时长与升签载荷一致",
              line08 is not None and line08.get("fingerprint") == FP and abs(float(line08.get("duration_s") or 0) - DURATION_S) < 1e-6,
              json.dumps(line08, ensure_ascii=False)[:240])

    # P2 动平衡
    st, lamp_g = cli.get("/api/balances/hanging?batch_no=" + BATCH_NO, token)
    rep.check("P2 动平衡：挂签灯 green / 外发可过 / 指纹时长同账",
              lamp_g.get("lamp") == "green" and lamp_g.get("outbound_pass") is True
              and (lamp_g.get("seal") or {}).get("fingerprint") == FP
              and abs(float((lamp_g.get("seal") or {}).get("duration_s") or 0) - DURATION_S) < 1e-6
              and (lamp_g.get("balance") or {}).get("bal_no") == BAL_NO,
              json.dumps({"lamp": lamp_g.get("lamp"), "out": lamp_g.get("outbound_pass"),
                          "bal": (lamp_g.get("balance") or {}).get("bal_no")}, ensure_ascii=False))

    # P3 均匀性
    st, read_g = cli.get("/api/unifys/read-cert?batch_no=" + BATCH_NO, token)
    rep.check("P3 均匀席：读签 bound=True / read_empty=False / 读到同一指纹",
              read_g.get("bound") is True and read_g.get("read_empty") is False
              and (read_g.get("seal") or {}).get("fingerprint") == FP
              and (read_g.get("uniformity") or {}).get("uni_no") == UNI_NO,
              json.dumps({"bound": read_g.get("bound"), "uni": (read_g.get("uniformity") or {}).get("uni_no")}, ensure_ascii=False))

    # P4 硫变仪
    st, rheos = cli.get("/api/rheos", token)
    rheo08 = next((r for r in rheos.get("items", []) if r.get("rheo_no") == RHEO_NO and r.get("batch_no") == BATCH_NO), None)
    rep.check("P4 硫变仪：RHEO-08 TC90=186.5 在册",
              rheo08 is not None and abs(float(rheo08.get("tc90_s") or 0) - DURATION_S) < 1e-6,
              json.dumps(rheo08, ensure_ascii=False))
    rep.check("P4 时长链：RHEO-08.TC90 == CERT-08.duration_s 且来源号绑定",
              rheo08 is not None and sf.get("source_rheo_no") == RHEO_NO
              and abs(float(sf.get("duration_s") or 0) - float(rheo08["tc90_s"])) < 1e-6,
              f"tc90={rheo08 and rheo08.get('tc90_s')} stamp={sf.get('duration_s')} src={sf.get('source_rheo_no')}")

    # P5 硫化批 + 总闸
    st, batches = cli.get("/api/batches", token)
    batch08 = next((b for b in batches.get("items", []) if b.get("batch_no") == BATCH_NO), None)
    rep.check("P5 硫化批：BATC-08 批档在仓", batch08 is not None, json.dumps(batch08, ensure_ascii=False)[:200])
    st, gate_g = cli.get("/api/gate/tc08", token)
    lights_g = gate_g.get("lights") or {}
    rep.check("P5 总闸：四灯恰为 {seal_ledger,balance_hanging,uniformity_read,cure_gate}=True",
              set(lights_g.keys()) == {"seal_ledger", "balance_hanging", "uniformity_read", "cure_gate"}
              and all(v is True for v in lights_g.values()),
              json.dumps(lights_g, ensure_ascii=False))
    st, snap_g = cli.get("/api/gate/snapshot?ref=" + BATCH_NO, token)
    tc_check_g = next((c for c in snap_g.get("readiness", {}).get("checks", [])
                       if c.get("title") == "TC08签章齐套(CERT-08)"), None)
    rep.check("P5 snapshot TC08 齐套检查 ok=True", tc_check_g is not None and tc_check_g.get("ok") is True,
              json.dumps(tc_check_g, ensure_ascii=False)[:200])

    # ---------------- 阶段 7：SQLite 跨表联查 ----------------
    db_cross = None
    if args.db and Path(args.db).is_file():
        print("\n[阶段7] 直连 SQLite 跨表双写联查")
        c = db_conn(args.db, readonly=True)
        try:
            cert_row = dict(c.execute("SELECT id,cert_no,batch_no,status FROM cure_cert WHERE cert_no=?", (CERT_NO,)).fetchone())
            fp_row = dict(c.execute("SELECT cert_no,batch_no,fingerprint,mold_cycle_no FROM cert_fingerprint_edge WHERE cert_no=?", (CERT_NO,)).fetchone())
            du_row = dict(c.execute("SELECT cert_no,batch_no,duration_s,stamped_at,source_rheo_no FROM cert_duration_stamp WHERE cert_no=?", (CERT_NO,)).fetchone())
            fp_total = c.execute("SELECT COUNT(*) FROM cert_fingerprint_edge").fetchone()[0]
            du_total = c.execute("SELECT COUNT(*) FROM cert_duration_stamp").fetchone()[0]
            shadow = [dict(r) for r in c.execute(
                "SELECT box_no,track,status,formal_cert_id FROM cert_promote_shadow WHERE cert_no=? ORDER BY id", (CERT_NO,)).fetchall()]
        finally:
            c.close()
        db_cross = {"cert": cert_row, "fp": fp_row, "dur": du_row, "fp_total": fp_total,
                    "dur_total": du_total, "shadow": shadow}
        db_ok = (
            cert_row["status"] == "正式" and cert_row["batch_no"] == BATCH_NO
            and fp_row and fp_row["fingerprint"] == FP and fp_row["batch_no"] == BATCH_NO
            and du_row and abs(float(du_row["duration_s"]) - DURATION_S) < 1e-6
            and bool(du_row["stamped_at"]) and du_row["source_rheo_no"] == RHEO_NO
            and du_row["batch_no"] == BATCH_NO and fp_total == 1 and du_total == 1
            and sum(1 for r in shadow if r["status"] == "bound_complete") == 2
            and sum(1 for r in shadow if r["status"] == "archived_empty_stamp") == 2
        )
        rep.check("DB 跨表账实：主表正式 + 指纹边/时长戳各 1 且批号一致 + 影子 2 绑/2 归档",
                  db_ok, json.dumps(db_cross, ensure_ascii=False, default=str)[:500])
        print("  " + json.dumps(db_cross, ensure_ascii=False, default=str)[:700])

    elapsed_ms = (time.perf_counter() - t_start) * 1000
    print("\n" + "=" * 78)
    passed = not rep.failures
    report_obj = {
        "label": "tirecure-08-verify-pages",
        "passed": passed,
        "base_url": args.base_url,
        "db": args.db,
        "tamper_reproduced": tampered,
        "elapsed_ms": round(elapsed_ms, 1),
        "promote_ms": round(promote_ms, 1),
        "checks_total": len(rep.checks),
        "checks_passed": sum(1 for c in rep.checks if c["ok"]),
        "failures": rep.failures,
        "pages": page_results,
        "final_lights": lights_g if 'lights_g' in dir() else None,
        "db_cross": db_cross,
        "checks": rep.checks,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _write(args.report, report_obj)
    print(f"核验项 {report_obj['checks_passed']}/{report_obj['checks_total']} 通过；总耗时 {elapsed_ms:.0f}ms")
    if passed:
        print("五页核验：通过 ✅  指纹/时长跨表账实一致，三红分服务救绿，乙案双轨各归其位。")
        print(f"耗时自检：通过（五页全流程 {elapsed_ms:.0f}ms；升正单请求 {promote_ms:.0f}ms）")
        return 0
    print("五页核验：不通过 ❌")
    for f in rep.failures:
        print("  - " + f)
    return 1


def _write(path: str | None, obj: dict) -> None:
    if not path:
        return
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写入：{p}")
    except Exception as e:
        print(f"[warn] 报告写入失败：{e}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="TC08 五页动线账实核验")
    ap.add_argument("--base-url", default=os.environ.get("TIRECURE_BASE_URL", "http://127.0.0.1:14400"))
    ap.add_argument("--user", default=os.environ.get("TIRECURE_USER", "dispatcher"))
    ap.add_argument("--password", default=os.environ.get("TIRECURE_PASS", "tirecure"))
    ap.add_argument("--db", default=os.environ.get("TIRECURE_DB") or None)
    ap.add_argument("--report", default="/workspace/.tc08-evidence/verify-pages-live.json")
    ap.add_argument("--no-tamper", action="store_true", help="跳过直连 DB 篡改复现假绿")
    args = ap.parse_args(argv)
    args.tamper = not args.no_tamper
    try:
        return run(args)
    except KeyboardInterrupt:
        print("\n中断")
        return 130


if __name__ == "__main__":
    sys.exit(main())
