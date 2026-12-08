/* 轮胎硫化台 · 均匀性测（TC08 读签面板） */
(function () {
  const api = "/api/unifys";
  const title = "均匀性测";
  const BATCH_NO = "BATC-08";

  function renderRead(data) {
    const seal = data.seal || null;
    const uni = data.uniformity || null;
    const stateHTML = data.bound
      ? `<span class="light-pill on"><span class="lamp-dot"></span>读签成功：绑定齐套正式集合 ${TC.esc(data.cert_no)}</span>`
      : `<span class="light-pill off"><span class="lamp-dot"></span>读签空（bound=false）：${TC.esc(data.cert_no || "无签")}</span>`;
    document.getElementById("tc08-read-state").innerHTML = stateHTML;

    const kv = [
      ["批号", data.batch_no],
      ["读到签号", data.cert_no || "（空）"],
      ["bound", String(data.bound)],
      ["read_empty", String(data.read_empty)],
      ["签章状态", seal ? seal.status : "—"],
      ["seal_lit", seal ? String(seal.seal_lit) : "—"],
      ["模次指纹", seal ? (seal.fingerprint || "（空）") : "—"],
      ["硫化时长", seal && seal.duration_s != null ? seal.duration_s + "s" : "（空）"],
      ["本席均匀记录", uni ? `${uni.uni_no} · rfv=${uni.rfv} · ${uni.status}` : "（尚无 BATC-08 均匀记录）"],
      ["读模型", data.read_model || "services.cert_seal.seal_view"],
    ];
    document.getElementById("tc08-read-detail").innerHTML =
      `<dl class="tc08-kv">${kv.map(([k, v]) => `<dt>${TC.esc(k)}</dt><dd>${TC.esc(v)}</dd>`).join("")}</dl>` +
      "<div><b>读签口径原因：</b>" + TC.reasonListHTML(data.reasons || []) + "</div>";
  }

  async function loadTc08Read() {
    const data = await TC.get(`${api}/read-cert?batch_no=${encodeURIComponent(BATCH_NO)}`);
    renderRead(data);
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
    document.getElementById("tc08-read-refresh").onclick = () => loadTc08Read().then(() => TC.renderChainHint()).catch((e) => TC.flash(e, true));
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
      try { await TC.boot(title); await refresh(); await loadTc08Read(); }
      catch (e) { TC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
