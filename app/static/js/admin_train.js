(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const TAG = { success: "low", failed: "high", running: "med", interrupted: "med", idle: "med", held: "med" };
  let token = "", since = 0, ticker = null, armed = false, armTimer = null, wasRunning = false, defaultsSet = false;
  let libsOk = null, jobRunning = false;

  function syncStart() {
    const b = $("startBtn");
    b.disabled = jobRunning || libsOk !== true;
    if (!armed) {
      b.textContent = jobRunning ? "Training in progress..."
        : libsOk === null ? "Checking libraries..."
        : libsOk === false ? "Unavailable on this machine" : "Start retraining";
    }
  }

  async function api(path, opts) {
    const o = opts || {};
    const res = await fetch("/api/admin" + path, Object.assign({}, o, {
      headers: Object.assign({ "Content-Type": "application/json", "X-Admin-Token": token }, o.headers || {}),
    }));
    const data = await res.json().catch(() => ({ error: "Server error " + res.status + ". Check the Flask terminal." }));
    return { res, data };
  }
  const dur = (s) => (s == null ? "-" : s >= 60 ? Math.floor(s / 60) + "m " + (s % 60) + "s" : s + "s");
  const pc = (x) => (x == null ? "-" : (x * 100).toFixed(0) + "%");

  /* ---------- gate ---------- */
  async function checkEnabled() {
    const { data } = await api("/enabled");
    if (!data.enabled) {
      $("gateSub").textContent = "disabled";
      $("gateErr").textContent = "Set ADMIN_SECRET_TOKEN (16+ characters) in .env and restart the server.";
      $("unlockBtn").disabled = true;
      $("tok").disabled = true;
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
    $("gate").hidden = true;
    $("trainApp").hidden = false;
    $("lockBtn").style.display = "";
    since = 0; $("trLog").textContent = ""; defaultsSet = false;
    await loadOverview();
    await loadHistory();
    await loadVersions();
    await loadCandidate();
    await loadCutoff();
    syncStart();
    tick();
    ticker = setInterval(tick, 2000);
  }

  function lock(msg) {
    token = "";
    clearInterval(ticker);
    $("trainApp").hidden = true;
    $("gate").hidden = false;
    $("lockBtn").style.display = "none";
    $("gateErr").textContent = msg || "";
  }

  /* ---------- overview ---------- */
  function renderModels(m) {
    $("curModels").innerHTML = ["dengue", "malaria"].map((d) => {
      const x = m[d];
      if (!x) return `<div class="stat"><div class="stat-top"><span class="tag high">${d}</span></div>` +
                     `<div class="stat-v small">No model files</div></div>`;
      const kv = [["Validated through", x.trained_through || "-"], ["Training ends", x.train_end || "2024-12-31 (default)"],
        ["High cut-off", x.cutoff == null ? "top class" : "P(High) ≥ " + (x.cutoff * 100).toFixed(1) + "%"],
        ["Test MAE", x.mae == null ? "-" : x.mae.toFixed(2)], ["High recall", pc(x.high_recall)]];
      return `<div class="stat"><div class="stat-top"><span class="tag low">${d}</span><span class="delta flat">${esc(x.file_time)}</span></div>` +
        `<dl class="kv">${kv.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl></div>`;
    }).join("");
  }

  async function loadOverview() {
    const { res, data } = await api("/overview");
    if (!res.ok) { $("startMsg").textContent = data.error || "Could not load the overview."; return; }
    renderModels(data.models);
    $("dataRange").textContent = data.data.from ? `Data ${data.data.from} to ${data.data.to}` : "";
    if (!defaultsSet) {
      ui.setDate("t_train_end", data.defaults.train_end);
      ui.setDate("t_val_end", data.defaults.val_end);
      defaultsSet = true;
    }
  }

  /* ---------- history ---------- */
  async function loadHistory() {
    const { res, data } = await api("/history");
    if (!res.ok) return;
    $("histBody").innerHTML = data.length ? data.map((h) => {
      const s = h.summary || {};
      const mae = (d) => (s[d] && s[d].mae != null ? s[d].mae.toFixed(2) : "-");
      return `<tr class="click" data-id="${h.id}"><td>#${h.id}</td><td>${esc(h.started)}</td>` +
        `<td><span class="tag ${TAG[h.status] || "med"}">${esc(h.status)}</span></td>` +
        `<td class="mono">${esc(h.train_end)} → ${esc(h.val_end)}</td><td>${h.quick ? "Quick" : "Full"}</td>` +
        `<td class="num">${mae("dengue")}</td><td class="num">${mae("malaria")}</td>` +
        `<td class="num">${dur(h.duration)}</td><td class="muted">${esc(h.note)}</td></tr>`;
    }).join("") : `<tr><td colspan="9" class="muted">No training runs yet.</td></tr>`;
  }

  async function openLog(id) {
    if (wasRunning) return;
    const { res, data } = await api("/history/" + id);
    if (!res.ok) return;
    $("trLog").textContent = data.log || "(empty log)";
    $("trLog").scrollTop = 0;
    $("trMsg").textContent = "Showing the log of run #" + id;
  }

  /* ---------- High cut-off ---------- */
  let cutData = null, cutDis = "dengue", cutChart = null, cutChartDis = null, cutArmed = false, cutTimer = null;
  const r3 = (x) => Math.round(x * 1000) / 1000;
  const cm = () => (cutData ? cutData.models[cutDis] : null);
  const ptAt = (c, v) => c.points.find((p) => Math.abs(p.cut - v) < 1e-9) || null;
  const selCut = () => r3(parseFloat($("cutRange").value));
  const cutTxt = (x) => (x == null ? "top class" : "P(High) ≥ " + (x * 100).toFixed(1) + "%");

  async function loadCutoff() {
    const { res, data } = await api("/models/cutoff");
    if (!res.ok) { $("cutEmpty").textContent = data.error || "Could not load the cut-off data."; return; }
    cutData = data;
    renderCutoff(true);
  }

  function renderCutoff(reset) {
    const m = cm();
    $("cutBody").hidden = true; $("cutEmpty").hidden = false; $("cutMsg").textContent = "";
    if (!m) { $("cutSub").textContent = ""; $("cutEmpty").textContent = "No model files for this disease."; return; }
    $("cutSub").textContent = "Live: " + cutTxt(m.cutoff) + (m.manual ? " (set by hand)" : "");
    if (!m.curve) {
      $("cutEmpty").textContent = m.error ? m.error
        : m.stale ? "The saved curve belongs to an older model. Click Compute curve."
        : "No curve yet. Click Compute curve. It takes under a minute.";
      return;
    }
    $("cutEmpty").hidden = true; $("cutBody").hidden = false;
    const pts = m.curve.points, r = $("cutRange");
    r.min = pts[0].cut; r.max = pts[pts.length - 1].cut; r.step = 0.025;
    if (reset) r.value = m.cutoff != null && ptAt(m.curve, r3(m.cutoff)) ? r3(m.cutoff) : pts[Math.floor(pts.length / 3)].cut;
    buildCutChart(m);
    drawCut();
  }

  function buildCutChart(m) {
    if (cutChart && cutChartDis === cutDis) return;
    if (cutChart) cutChart.destroy();
    cutChartDis = cutDis;
    const pts = m.curve.points, liveIdx = m.cutoff == null ? -1 : pts.findIndex((p) => Math.abs(p.cut - m.cutoff) < 1e-9);
    cutChart = new Chart($("cutChart"), {
      type: "line",
      data: { labels: pts.map((p) => (p.cut * 100).toFixed(1) + "%"), datasets: [
        { label: "High weeks caught (recall)", data: pts.map((p) => p.recall * 100), borderColor: "#34d399", backgroundColor: "#34d399",
          borderWidth: 2.5, tension: 0.25, pointRadius: 0, pointHoverRadius: 4 },
        { label: "Share of alerts that were real (precision)", data: pts.map((p) => (p.precision == null ? null : p.precision * 100)),
          borderColor: "#fb5a5a", backgroundColor: "#fb5a5a", borderWidth: 2.5, tension: 0.25, pointRadius: 0, pointHoverRadius: 4 },
        { label: "Live cut-off", data: pts.map((p, i) => (i === liveIdx ? p.recall * 100 : null)), showLine: false,
          borderColor: "#e8ecf4", backgroundColor: "#e8ecf4", pointStyle: "triangle", pointRadius: 8 },
        { label: "Selected", data: pts.map(() => null), showLine: false, borderColor: "#ff6b4a", backgroundColor: "#ff6b4a", pointRadius: 8 },
      ] },
      options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "top", align: "end", labels: { boxWidth: 14, boxHeight: 2 } } },
        scales: { x: { grid: { display: false }, title: { display: true, text: "Cut-off: flag High when P(High) is at least" }, ticks: { maxTicksLimit: 10 } },
                  y: { min: 0, max: 100, grid: { color: "rgba(255,255,255,.07)" }, border: { display: false }, ticks: { callback: (v) => v + "%" } } } },
    });
  }

  function drawCut() {
    const m = cm();
    if (!m || !m.curve) return;
    const c = m.curve, sel = selCut(), p = ptAt(c, sel);
    if (!p) return;
    $("cutVal").textContent = (sel * 100).toFixed(1) + "%";
    cutChart.data.datasets[3].data = c.points.map((q) => (q.cut === sel ? q.recall * 100 : null));
    cutChart.update("none");

    const live = m.cutoff == null ? c.top_class : ptAt(c, r3(m.cutoff));
    const same = m.cutoff != null && Math.abs(m.cutoff - sel) < 1e-9;
    const f = (x, k) => (x == null ? "-" : k === "pct" ? (x * 100).toFixed(1) + "%" : k === "f2" ? x.toFixed(2) : String(x));
    const rows = [
      ["High weeks caught", (q) => `${q.tp} of ${c.high_weeks}`, "tp", true],
      ["High weeks missed", (q) => q.fn, "fn", false],
      ["High alerts raised", (q) => q.flagged, "flagged", null],
      ["False alarms", (q) => `${q.fp}` + (q.flagged ? ` (${Math.round(100 * q.fp / q.flagged)}% of alerts)` : ""), "fp", false],
      ["Accuracy", (q) => f(q.accuracy, "pct"), "accuracy", true],
      ["Macro F1", (q) => f(q.macro_F1, "f2"), "macro_F1", true],
    ];
    $("cutRows").innerHTML = rows.map(([label, show, key, higher]) => {
      const d = live ? p[key] - live[key] : null;
      let txt = "-", cls = "";
      if (d != null) {
        const pct = key === "accuracy";
        txt = Math.abs(d) < (pct ? 0.0005 : 0.005) ? "same" : (d > 0 ? "+" : "") + (pct ? (d * 100).toFixed(1) + " pts" : key === "macro_F1" ? d.toFixed(2) : d);
        if (txt !== "same" && higher !== null) cls = (higher ? d > 0 : d < 0) ? "better" : "worse";
      }
      return `<tr><td>${label}</td><td class="num">${live ? show(live) : "-"}</td><td class="num">${show(p)}</td><td class="num ${cls}">${txt}</td></tr>`;
    }).join("");
    $("cutNote").textContent = `Scored on ${c.test_rows.toLocaleString()} test district-weeks (${c.from} to ${c.to}) containing ${c.high_weeks} High weeks. ` +
      "Because the curve is measured on these test weeks, a cut-off picked from it is an operating choice, not an unbiased accuracy figure. " +
      "A normal retrain returns to a cut-off chosen on the validation year.";
    $("cutApply").disabled = same || jobRunning;
    if (!cutArmed) $("cutApply").textContent = same ? "This is the live cut-off" : "Apply cut-off";
  }

  async function cutCompute() {
    $("cutMsg").textContent = "";
    if (jobRunning) { $("cutMsg").textContent = "Wait for the training run to finish."; return; }
    const b = $("cutCompute");
    b.disabled = true; b.textContent = "Computing...";
    const { res, data } = await api("/models/cutoff/curve", { method: "POST" });
    b.disabled = false; b.textContent = "Compute curve";
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("cutMsg").textContent = data.error || "Could not compute the curve."; return; }
    cutData = data; cutChartDis = null;
    renderCutoff(true);
  }

  async function cutApply() {
    $("cutMsg").textContent = "";
    if (jobRunning) { $("cutMsg").textContent = "Wait for the training run to finish."; return; }
    const btn = $("cutApply");
    if (!cutArmed) {
      cutArmed = true;
      btn.textContent = "Click again to apply to the live model";
      clearTimeout(cutTimer);
      cutTimer = setTimeout(() => { cutArmed = false; drawCut(); }, 5000);
      return;
    }
    clearTimeout(cutTimer); cutArmed = false;
    btn.disabled = true;
    $("cutMsg").textContent = "Applying and reloading MySQL...";
    const { res, data } = await api("/models/cutoff/apply", { method: "POST",
      body: JSON.stringify({ disease: cutDis, cutoff: selCut() }) });
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("cutMsg").textContent = data.error || "Could not apply."; btn.disabled = false; drawCut(); return; }
    await loadOverview(); await loadVersions(); await loadCutoff();
    $("cutMsg").textContent = `${cutDis}: cut-off is now ${(data.cutoff * 100).toFixed(1)}%. The previous files were saved as ${data.backup}.`;
  }

  /* ---------- candidate model ---------- */
  const METRICS = [["MAE", "MAE", true, (x) => x.toFixed(2)], ["RMSE", "RMSE", true, (x) => x.toFixed(2)],
    ["High recall", "high_recall", false, pc], ["Accuracy", "accuracy", false, pc], ["Macro F1", "macro_F1", false, (x) => x.toFixed(2)]];
  let candArmed = null, candTimer = null;

  function candChange(k, lowerBetter, cand, inc) {
    const diff = cand - inc, pct = k === "high_recall" || k === "accuracy";
    if (Math.abs(diff) < 0.005 && !pct) return ["same", ""];
    if (pct && Math.abs(diff) < 0.0005) return ["same", ""];
    const txt = (diff > 0 ? "+" : "") + (pct ? (diff * 100).toFixed(1) + " pts" : diff.toFixed(2));
    return [txt, (lowerBetter ? diff < 0 : diff > 0) ? "better" : "worse"];
  }

  async function loadCandidate() {
    const { res, data } = await api("/models/candidate");
    if (!res.ok) return;
    $("candPanel").hidden = !data.exists;
    if (!data.exists) return;
    $("candSub").textContent = "Trained " + data.created;
    const v = data.verdict;
    $("candVerdict").innerHTML = `<div class="warn${v.ok ? " ok-note" : ""}">` +
      (v.ok ? "This candidate is not worse than the live model, so it would pass the guard."
            : esc(v.reasons.join(" "))) + "</div>";
    let rows = "", notes = [];
    for (const d of ["dengue", "malaria"]) {
      const c = data.comparison[d];
      if (!c) continue;
      if (c.note) notes.push(`${d}: ${c.note}`);
      METRICS.forEach(([label, k, lower, fmt], i) => {
        const inc = c.incumbent ? c.incumbent[k] : null, cand = c.candidate[k];
        const [txt, cls] = inc == null ? ["-", ""] : candChange(k, lower, cand, inc);
        rows += `<tr><td>${i === 0 ? esc(d) : ""}</td><td>${label}</td>` +
          `<td class="num">${inc == null ? "-" : fmt(inc)}</td><td class="num">${fmt(cand)}</td>` +
          `<td class="num ${cls}">${txt}</td></tr>`;
      });
      const cut = (x) => (x == null ? "top class" : "P(High) ≥ " + (x * 100).toFixed(1) + "%");
      rows += `<tr><td></td><td>High cut-off</td><td class="num">${c.incumbent ? cut(c.incumbent.cutoff) : "-"}</td>` +
        `<td class="num">${cut(c.candidate.cutoff)}</td><td></td></tr>`;
    }
    $("candBody").innerHTML = rows;
    $("candNote").textContent = "Both models are scored on the same " +
      (data.comparison.dengue ? data.comparison.dengue.test_rows.toLocaleString() : "") +
      " test rows per disease. " + notes.join(" ");
    candArmed = null;
    $("candPromote").textContent = "Promote candidate";
    $("candDiscard").textContent = "Discard";
  }

  function arm(name, btn, label) {
    if (candArmed === name) { clearTimeout(candTimer); candArmed = null; return true; }
    candArmed = name;
    btn.textContent = "Click again to confirm";
    clearTimeout(candTimer);
    candTimer = setTimeout(() => { candArmed = null; btn.textContent = label; }, 5000);
    return false;
  }

  async function candPromote() {
    $("candMsg").textContent = "";
    if (jobRunning) { $("candMsg").textContent = "Wait for the current job to finish."; return; }
    if (!arm("promote", $("candPromote"), "Promote candidate")) return;
    const { res, data } = await api("/models/candidate/promote", { method: "POST" });
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (!res.ok) { $("candMsg").textContent = data.error || "Could not promote."; return; }
    $("trLog").textContent = "";
    since = 0; wasRunning = true; jobRunning = true;
    syncStart();
    tick();
  }

  async function candDiscard() {
    $("candMsg").textContent = "";
    if (!arm("discard", $("candDiscard"), "Discard")) return;
    const { res, data } = await api("/models/candidate/discard", { method: "POST" });
    if (!res.ok) { $("candMsg").textContent = data.error || "Could not discard."; return; }
    loadCandidate();
  }

  /* ---------- model versions ---------- */
  let verArmed = null, verTimer = null;

  function diff(v, base) {
    if (v == null || base == null || Math.abs(v - base) < 0.005) return "";
    const d = v - base;
    return ` <span class="muted">(${d > 0 ? "+" : ""}${d.toFixed(2)})</span>`;
  }

  async function loadVersions() {
    const { res, data } = await api("/models/versions");
    if (!res.ok) { $("verMsg").textContent = data.error || "Could not load versions."; return; }
    const cur = data.current, cd = cur.dengue || {}, cmal = cur.malaria || {};
    const win = (m) => (m ? `${esc(m.train_end || "2024-12-31")} → ${esc(m.trained_through || "?")}` : "-");
    const f2 = (x) => (x == null ? "-" : x.toFixed(2));
    let h = `<tr><td><b>Live</b> <span class="tag low">current</span></td><td>${esc(cd.file_time || "-")}</td>` +
      `<td class="mono">${win(cd)}</td><td class="num">${f2(cd.mae)}</td><td class="num">${f2(cmal.mae)}</td>` +
      `<td class="num">${pc(cd.high_recall)}</td><td class="num">${pc(cmal.high_recall)}</td><td></td></tr>`;
    h += data.versions.map((v) => {
      const d = v.models.dengue, m = v.models.malaria;
      const act = v.complete
        ? `<button class="btn ghost small" data-id="${v.id}">Restore</button>`
        : `<span class="tag high">incomplete</span>`;
      return `<tr><td class="mono">${v.id}</td><td>${esc(v.created)}</td><td class="mono">${win(d)}</td>` +
        `<td class="num">${f2(d && d.mae)}${diff(d && d.mae, cd.mae)}</td>` +
        `<td class="num">${f2(m && m.mae)}${diff(m && m.mae, cmal.mae)}</td>` +
        `<td class="num">${pc(d && d.high_recall)}</td><td class="num">${pc(m && m.high_recall)}</td><td>${act}</td></tr>`;
    }).join("");
    $("verBody").innerHTML = h || `<tr><td colspan="8" class="muted">No versions yet.</td></tr>`;
    verArmed = null;
  }

  async function restore(btn) {
    const id = btn.dataset.id;
    $("verMsg").textContent = "";
    if (jobRunning) { $("verMsg").textContent = "Wait for the training run to finish."; return; }
    if (verArmed !== id) {
      verArmed = id;
      btn.textContent = "Click again to restore";
      clearTimeout(verTimer);
      verTimer = setTimeout(() => { verArmed = null; btn.textContent = "Restore"; }, 5000);
      return;
    }
    clearTimeout(verTimer);
    document.querySelectorAll("#verBody button").forEach((b) => (b.disabled = true));
    $("verMsg").textContent = "Restoring and reloading MySQL...";
    const { res, data } = await api("/models/restore", { method: "POST", body: JSON.stringify({ id }) });
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    $("verMsg").textContent = res.ok
      ? `Restored ${data.restored}. The model it replaced was saved as ${data.previous_backup}.`
      : (data.error || "Restore failed.");
    await loadOverview();
    await loadVersions();
    await loadCutoff();
  }

  /* ---------- live status ---------- */
  function renderLibs(l) {
    libsOk = l.ok;
    const box = $("libsLine");
    if (l.ok === true) {
      box.innerHTML = '<i class="dot low"></i> Training libraries are ready.';
    } else if (l.ok === false) {
      box.innerHTML = '<i class="dot high"></i> Training libraries are unavailable on this machine: ' +
        esc(l.detail) + ' Use the Colab notebook instead.';
    } else {
      box.innerHTML = '<i class="spin"></i> Checking training libraries. The first check can take a minute or two. ' +
        'The button enables itself when it finishes.';
    }
    syncStart();
  }

  function renderJob(j) {
    const running = j.status === "running";
    $("trTag").className = "tag " + (TAG[j.status] || "med");
    $("trTag").textContent = j.status;
    $("trFill").style.width = j.pct + "%";
    $("trPct").textContent = j.pct + "%";
    if (j.msg || running) $("trMsg").textContent = j.msg;
    if (j.lines.length) {
      const pre = $("trLog");
      const stick = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 40;
      pre.textContent += j.lines.join("\n") + "\n";
      if (stick) pre.scrollTop = pre.scrollHeight;
    }
    since = j.next;
    jobRunning = running;
    syncStart();
    if (wasRunning && !running) { loadHistory(); loadOverview(); loadVersions(); loadCandidate(); loadCutoff(); }
    wasRunning = running;
  }

  async function tick() {
    if (!token) return;
    const { res, data } = await api("/train/status?since=" + since);
    if (res.status === 401 || res.status === 429) { lock(data.error); return; }
    if (res.ok) { renderLibs(data.libs); renderJob(data); }
  }

  /* ---------- start ---------- */
  function disarm() {
    armed = false;
    clearTimeout(armTimer);
    syncStart();
  }

  async function start() {
    $("startMsg").textContent = "";
    ["train_end", "val_end"].forEach((k) => { $("e_" + k).textContent = ""; });
    if (!armed) {
      armed = true;
      $("startBtn").textContent = "Click again to confirm";
      armTimer = setTimeout(disarm, 5000);
      return;
    }
    disarm();
    const body = { train_end: $("t_train_end").value, val_end: $("t_val_end").value,
                   quick: $("t_mode").value === "quick", note: $("t_note").value, policy: $("t_policy").value };
    const { res, data } = await api("/train", { method: "POST", body: JSON.stringify(body) });
    if (!res.ok) {
      Object.entries(data.fields || {}).forEach(([k, m]) => { const e = $("e_" + k); if (e) e.textContent = m; });
      $("startMsg").textContent = data.error || "Could not start training.";
      return;
    }
    $("trLog").textContent = "";
    since = 0; wasRunning = true;
    jobRunning = true;
    syncStart();
    tick();
  }

  /* ---------- init ---------- */
  $("gateForm").addEventListener("submit", unlock);
  $("lockBtn").addEventListener("click", () => lock("Locked."));
  $("startBtn").addEventListener("click", start);
  $("cutCompute").addEventListener("click", cutCompute);
  $("cutApply").addEventListener("click", cutApply);
  $("cutRange").addEventListener("input", () => { cutArmed = false; drawCut(); });
  document.querySelectorAll("#cutDis button").forEach((b) => b.addEventListener("click", () => {
    cutDis = b.dataset.d; cutArmed = false;
    document.querySelectorAll("#cutDis button").forEach((x) => x.classList.toggle("on", x === b));
    if (cutData) renderCutoff(true);
  }));
  $("candPromote").addEventListener("click", candPromote);
  $("candDiscard").addEventListener("click", candDiscard);
  $("verBody").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-id]");
    if (b) restore(b);
  });
  $("histBody").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (tr) openLog(tr.dataset.id);
  });
  checkEnabled();
})();