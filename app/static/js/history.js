(function () {
  const LABEL = { low: "Low", med: "Medium", high: "High" };
  const FILTERS = ["district", "disease", "level", "from", "to"];
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const val = (x, unit) => (x === null || x === undefined || x === "" ? "-" : esc(x) + (unit || ""));
  let page = 1;
  let lastFocus = null;

  function qs(extra) {
    const p = new URLSearchParams();
    FILTERS.forEach((k) => { const v = $("h_" + k).value; if (v) p.set(k, v); });
    Object.entries(extra || {}).forEach(([k, v]) => p.set(k, v));
    return p.toString();
  }

  function renderFigures(c, total) {
    const figs = [
      [total, "Matching records", ""],
      [c.high, "High", "lvl-high"],
      [c.med, "Medium", "lvl-med"],
      [c.low, "Low", "lvl-low"],
    ];
    $("hFigures").innerHTML = figs.map((f) =>
      `<div class="stat"><div class="stat-v ${f[2]}">${f[0]}</div><div class="stat-l">${f[1]}</div></div>`).join("");
  }

  function renderTable(d) {
    const from = d.total ? (d.page - 1) * d.per_page + 1 : 0;
    const to = Math.min(d.page * d.per_page, d.total);
    $("rangeSub").textContent = d.total ? `Showing ${from} to ${to} of ${d.total}` : "";
    $("hTable").style.display = d.total ? "" : "none";
    const empty = $("hEmpty");
    if (!d.total) {
      empty.style.display = "";
      empty.innerHTML = FILTERS.some((k) => $("h_" + k).value)
        ? "No saved assessments match these filters."
        : 'Nothing saved yet. Run an assessment on the <a href="/check-risk">Checklist</a> page and it will appear here.';
    } else {
      empty.style.display = "none";
    }
    $("hBody").innerHTML = d.items.map((r) =>
      `<tr class="click" data-id="${r.id}">` +
      `<td><button class="idlink" data-id="${r.id}">#${r.id}</button></td>` +
      `<td>${esc(r.when)}</td><td>${esc(r.district)}</td><td>${esc(r.disease)}</td>` +
      `<td class="num">${val(r.last_week)}</td><td class="num">${r.cases}</td>` +
      `<td><span class="tag ${r.level}">${LABEL[r.level]}</span></td>` +
      `<td class="num">${Math.round(r.probs.high * 100)}%</td></tr>`).join("");

    $("pageInfo").textContent = `Page ${d.page} of ${d.pages}`;
    $("prevBtn").disabled = d.page <= 1;
    $("nextBtn").disabled = d.page >= d.pages;
  }

  async function load() {
    const res = await fetch("/api/history?" + qs({ page }));
    const d = await res.json();
    if (!res.ok) { $("rangeSub").textContent = d.error || "Could not load history."; return; }
    page = d.page;
    history.replaceState(null, "", "/history" + (qs(page > 1 ? { page } : {}) ? "?" + qs(page > 1 ? { page } : {}) : ""));
    $("exportBtn").href = "/api/history/export.csv" + (qs() ? "?" + qs() : "");
    renderFigures(d.counts, d.total);
    renderTable(d);
  }

  /* ---------- detail drawer ---------- */
  function kv(rows) {
    return `<dl class="kv">` + rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("") + `</dl>`;
  }

  function renderDetail(d) {
    const i = d.inputs || {};
    const c = i.cases || [];
    $("dTitle").textContent = `#${d.id} · ${d.district}`;

    const probs = ["low", "med", "high"].map((k) => {
      const p = d.probs[k] * 100;
      return `<div class="prob"><span class="pl">${LABEL[k]}</span>` +
        `<div class="pbar"><i class="${k}" style="width:${p.toFixed(1)}%"></i></div>` +
        `<span class="pv">${p.toFixed(0)}%</span></div>`;
    }).join("");

    const warns = (i.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("");
    const feats = Object.entries(i.features || {}).map(([k, v]) =>
      `<tr><td>${esc(k)}</td><td class="num">${Number(v).toFixed(3)}</td></tr>`).join("");

    $("dBody").innerHTML =
      `<div class="res-head"><div><div class="res-kicker">Risk level</div>` +
      `<span class="tag big ${d.level}">${LABEL[d.level]}</span></div>` +
      `<div class="res-fig"><div class="res-kicker">Forecast cases</div>` +
      `<div class="res-num">${d.cases}</div></div></div>` +
      `<h3 class="dh">Probability</h3>${probs}` +
      `<h3 class="dh">Result</h3>` +
      kv([["Saved", esc(d.when)], ["Disease", esc(d.disease)], ["Week forecast", val(i.week)],
          ["Model", val(d.model)],
          ["Thresholds", d.thresholds ? `Medium ${d.thresholds.medium_min}, High ${d.thresholds.high_min}` : "-"]]) +
      `<h3 class="dh">Inputs used</h3>` +
      kv([["Cases, last week", val(c[0])], ["Cases, 2 weeks ago", val(c[1])], ["Cases, 3 weeks ago", val(c[2])],
          ["Rainfall, last 3 weeks", val(i.rain_recent_mm, " mm/wk")],
          ["Rainfall, 4 to 8 weeks ago", val(i.rain_lag_mm, " mm/wk")],
          ["Temperature", val(i.temp, " °C")], ["Humidity", val(i.rh, " %")]]) +
      warns +
      (feats ? `<details class="feat"><summary>Model feature vector</summary>` +
        `<table class="ledger"><tbody>${feats}</tbody></table>` +
        `<p class="chart-note">Cases and rainfall are log(1 + x). The model standardises these before scoring.</p></details>` : "") +
      `<a class="btn ghost as-link" style="margin-top:18px" href="/forecast?district=${d.district_id}&disease=${d.disease}">Open district forecast</a>`;
  }

  async function openDetail(id) {
    lastFocus = document.activeElement;
    const res = await fetch("/api/history/" + id);
    const d = await res.json();
    if (!res.ok) { alert(d.error || "Could not load this record."); return; }
    renderDetail(d);
    $("drawer").classList.add("open");
    $("scrim").classList.add("open");
    $("drawer").setAttribute("aria-hidden", "false");
    $("dClose").focus();
  }

  function closeDetail() {
    $("drawer").classList.remove("open");
    $("scrim").classList.remove("open");
    $("drawer").setAttribute("aria-hidden", "true");
    if (lastFocus) lastFocus.focus();
  }

  /* ---------- init ---------- */
  async function init() {
    const list = await (await fetch("/api/districts")).json();
    $("h_district").insertAdjacentHTML("beforeend",
      list.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join(""));

    const p = new URLSearchParams(location.search);
    FILTERS.forEach((k) => { if (p.get(k)) $("h_" + k).value = p.get(k); });
    page = parseInt(p.get("page"), 10) || 1;

    $("filters").addEventListener("submit", (e) => { e.preventDefault(); page = 1; load(); });
    $("resetBtn").addEventListener("click", () => {
      FILTERS.forEach((k) => ($("h_" + k).value = ""));
      page = 1; load();
    });
    $("prevBtn").addEventListener("click", () => { page -= 1; load(); });
    $("nextBtn").addEventListener("click", () => { page += 1; load(); });
    $("hBody").addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-id]");
      if (tr) openDetail(tr.dataset.id);
    });
    $("dClose").addEventListener("click", closeDetail);
    $("scrim").addEventListener("click", closeDetail);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDetail(); });

    await load();
    if (p.get("open")) openDetail(p.get("open"));
  }

  init();
})();