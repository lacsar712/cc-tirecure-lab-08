/* 轮胎硫化台 · 动平衡复检（TC08 挂签对账灯） */
(function () {
  const api = "/api/balances";
  const title = "动平衡复检";
  const BATCH_NO = "BATC-08";

  function renderLamp08(lamp) {
    const seal = lamp.seal || {};
    const reasons = (lamp.reasons || []).length
      ? TC.reasonListHTML(lamp.reasons)
      : '<span class="chip ok">指纹+时长戳+齐套边齐全，外发可过</span>';
    document.getElementById("tc08-lamp-08").innerHTML =
      TC.lampHTML(lamp.lamp, lamp.label) +
      `<span class="muted">签号：${TC.esc(lamp.cert_no || "无")} · 外发可过：${lamp.outbound_pass ? "是" : "否"}` +
      (seal.fingerprint ? ` · 指纹：${TC.esc(seal.fingerprint)}` : "") +
      (seal.duration_s != null ? ` · 时长：${TC.esc(seal.duration_s)}s` : "") + "</span>" +
      `<div style="flex-basis:100%">${reasons}</div>`;
  }

  function renderBoard(board) {
    const s = board.summary || {};
    document.getElementById("tc08-lamp-summary").innerHTML =
      `<span class="chip ok">绿灯 ${s.green || 0}</span>` +
      `<span class="chip warn" style="border-color:#c2543f;color:#f0a494">红灯 ${s.red || 0}</span>` +
      `<span class="chip">无挂签/草稿 ${s.none || 0}</span>` +
      `<span class="muted">共 ${s.total || 0} 批 · 读模型：${TC.esc(board.read_model || "")}</span>`;
    const items = board.items || [];
    document.getElementById("tc08-lamp-board").innerHTML =
      "<table><thead><tr><th>批号</th><th>挂签对账灯</th><th>签号</th><th>外发</th><th>动平衡记录</th><th>原因</th></tr></thead><tbody>" +
      items.map((i) => {
        const bal = i.balance || {};
        return "<tr>" +
          `<td>${TC.esc(i.batch_no)}</td>` +
          `<td>${TC.lampHTML(i.lamp)}</td>` +
          `<td>${TC.esc(i.cert_no || "—")}</td>` +
          `<td>${i.outbound_pass ? '<span class="chip ok">可过</span>' : '<span class="chip warn">禁发</span>'}</td>` +
          `<td>${TC.esc(bal.bal_no || "无复检记录")}${bal.gram_mm != null ? " · " + TC.esc(bal.gram_mm) + "g·mm" : ""}${bal.status ? " · " + TC.esc(bal.status) : ""}</td>` +
          `<td>${TC.esc((i.reasons || []).join("；"))}</td>` +
          "</tr>";
      }).join("") + "</tbody></table>";
  }

  async function loadTc08Lamps() {
    const [lamp, board] = await Promise.all([
      TC.get(`${api}/hanging?batch_no=${encodeURIComponent(BATCH_NO)}`),
      TC.get(`${api}/hanging-board`),
    ]);
    renderLamp08(lamp);
    renderBoard(board);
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
    document.getElementById("tc08-lamp-refresh").onclick = () => loadTc08Lamps().then(() => TC.renderChainHint()).catch((e) => TC.flash(e, true));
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
      try { await TC.boot(title); await refresh(); await loadTc08Lamps(); }
      catch (e) { TC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
