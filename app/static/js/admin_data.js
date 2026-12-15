  /* ---------- weather refresh ---------- */
  function wxRender(d) {
    const card = (v, l, cls) => `<div class="stat"><div class="stat-v small ${cls || ""}">${esc(v)}</div><div class="stat-l">${esc(l)}</div></div>`;
    $("wxStats").innerHTML =
      card(d.to || "none", "Weather through (week start)") +
      card(d.cases_to || "none", "Cases through (week start)") +
      card(String(d.pending_weeks), "New weeks available", d.pending_weeks ? "lvl-med" : "good") +
      card(d.target_end, "Open-Meteo complete through");
    $("wxSub").textContent = d.rows.toLocaleString() + " weather rows";
    $("wxNote").textContent = d.to && d.cases_to && d.to > d.cases_to
      ? "Weather is ahead of cases. That is fine: forecasts only use weather up to the last case week, so upload newer cases to move them forward."
      : "Newer weather is only useful once newer case counts exist. The Open-Meteo archive trails real time by about 5 days.";
  }

  async function wxTick() {
    if (!token) return;
    const { res, data } = await api("/weather/status?since=" + wxSince);
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("wxErr").textContent = data.error || "Could not read the weather status."; return; }
    const j = data.job, running = j.status === "running";
    const key = JSON.stringify([data.to, data.cases_to, data.pending_weeks, data.rows]);
    if (key !== wxKey) { wxKey = key; wxRender(data); }

    $("wxFill").style.width = (j.status === "idle" ? 0 : j.pct) + "%";
    $("wxPct").textContent = j.status === "idle" ? "" : j.pct + "%";
    $("wxMsg").textContent = j.status === "idle" ? "" : j.msg;
    if (j.lines.length) {
      const pre = $("wxLog");
      pre.hidden = false;
      pre.textContent += j.lines.join("\n") + "\n";
      pre.scrollTop = pre.scrollHeight;
    }
    wxSince = j.next;

    const b = $("wxBtn");
    b.disabled = running || data.pending_weeks === 0;
    b.textContent = running ? "Refreshing..."
      : data.pending_weeks === 0 ? "Weather is up to date"
      : `Fetch ${data.pending_weeks} new week${data.pending_weeks > 1 ? "s" : ""}`;
    if (wxWasRunning && !running) { loadOverview(); wxKey = null; }
    wxWasRunning = running;
  }

  async function wxStart() {
    $("wxErr").textContent = "";
    const { res, data } = await api("/weather/refresh", { method: "POST" });
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("wxErr").textContent = data.error || "Could not start the refresh."; return; }
    wxSince = 0; wxWasRunning = true;
    $("wxLog").textContent = "";
    wxTick();
  }



