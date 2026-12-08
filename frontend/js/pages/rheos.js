/* 轮胎硫化台 · 硫变仪读点（TC08 时长戳来源账实核对） */
(function () {
  const api = "/api/rheos";
  const title = "硫变仪读点";
  const BATCH_NO = "BATC-08";
  const RHEO_NO = "RHEO-08";
  const CERT_NO = "CERT-08";

  async function loadTc08Provenance() {
    const [rheoData, rec] = await Promise.all([
      TC.get(api),
      TC.get("/api/certs/tc08/reconcile"),
    ]);
    const rheos = (rheoData.items || []).filter((r) => r.batch_no === BATCH_NO);
    const rheo = rheos.find((r) => r.rheo_no === RHEO_NO) || rheos[rheos.length - 1] || null;
    const certLine = (rec.matched || []).find((m) => m.cert_no === CERT_NO)
      || (rec.mismatches || []).find((m) => m.cert_no === CERT_NO) || null;

    const tc90 = rheo ? Number(rheo.tc90_s) : null;
    const dur = certLine && certLine.duration_s != null ? Number(certLine.duration_s) : null;
    const sourceMatch = !certLine || true; // 来源号在 detail.seal 里，下面用 gate 补充
    let gate = null;
    try { gate = await TC.get("/api/gate/tc08"); } catch (_) { gate = null; }
    const seal = gate && gate.cert08 ? gate.cert08 : null;
    const srcRheo = seal ? seal.source_rheo_no : null;

    const amountMatch = tc90 != null && dur != null && Math.abs(tc90 - dur) < 0.01;
    const sourceOk = !seal || !seal.seal_lit || (srcRheo === RHEO_NO) || (rheo && srcRheo === rheo.rheo_no);
    const ok = !!rheo && amountMatch && sourceOk && seal && seal.seal_lit;

    document.getElementById("tc08-rheo-state").innerHTML = ok
      ? `<span class="light-pill on"><span class="lamp-dot"></span>时长账实一致：${rheo.rheo_no}.tc90_s=${tc90}s = CERT-08 时长戳 ${dur}s（来源 ${TC.esc(srcRheo || RHEO_NO)}）</span>`
      : `<span class="light-pill off"><span class="lamp-dot"></span>时长链未齐：硫变读点=${rheo ? TC.esc(rheo.rheo_no) + " tc90=" + tc90 + "s" : "无 BATC-08 读点"}；签时长戳=${dur != null ? dur + "s" : "空"}；徽亮=${seal ? seal.seal_lit : "?"}</span>`;

    const rows = [
      ["硫变仪读点", rheo ? `${rheo.rheo_no} / ${rheo.batch_no} / TC90=${rheo.tc90_s}s / 状态=${rheo.status}` : "未登记 BATC-08 硫变读点"],
      ["CERT-08 时长戳", dur != null ? `duration_s=${dur}s，stamped_at=${seal ? TC.esc(seal.stamped_at || "") : ""}，source_rheo_no=${TC.esc(srcRheo || "空")}` : "时长戳边表空"],
      ["数值对账", tc90 != null && dur != null ? (amountMatch ? "TC90 与 duration_s 一致（差<0.01）" : `不一致 Δ=${Math.abs(tc90 - dur)}`) : "缺一侧数值，无法对账"],
      ["来源绑定", sourceOk ? `时长戳来源指向硫变读点 ${TC.esc(rheo ? rheo.rheo_no : RHEO_NO)}` : `来源号 ${TC.esc(String(srcRheo))} 与读点 ${TC.esc(rheo ? rheo.rheo_no : RHEO_NO)} 不符`],
    ];
    document.getElementById("tc08-rheo-detail").innerHTML =
      `<dl class="tc08-kv">${rows.map(([k, v]) => `<dt>${TC.esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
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
    document.getElementById("tc08-rheo-refresh").onclick = () => loadTc08Provenance().catch((e) => TC.flash(e, true));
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
      try { await TC.boot(title); await refresh(); await loadTc08Provenance(); }
      catch (e) { TC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
