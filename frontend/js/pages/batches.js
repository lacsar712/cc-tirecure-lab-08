/* 轮胎硫化台 · 硫化批（TC08 五页逐页核账总清单） */
(function () {
  const api = "/api/batches";
  const title = "硫化批";
  const BATCH_NO = "BATC-08";
  const CERT_NO = "CERT-08";
  const RHEO_NO = "RHEO-08";

  async function loadWalk() {
    const [certList, lamp, read, rheoList, batchList, gate, rec] = await Promise.all([
      TC.get("/api/certs"),
      TC.get(`/api/balances/hanging?batch_no=${encodeURIComponent(BATCH_NO)}`),
      TC.get(`/api/unifys/read-cert?batch_no=${encodeURIComponent(BATCH_NO)}`),
      TC.get("/api/rheos"),
      TC.get(api),
      TC.get("/api/gate/tc08"),
      TC.get("/api/certs/tc08/reconcile"),
    ]);
    const cert = (certList.items || []).find((c) => c.cert_no === CERT_NO);
    const detail = cert ? await TC.get(`/api/certs/${cert.id}/detail`) : null;
    const seal = detail ? detail.seal : (gate.cert08 || {});
    const rheo = (rheoList.items || []).find((r) => r.batch_no === BATCH_NO && r.rheo_no === RHEO_NO)
      || (rheoList.items || []).find((r) => r.batch_no === BATCH_NO) || null;
    const batch = (batchList.items || []).find((b) => b.batch_no === BATCH_NO) || null;
    const tc90 = rheo ? Number(rheo.tc90_s) : null;
    const dur = seal && seal.duration_s != null ? Number(seal.duration_s) : null;
    const amountMatch = tc90 != null && dur != null && Math.abs(tc90 - dur) < 0.01;

    const rows = [
      {
        page: "出厂硫化签", href: "/certs.html",
        ok: !!(seal && seal.seal_lit && rec.balanced),
        key: `status=${seal ? seal.status : "—"}；徽亮=${seal ? seal.seal_lit : false}；指纹=${seal ? (seal.fingerprint || "空") : "—"}；时长=${dur != null ? dur + "s" : "空"}；对账平衡=${rec.balanced}`,
      },
      {
        page: "动平衡复检", href: "/balances.html",
        ok: lamp.lamp === "green" && lamp.outbound_pass === true,
        key: `挂签灯=${lamp.lamp}（${lamp.label || ""}）；外发可过=${lamp.outbound_pass}；原因=${(lamp.reasons || []).join("；") || "无"}`,
      },
      {
        page: "均匀性测", href: "/unifys.html",
        ok: read.bound === true && read.read_empty === false,
        key: `读签 bound=${read.bound}；read_empty=${read.read_empty}；签号=${read.cert_no || "空"}；原因=${(read.reasons || []).join("；") || "无"}`,
      },
      {
        page: "硫变仪读点", href: "/rheos.html",
        ok: !!rheo && amountMatch && seal && seal.source_rheo_no === (rheo.rheo_no || RHEO_NO),
        key: `读点=${rheo ? rheo.rheo_no + " TC90=" + tc90 + "s" : "未登记"}；签时长戳=${dur != null ? dur + "s" : "空"}；数值一致=${amountMatch}；来源=${seal ? seal.source_rheo_no || "空" : "—"}`,
      },
      {
        page: "硫化批", href: "/batches.html",
        ok: !!batch,
        key: batch ? `批档 ${batch.batch_no} / 模批=${batch.mold_lot} / 装量=${batch.charge_pcs} / 状态=${batch.status}` : "无 BATC-08 硫化批主档（核验脚本应先铺底）",
      },
    ];
    const lights = gate.lights || {};
    const gateAllOn = ["seal_ledger", "balance_hanging", "uniformity_read", "cure_gate"].every((k) => lights[k] === true);
    const allOk = rows.every((r) => r.ok) && gateAllOn;

    document.getElementById("tc08-walk-summary").innerHTML =
      `<span class="light-pill ${allOk ? "on" : "off"}"><span class="lamp-dot"></span>五页账实${allOk ? "全部一致 · 核验通过" : "尚有红项 · 见下表"}</span>` +
      Object.entries(lights).map(([k, v]) =>
        `<span class="light-pill ${v ? "on" : "off"}"><span class="lamp-dot"></span>${TC.esc(k)}=${v ? "绿" : "红"}</span>`).join("");

    document.getElementById("tc08-walk-table").innerHTML =
      '<table class="walk-table"><thead><tr><th>动线页（按核验顺序）</th><th>账实核项</th><th>结论</th></tr></thead><tbody>' +
      rows.map((r, i) => "<tr>" +
        `<td><b>${i + 1}.</b> <a href="${r.href}">${TC.esc(r.page)}</a></td>` +
        `<td>${TC.esc(r.key)}</td>` +
        `<td class="${r.ok ? "ok-cell" : "bad-cell"}">${r.ok ? "✓ 账实相符" : "✕ 挂红"}</td>` +
        "</tr>").join("") +
      `<tr><td><b>总闸</b> 硫化总闸 /api/gate/tc08</td><td>${TC.esc(JSON.stringify(lights))}；reconcile.balanced=${rec.balanced}</td>` +
      `<td class="${gateAllOn && rec.balanced ? "ok-cell" : "bad-cell"}">${gateAllOn && rec.balanced ? "✓ 四灯全绿" : "✕ 总闸红"}</td></tr>` +
      "</tbody></table>";
    return allOk;
  }

  async function refresh() {
    const rows = await TC.get(api);
    TC.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "note"]);
    const sum = await TC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }
  function bind() {
    TC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => TC.flash(e, true));
    document.getElementById("tc08-walk-refresh").onclick = () => loadWalk().catch((e) => TC.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await TC.post(api, body);
        TC.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { TC.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await TC.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        TC.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { TC.flash(ex, true); }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try { await TC.boot(title); await refresh(); await loadWalk(); }
      catch (e) { TC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