(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const HINT = {
    replace: "Deletes all existing cases for the diseases in this file, then saves the file. Use this when loading real data over the synthetic data.",
    merge: "Keeps existing rows and only adds or overwrites the weeks in this file. Do not merge real data into synthetic data: the two would be mixed.",
  };
  let token = "", uploadId = null, mode = "replace", armed = false, armTimer = null, pv = null;
  let wxSince = 0, wxTimer = null, wxKey = null, wxWasRunning = false;

  async function api(path, o) {
    o = o || {};
    const headers = Object.assign({ "X-Admin-Token": token }, o.json ? { "Content-Type": "application/json" } : {});
    const res = await fetch("/api/admin" + path, { method: o.method || "GET", headers, body: o.body });
    const data = await res.json().catch(() => ({ error: "Server error " + res.status + ". Check the Flask terminal." }));
    return { res, data };
  }

  async function checkEnabled() {
    const { data } = await api("/enabled");
    if (!data.enabled) {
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
    const { res, data } = await api("/verify", { method: "POST" });
    if (!res.ok) { token = ""; $("gateErr").textContent = data.error || "Could not verify."; return; }
    $("tok").value = "";
    $("gate").hidden = true; $("dataApp").hidden = false; $("lockBtn").style.display = "";
    loadOverview();
    wxSince = 0; wxKey = null;
    wxTick();
    wxTimer = setInterval(wxTick, 2500);
  }

  function lock(msg) {
    token = ""; uploadId = null; clearInterval(wxTimer);
    $("dataApp").hidden = true; $("pv").hidden = true; $("gate").hidden = false;
    $("lockBtn").style.display = "none"; $("gateErr").textContent = msg || "";
  }

  function rangeText(d) { return d && d.rows ? `${d.from} to ${d.to}` : "no data"; }

  async function loadOverview() {
    const { res, data } = await api("/data/overview");
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("upMsg").textContent = data.error || "Could not load the overview."; return; }
    const card = (name, d) => `<div class="stat"><div class="stat-top"><span class="tag low">${name}</span>` +
      `<span class="delta flat">${d ? d.districts : 0} districts</span></div>` +
      `<div class="stat-v small">${d ? d.rows.toLocaleString() : 0} rows</div>` +
      `<div class="stat-l">${esc(rangeText(d))}</div></div>`;
    const real = data.rows - data.synthetic;
    $("curData").innerHTML = card("dengue", data.diseases.dengue) + card("malaria", data.diseases.malaria) +
      `<div class="stat"><div class="stat-top"><span class="tag ${data.synthetic ? "high" : "low"}">${data.synthetic ? "synthetic" : "real"}</span></div>` +
      `<div class="stat-v small">${real.toLocaleString()} real, ${data.synthetic.toLocaleString()} synthetic</div>` +
      `<div class="stat-l">Weather covers ${esc(data.weather.from || "-")} to ${esc(data.weather.to || "-")}</div></div>`;
  }

  /* ---------- upload + preview ---------- */
  async function send(file) {
    $("upMsg").textContent = ""; $("pv").hidden = true; uploadId = null;
    if (!file) return;
    $("dzTitle").textContent = "Checking " + file.name + "...";
    const fd = new FormData();
    fd.append("file", file);
    const { res, data } = await api("/data/preview", { method: "POST", body: fd });
    $("dzTitle").textContent = "Drop a CSV here or click to choose";
    $("file").value = "";
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("upMsg").textContent = data.error || "Upload failed."; return; }
    pv = data; uploadId = data.upload_id;
    renderPreview(data);
  }

  function renderPreview(p) {
    const dropped = Object.values(p.dropped).reduce((a, b) => a + b, 0);
    const dn = (d) => p.diseases[d].rows ? `${p.diseases[d].rows.toLocaleString()} rows, ${p.diseases[d].districts}/33 districts` : "none";
    $("pvStats").innerHTML =
      `<div class="stat"><div class="stat-v">${p.rows_read.toLocaleString()}</div><div class="stat-l">Rows read from ${esc(p.filename)}</div></div>` +
      `<div class="stat"><div class="stat-v good">${p.accepted.toLocaleString()}</div><div class="stat-l">Accepted</div></div>` +
      `<div class="stat"><div class="stat-v ${dropped ? "lvl-high" : "good"}">${dropped}</div><div class="stat-l">Not accepted</div></div>` +
      `<div class="stat"><div class="stat-v small">${esc(dn("dengue"))}</div><div class="stat-l">Dengue ${esc(rangeText(p.diseases.dengue))}</div></div>` +
      `<div class="stat"><div class="stat-v small">${esc(dn("malaria"))}</div><div class="stat-l">Malaria ${esc(rangeText(p.diseases.malaria))}</div></div>`;

    const w = [];
    if (!p.accepted) w.push("No usable rows, so there is nothing to save. Fix the file and upload again.");
    if (p.unknown.length) w.push("Unrecognised district names: " + p.unknown.slice(0, 8).join(", ") + ". Rename them to the official spelling.");
    if (p.duplicates) w.push(`${p.duplicates} duplicate district-week rows were found. The last one in the file was kept.`);
    if (p.outside_weather) w.push(`${p.outside_weather} rows fall outside the weather data (${p.weather.from} to ${p.weather.to}). They will be saved but the model cannot use them until weather is refreshed.`);
    if (p.gaps) w.push(`${p.gaps} weeks are missing inside the series. They are not filled in.`);
    if (p.spike_count) w.push(`${p.spike_count} unusually high weeks, for example ${p.spikes.slice(0, 3).map((s) => `${s.district} ${s.disease} ${s.week}: ${s.cases}`).join("; ")}. Check they are real.`);
    for (const d of ["dengue", "malaria"]) {
      const x = p.diseases[d];
      if (x.rows && x.districts < 33) w.push(`${d}: only ${x.districts} of 33 districts are in the file. Missing districts will have no cases.`);
    }
    $("pvWarn").innerHTML = w.map((t) => `<div class="warn">${esc(t)}</div>`).join("");

    $("probSub").textContent = p.problems.length ? Object.entries(p.dropped).map(([k, v]) => `${v} ${k}`).join(", ") : "";
    $("probBody").innerHTML = p.problems.length ? p.problems.map((r) =>
      `<tr><td class="mono">${r.line}</td><td>${esc(r.reason)}</td><td class="mono">${esc(r.value)}</td></tr>`).join("")
      : `<tr><td colspan="3" class="muted">Every row passed the checks.</td></tr>`;
    $("sampBody").innerHTML = p.sample.map((r) =>
      `<tr><td>${esc(r.district)}</td><td>${esc(r.disease)}</td><td class="num">${r.year}</td><td class="num">${r.week}</td>` +
      `<td class="num">${r.cases}</td><td class="muted">${esc(r.source)}</td></tr>`).join("");

    $("commitPanel").hidden = !p.accepted;
    $("commitSub").textContent = `${p.accepted.toLocaleString()} rows ready · database now holds ${p.existing.rows.toLocaleString()}` +
      (p.existing.synthetic ? ` (${p.existing.synthetic.toLocaleString()} synthetic)` : "");
    setMode(p.existing.synthetic ? "replace" : "merge");
    $("pv").hidden = false;
    $("pv").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function setMode(m) {
    mode = m;
    document.querySelectorAll("#modeSwitch button").forEach((b) => b.classList.toggle("on", b.dataset.m === m));
    $("modeHint").textContent = HINT[m];
  }

  /* ---------- commit ---------- */
  function disarm() { armed = false; clearTimeout(armTimer); $("commitBtn").textContent = "Save data"; }

  async function commit() {
    $("commitMsg").textContent = "";
    if (!armed) {
      armed = true;
      $("commitBtn").textContent = mode === "replace" ? "Click again: this replaces existing cases" : "Click again to confirm";
      armTimer = setTimeout(disarm, 5000);
      return;
    }
    disarm();
    $("commitBtn").disabled = true;
    const { res, data } = await api("/data/commit", { method: "POST", json: true,
      body: JSON.stringify({ upload_id: uploadId, mode, retrain: $("retrain").checked }) });
    $("commitBtn").disabled = false;
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("commitMsg").textContent = data.error || "Could not save."; return; }
    let msg = `Saved ${data.inserted.toLocaleString()} rows` + (data.removed ? `, removed ${data.removed.toLocaleString()} old rows` : "") + ". ";
    if (data.retrain_job) msg += "Retraining started: follow it on the Training page.";
    else if (data.retrain_error) msg += data.retrain_error;
    else msg += "Retrain on the Training page so forecasts and thresholds match the new data.";
    uploadId = null;
    $("commitPanel").hidden = true;
    $("pvWarn").innerHTML = `<div class="warn ok-note">${esc(msg)}</div>`;
    loadOverview();
  }

  /* ---------- init ---------- */
  $("gateForm").addEventListener("submit", unlock);
  $("lockBtn").addEventListener("click", () => lock("Locked."));
  $("file").addEventListener("change", (e) => send(e.target.files[0]));
  const dz = $("dz");
  ["dragenter", "dragover"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (e) => send(e.dataTransfer.files[0]));
  document.querySelectorAll("#modeSwitch button").forEach((b) => b.addEventListener("click", () => { disarm(); setMode(b.dataset.m); }));
  $("commitBtn").addEventListener("click", commit);
  $("wxBtn").addEventListener("click", wxStart);
  checkEnabled();
})();