/* 轮胎硫化台 · 出厂硫化签（TC08 升正门闩主页） */
(function () {
  const api = "/api/certs";
  const title = "出厂硫化签";
  const CERT_NO = "CERT-08";
  const BATCH_NO = "BATC-08";
  let cid = null;

  function out(msg, isErr) {
    const el = document.getElementById("tc08-action-out");
    if (!el) return;
    el.textContent = (isErr ? "【拒绝/错误】 " : "【操作结果】 ") + msg;
    el.classList.toggle("err-text", !!isErr);
  }

  function renderCertTable(rows) {
    const el = document.getElementById("data-table");
    if (!rows || !rows.length) { el.innerHTML = '<p class="muted">暂无数据</p>'; return; }
    const cols = ["id", "cert_no", "batch_no", "status", "seal_lit", "complete", "fingerprint", "duration_s", "missing_reasons", "note"];
    el.innerHTML = "<table><thead><tr>" + cols.map((k) => `<th>${TC.esc(k)}</th>`).join("") + "</tr></thead><tbody>" +
      rows.map((r) => "<tr>" + [
        r.id, r.cert_no, r.batch_no,
        `<span class="chip ${r.status === "正式" || r.status === "已签发" ? "warn" : "ok"}">${TC.esc(r.status)}</span>`,
        r.seal_lit ? '<span class="chip ok">徽亮</span>' : '<span class="chip warn">徽暗</span>',
        r.complete ? '<span class="chip ok">齐套</span>' : '<span class="chip warn">边空/缺戳</span>',
        TC.esc(r.fingerprint || ""),
        r.duration_s != null ? TC.esc(r.duration_s) : "",
        TC.esc((r.missing_reasons || []).join("；")),
        TC.esc(r.note || ""),
      ].map((v) => `<td>${v}</td>`).join("") + "</tr>").join("") + "</tbody></table>";
  }

  function renderBadge(detail, gate) {
    const seal = detail.seal || {};
    const lights = (gate && gate.lights) || {};
    const pills = [
      ["seal_ledger", "签章册徽"],
      ["balance_hanging", "动平衡挂签灯"],
      ["uniformity_read", "均匀席读签"],
      ["cure_gate", "硫化总闸"],
    ].map(([k, label]) => {
      const on = !!lights[k];
      return `<span class="light-pill ${on ? "on" : "off"}"><span class="lamp-dot"></span>${label}：${on ? "绿" : "红/灭"}</span>`;
    }).join("");
    document.getElementById("tc08-badge-row").innerHTML =
      TC.sealBadgeHTML(seal) + pills;
  }

  function renderWatch(detail, rec, gate) {
    const w = (gate && gate.watch_four) || {};
    const seal = detail.seal || {};
    const items = [
      {
        ok: rec.balanced,
        t: "① 正式签条数不涨",
        d: `齐套徽亮正式集合 <b>${rec.seal_lit_total}</b> 条；正式档主表 ${rec.formal_total} 条；拒绝即事务回滚，条数不涨。`,
      },
      {
        ok: seal.seal_lit || (detail.missing_reasons || []).length > 0,
        t: "② 缺戳原因钉在签详情",
        d: seal.seal_lit
          ? "戳边齐套，无缺因：指纹=" + TC.esc(seal.fingerprint) + "，时长=" + TC.esc(seal.duration_s) + "s"
          : TC.esc((detail.missing_reasons || []).join("；") || "无"),
      },
      {
        ok: seal.seal_lit,
        t: "③ 草稿未抬 / 齐套后抬正",
        d: `主表当前状态=<b>${TC.esc(detail.item.status)}</b>；` +
          (w.cert08_still_draft ? "仍为草稿（被拒时保持草稿）" : (w.cert08_promoted_complete ? "已同事务抬为正式且齐套" : "状态被改但未齐套，徽不亮")),
      },
      {
        ok: true,
        t: "④ 同批两侧抢升至多一路",
        d: TC.esc(w.race_guard || "BEGIN IMMEDIATE + 条件更新 + UNIQUE(cert_no)，败方 409"),
      },
    ];
    document.getElementById("tc08-watch").innerHTML = items.map((i) =>
      `<div class="watch-item ${i.ok ? "ok" : "bad"}"><span class="w-mark">${i.ok ? "✓" : "✕"}</span><div><b>${i.t}</b><br/><span class="muted">${i.d}</span></div></div>`
    ).join("");
  }

  function renderDetail(detail) {
    const seal = detail.seal || {};
    const kv = [
      ["cert_no", detail.item.cert_no],
      ["batch_no", detail.item.batch_no],
      ["主表 status", detail.item.status],
      ["formal（正式档）", String(seal.formal)],
      ["complete（戳边齐套）", String(seal.complete)],
      ["seal_lit（签章徽）", String(seal.seal_lit)],
      ["模次指纹", seal.fingerprint || "（空）"],
      ["硫化时长 duration_s", seal.duration_s != null ? seal.duration_s : "（空）"],
      ["时长戳 stamped_at", seal.stamped_at || "（空）"],
      ["模次号 / 模批", (seal.mold_cycle_no || "—") + " / " + (seal.mold_lot || "—")],
      ["硫变仪来源", seal.source_rheo_no || "（空）"],
    ];
    document.getElementById("tc08-detail").innerHTML =
      `<dl class="tc08-kv">${kv.map(([k, v]) => `<dt>${TC.esc(k)}</dt><dd>${TC.esc(v)}</dd>`).join("")}</dl>` +
      "<div><b>缺戳原因（稳定码钉死）：</b>" + TC.reasonListHTML(detail.missing_reasons) + "</div>" +
      `<p class="muted" style="font-size:12px">读模型：${TC.esc(detail.read_model)}</p>`;
  }

  function renderReconcile(rec) {
    const sh = rec.shadow || {};
    const chips = [
      ["主表签数", rec.main_total],
      ["正式档", rec.formal_total],
      ["徽亮", rec.seal_lit_total],
      ["指纹边", rec.fp_edge_total],
      ["时长戳", rec.dur_stamp_total],
      ["影子匣", sh.box_total],
      ["影子轨", sh.track_total],
    ].map(([k, v]) => `<span class="chip ${rec.balanced ? "ok" : "warn"}">${k}=${v}</span>`).join(" ");
    document.getElementById("tc08-reconcile").innerHTML =
      `<div style="margin-bottom:8px">${chips}</div>` +
      `<ul class="reason-list">${(rec.lines || []).map((l) => `<li class="${l.includes("不平") || l.includes("不符") ? "bad-text" : ""}">${TC.esc(l)}</li>`).join("")}</ul>` +
      (rec.mismatches && rec.mismatches.length
        ? `<div class="chip warn">账实不符 ${rec.mismatches.length} 条</div>`
        : '<div class="chip ok">跨表账实平衡</div>');
  }

  function renderShadow(data) {
    const summary = data.summary || {};
    const rows = data.boxes || [];
    const byBox = new Map();
    for (const r of rows) {
      if (!byBox.has(r.box_no)) byBox.set(r.box_no, { box_no: r.box_no, cert_no: r.cert_no, tracks: {} });
      const b = byBox.get(r.box_no);
      b.tracks[r.track] = r.status;
    }
    const chips = [
      ["匣数", summary.box_total ?? 0],
      ["轨道总数", summary.track_total ?? 0],
      ["open_ready", summary.open_track_total ?? 0],
      ["bound_complete", summary.bound_track_total ?? 0],
      ["archived_empty_stamp", summary.archived_track_total ?? 0],
    ].map(([k, v]) => `<span class="chip warn">${k}=${v}</span>`).join(" ");
    const table = byBox.size ? `<table><thead><tr><th>box_no</th><th>cert</th><th>bypass_voucher</th><th>shadow_ledger</th></tr></thead><tbody>` +
      [...byBox.values()].map((b) => "<tr>" +
        `<td class="mono">${TC.esc(b.box_no)}</td>` +
        `<td>${TC.esc(b.cert_no)}</td>` +
        `<td>${TC.esc(b.tracks.bypass_voucher || "—")}</td>` +
        `<td>${TC.esc(b.tracks.shadow_ledger || "—")}</td></tr>`).join("") + "</tbody></table>"
      : '<p class="muted">尚无影子匣（可点上方乙案按钮沉意图）。</p>';
    document.getElementById("tc08-shadow").innerHTML = `<div style="margin-bottom:8px">${chips}</div>` + table;
  }

  async function loadTc08() {
    const list = await TC.get(api);
    const cert = (list.items || []).find((x) => x.cert_no === CERT_NO);
    if (!cert) throw new Error("签发列表中找不到 " + CERT_NO);
    cid = cert.id;
    renderCertTable(list.items || []);
    const [detail, rec, shadow, gate] = await Promise.all([
      TC.get(`${api}/${cid}/detail`),
      TC.get(`${api}/tc08/reconcile`),
      TC.get(`${api}/tc08/shadow`),
      TC.get("/api/gate/tc08"),
    ]);
    renderBadge(detail, gate);
    renderWatch(detail, rec, gate);
    renderDetail(detail);
    renderReconcile(rec);
    renderShadow(shadow);
  }

  async function refreshGeneric() {
    const rows = await TC.get(api);
    if (!cid) renderCertTable(rows.items || []);
    const sum = await TC.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  function stampBody(form) {
    const fd = new FormData(form);
    const body = {};
    fd.forEach((v, k) => { body[k] = v; });
    body.duration_s = Number(body.duration_s);
    return body;
  }

  function bindTc08() {
    document.getElementById("tc08-btn-refresh").onclick = () => {
      loadTc08().then(() => refreshGeneric()).then(() => TC.renderChainHint()).catch((e) => TC.flash(e, true));
    };
    document.getElementById("tc08-promote-form").onsubmit = async (e) => {
      e.preventDefault();
      if (!cid) { TC.flash("CERT-08 id 未解析", true); return; }
      try {
        const body = stampBody(e.target);
        const data = await TC.post(`${api}/${cid}/promote`, body);
        out(`升正式成功：${data.item.cert_no} status=${data.item.status} seal_lit=${data.seal.seal_lit} fp=${data.seal.fingerprint} duration=${data.seal.duration_s}s`);
        TC.flash("CERT-08 已同事务升正式，签章徽亮", false);
        await loadTc08(); await refreshGeneric(); TC.renderChainHint();
      } catch (ex) {
        out(`升签被门闩拒绝（HTTP ${ex.status || "?"}）：${ex.message}`, true);
        TC.flash(ex, true);
      }
    };
    document.getElementById("tc08-btn-missing").onclick = async () => {
      if (!cid) return;
      try {
        const data = await TC.post(`${api}/${cid}/promote`, { duration_s: 186.5 });
        out("意外成功：" + JSON.stringify(data));
      } catch (ex) {
        out(`缺指纹试探如预期被拒（HTTP ${ex.status}）：${ex.message}；主表应仍草稿、边表零行。`, true);
        await loadTc08();
      }
    };
    document.getElementById("tc08-btn-shadow-empty").onclick = async () => {
      try {
        const data = await TC.post(`${api}/tc08/shadow-intent`, {
          cert_no: CERT_NO,
          reason: "页面演练：核验台扫到草稿缺戳签，升签意图沉旁路",
          payload: { fingerprint: "", duration_s: null },
        });
        out(`乙案空戳匣已双写两轨并只读归档：box=${data.box.box_no} status=${data.box.status} tracks=${JSON.stringify(data.box.tracks)}`);
        await loadTc08();
      } catch (ex) { out("影子匣写入失败：" + ex.message, true); TC.flash(ex, true); }
    };
    document.getElementById("tc08-btn-shadow-ok").onclick = async () => {
      try {
        const body = stampBody(document.getElementById("tc08-promote-form"));
        const data = await TC.post(`${api}/tc08/shadow-intent`, {
          cert_no: CERT_NO,
          reason: "页面演练：戳边齐套的升签意图先沉影子匣",
          payload: body,
        });
        out(`乙案齐套意图已双写两轨（open_ready，正式台账不动）：box=${data.box.box_no} tracks=${JSON.stringify(data.box.tracks)}`);
        await loadTc08();
      } catch (ex) { out("影子匣写入失败：" + ex.message, true); TC.flash(ex, true); }
    };
    document.getElementById("tc08-btn-reset").onclick = async () => {
      try {
        const data = await TC.post("/api/tc08/reset", {});
        out("夹具已复位：" + JSON.stringify(data.reset));
        await loadTc08(); await refreshGeneric(); TC.renderChainHint();
      } catch (ex) { TC.flash(ex, true); }
    };
  }

  function bind() {
    TC.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refreshGeneric().then(loadTc08).catch((e) => TC.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await TC.post(api, body);
        TC.flash(title + "已写入", false);
        e.target.reset();
        await refreshGeneric();
      } catch (ex) { TC.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const outData = await TC.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(outData, null, 2);
        TC.renderReadiness(document.getElementById("readiness-box"), outData.readiness);
      } catch (ex) { TC.flash(ex, true); }
    };
    bindTc08();
  }

  function start() {
    bind();
    setTimeout(async () => {
      try { await TC.boot(title); await refreshGeneric(); await loadTc08(); }
      catch (e) { TC.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
