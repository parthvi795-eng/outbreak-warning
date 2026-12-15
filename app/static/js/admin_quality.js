(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const LABEL = { low: "OK", med: "Review", high: "Problem" };
  let token = "", data = null, dis = "all", issuesOnly = false;

  async function api(path) {
    const res = await fetch("/api/admin" + path, { headers: { "X-Admin-Token": token } });
    const body = await res.json().catch(() => ({ error: "Server error " + res.status + ". Check the Flask terminal." }));
    return { res, data: body };
  }

  async function checkEnabled() {
    const { data: d } = await api("/enabled");
    if (!d.enabled) {
      $("gateSub").textContent = "disabled";
      $("gateErr").textContent = "Set ADMIN_SECRET_TOKEN (16+ characters) in .env and restart the server.";
      $("unlockBtn").disabled = true; $("tok").disabled = true;
    }
  }

  async function unlock(ev) {
    ev.preventDefault();
    $("gateErr").textContent = "";
    token = $("tok").value;
    if (!token) { $("gateErr").textContent = "Enter the token."; return; }
    const { res, data: d } = await api("/quality");
    if (!res.ok) { token = ""; $("gateErr").textContent = d.error || "Could not verify."; return; }
    $("tok").value = "";
    $("gate").hidden = true; $("qApp").hidden = false;
    $("lockBtn").style.display = ""; $("reloadBtn").style.display = "";
    data = d; render();
  }

  function lock(msg) {
    token = ""; data = null;
    $("qApp").hidden = true; $("gate").hidden = false;
    $("lockBtn").style.display = "none"; $("reloadBtn").style.display = "none";
    $("gateErr").textContent = msg || "";
  }

  async function reload() {
    $("reloadBtn").disabled = true;
    const { res, data: d } = await api("/quality");
    $("reloadBtn").disabled = false;
    if (res.status === 401 || res.status === 429) { lock(d.error); return; }
    if (!res.ok) { $("chkSub").textContent = d.error || "Could not run the audit."; return; }
    data = d; render();
  }

  const tag = (s) => `<span class="tag ${s}">${LABEL[s]}</span>`;
  const bar = (p, e) => {
    const pct = e ? Math.min(100, (p / e) * 100) : 0;
    return `<div class="cov"><i style="width:${pct.toFixed(1)}%"></i></div><span class="mono cov-n">${p}/${e}</span>`;
  };
  const range = (a, b) => (a ? `${esc(a)} to ${esc(b)}` : "none");

  function render() {
    const s = data.summary;
    const pc = (x) => (x == null ? "-" : x.toFixed(1) + "%");
    const stat = (v, l, cls) => `<div class="stat"><div class="stat-v ${cls || ""}">${v}</div><div class="stat-l">${l}</div></div>`;
    $("qStats").innerHTML =
      stat(pc(s.case_complete), "Case weeks present", s.case_complete === 100 ? "good" : "lvl-med") +
      stat(pc(s.weather_complete), "Weather weeks present", s.weather_complete === 100 ? "good" : "lvl-med") +
      stat(s.spikes, "Unusual spikes", s.spikes ? "lvl-med" : "good") +
      stat(s.stale, "Series behind the latest week", s.stale ? "lvl-med" : "good") +
      stat(s.unmatched.toLocaleString(), "Case rows without weather", s.unmatched ? "lvl-high" : "good");

    const bad = data.checks.filter((c) => c.status === "high").length;
    const warn = data.checks.filter((c) => c.status === "med").length;
    $("chkSub").textContent = `${data.checks.length - bad - warn} ok, ${warn} to review, ${bad} problem${bad === 1 ? "" : "s"}`;
    $("checks").innerHTML = data.checks.map((c) =>
      `<div class="qc"><i class="dot ${c.status}"></i><div><b>${esc(c.name)}</b><span>${esc(c.detail)}</span></div>${tag(c.status)}</div>`).join("");

    $("sources").innerHTML = data.sources.length
      ? data.sources.map((x) => `<span class="chip ${x.source === "SYNTHETIC" ? "" : "empty"}">${esc(x.source)} · ${x.rows.toLocaleString()}</span>`).join("")
      : `<span class="chip">No case rows</span>`;
    const rep = data.cleaning;
    $("repSub").textContent = rep ? "saved " + new Date(rep.modified * 1000).toLocaleString() : "not found";
    $("repText").textContent = rep ? rep.text : "data/processed/cleaning_report.txt was not found. Run pipeline/03_clean.py to create it.";

    renderCases();
    $("spikeSub").textContent = data.spike_total > data.spikes.length
      ? `Top ${data.spikes.length} of ${data.spike_total}` : `${data.spike_total} found`;
    $("spikeBody").innerHTML = data.spikes.length ? data.spikes.map((x) =>
      `<tr><td>${esc(x.district)}</td><td>${esc(x.disease)}</td><td class="mono">${esc(x.week)}</td>` +
      `<td class="num">${x.cases}</td><td class="num">${x.typical}</td></tr>`).join("")
      : `<tr><td colspan="5" class="muted">No unusual spikes.</td></tr>`;
    renderWeather();
  }

  function renderCases() {
    let rows = data.cases.filter((c) => dis === "all" || c.disease === dis);
    if (issuesOnly) rows = rows.filter((c) => c.status !== "low");
    $("covSub").textContent = `${rows.length} of ${data.cases.length} series`;
    $("covBody").innerHTML = rows.length ? rows.map((c) => {
      const det = c.note ? c.note : [c.gaps.length ? "Gaps: " + c.gaps.join("; ") : "",
        c.spike_items.length ? "Spikes: " + c.spike_items.join("; ") : ""].filter(Boolean).join(" · ");
      return `<tr><td>${esc(c.district)}</td><td>${esc(c.disease)}</td><td class="mono">${range(c.first, c.last)}</td>` +
        `<td>${bar(c.present, c.expected)}</td><td class="num">${c.missing}</td>` +
        `<td class="num">${c.stale == null ? "-" : c.stale + " wk"}</td><td class="num">${c.spikes}</td>` +
        `<td>${tag(c.status)}</td><td class="muted">${esc(det) || "-"}</td></tr>`;
    }).join("") : `<tr><td colspan="9" class="muted">Nothing to show with these filters.</td></tr>`;
  }

  function renderWeather() {
    let rows = data.weather;
    if (issuesOnly) rows = rows.filter((w) => w.status !== "low");
    $("wxSub").textContent = `${rows.length} of ${data.weather.length} districts`;
    $("wxBody").innerHTML = rows.length ? rows.map((w) =>
      `<tr><td>${esc(w.district)}</td><td class="mono">${range(w.first, w.last)}</td><td>${bar(w.present, w.expected)}</td>` +
      `<td class="num">${w.missing}</td><td class="num">${w.null_rain + w.null_temp + w.null_rh}</td>` +
      `<td class="num">${w.bad}</td><td>${tag(w.status)}</td></tr>`).join("")
      : `<tr><td colspan="7" class="muted">Nothing to show with these filters.</td></tr>`;
  }

  $("gateForm").addEventListener("submit", unlock);
  $("lockBtn").addEventListener("click", () => lock("Locked."));
  $("reloadBtn").addEventListener("click", reload);
  $("issuesOnly").addEventListener("change", (e) => { issuesOnly = e.target.checked; if (data) { renderCases(); renderWeather(); } });
  document.querySelectorAll("#disSwitch button").forEach((b) => b.addEventListener("click", () => {
    dis = b.dataset.d;
    document.querySelectorAll("#disSwitch button").forEach((x) => x.classList.toggle("on", x === b));
    if (data) renderCases();
  }));
  checkEnabled();
})();