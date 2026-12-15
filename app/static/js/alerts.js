(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ST = { open: ["Open", "high"], acknowledged: ["Acknowledged", "med"], assigned: ["Assigned", "med"],
               resolved: ["Resolved", "low"], closed: ["Dismissed", "flat"] };
  const LV = { high: "High", med: "Medium" };
  const ACT = { open: ["acknowledge", "assign", "resolve", "dismiss"], acknowledged: ["assign", "resolve", "dismiss"],
                assigned: ["assign", "resolve", "dismiss"], resolved: ["reopen"], closed: ["reopen"] };
  const BTN = { acknowledge: ["Acknowledge", "ghost"], assign: ["Assign", "ghost"], resolve: ["Resolve", "primary"],
                dismiss: ["Dismiss as false alarm", "ghost"], reopen: ["Reopen", "primary"] };
  let token = "", openId = null, lastFocus = null;
  const tag = (s) => `<span class="tag ${ST[s][1]}">${ST[s][0]}</span>`;
  const getName = () => { try { return localStorage.getItem("ews_name") || ""; } catch (e) { return ""; } };
  const setName = (v) => { try { localStorage.setItem("ews_name", v); } catch (e) {} };

  async function load() {
    const p = new URLSearchParams({ status: $("f_status").value, disease: $("f_disease").value, level: $("f_level").value });
    const res = await fetch("/api/alerts?" + p);
    const d = await res.json().catch(() => ({ error: "Server error " + res.status + ". Check the Flask terminal." }));
    if (!res.ok || d.error) {
      $("aBody").innerHTML = `<tr><td colspan="9" class="muted">${esc(d.error || "Could not load alerts.")}</td></tr>`;
      return;
    }
    const c = d.counts, act = c.open + c.acknowledged + c.assigned;
    const stat = (v, l, cls) => `<div class="stat"><div class="stat-v ${cls}">${v}</div><div class="stat-l">${l}</div></div>`;
    $("aStats").innerHTML = stat(c.open, "Open, nobody has looked", c.open ? "lvl-high" : "good") +
      stat(c.acknowledged, "Acknowledged", "") + stat(c.assigned, "Assigned", "") +
      stat(c.resolved, "Resolved", "good") + stat(c.closed, "Dismissed", "");
    $("aSub").textContent = `${d.items.length} shown · ${act} need action` + (d.sync_error ? " · could not refresh from forecasts" : "");
    $("aBody").innerHTML = d.items.length ? d.items.map((a) =>
      `<tr class="click" data-id="${a.id}"><td><span class="tag ${a.level}">${LV[a.level]}</span></td><td>${esc(a.district)}</td>` +
      `<td>${esc(a.disease)}</td><td class="mono">${a.year} W${a.week}</td><td class="num">${a.cases}</td>` +
      `<td class="num">${a.change == null ? "-" : (a.change > 0 ? "+" : "") + a.change + "%"}</td><td>${tag(a.status)}</td>` +
      `<td class="muted">${esc(a.assigned_to) || "-"}</td><td class="muted">${esc(a.updated)}</td></tr>`).join("")
      : `<tr><td colspan="9" class="muted">No alerts match. When a district is forecast at Medium or High, it appears here.</td></tr>`;
  }

  function renderDetail(d) {
    const a = d.alert;
    $("dTitle").textContent = `${a.district} · ${a.disease}`;
    const ev = d.events.map((e) =>
      `<li><b>${esc(e.actor)}</b> <span class="ev-a">${esc(e.action)}</span>` +
      (e.to_status && e.to_status !== e.from_status ? ` ${tag(e.to_status)}` : "") +
      `<time>${esc(e.when)}</time>${e.note ? `<p>${esc(e.note)}</p>` : ""}</li>`).join("");
    const acts = (ACT[a.status] || []).map((k) =>
      `<button type="button" class="btn ${BTN[k][1]} small" data-act="${k}">${a.status === "assigned" && k === "assign" ? "Reassign" : BTN[k][0]}</button>`).join("");
    $("dBody").innerHTML =
      `<div class="res-head"><div><div class="res-kicker">Level and status</div><span class="tag big ${a.level}">${LV[a.level]}</span> ${tag(a.status)}</div>` +
      `<div class="res-fig"><div class="res-kicker">Forecast cases</div><div class="res-num">${a.cases}</div></div></div>` +
      `<dl class="kv" style="margin-top:16px"><dt>Week</dt><dd>${a.year} W${a.week}</dd><dt>Change vs last week</dt><dd>${a.change == null ? "-" : (a.change > 0 ? "+" : "") + a.change + "%"}</dd>` +
      `<dt>Assigned to</dt><dd>${esc(a.assigned_to) || "-"}</dd><dt>Created</dt><dd>${esc(a.created)}</dd></dl>` +
      `<h3 class="dh">Update</h3>` +
      `<div class="fld"><label for="dName">Your name</label><input id="dName" class="inp" maxlength="60" value="${esc(getName())}"></div>` +
      `<div class="fld" style="margin-top:12px"><label for="dAsg">Assign to</label><input id="dAsg" class="inp" maxlength="80" value="${esc(a.assigned_to)}" placeholder="e.g. District Health Officer"></div>` +
      `<div class="fld" style="margin-top:12px"><label for="dNote">Note</label><textarea id="dNote" class="inp ta" maxlength="500" placeholder="What was found or decided"></textarea></div>` +
      (token ? "" : `<div class="fld" style="margin-top:12px"><label for="dTok">Admin token</label><input id="dTok" class="inp" type="password" autocomplete="off"><span class="hint">Needed to make changes. Kept in this tab's memory only.</span></div>`) +
      `<div class="form-actions">${acts}<button type="button" class="btn ghost small" data-act="note">Add note only</button></div>` +
      `<div class="form-msg" id="dMsg" role="alert"></div>` +
      `<h3 class="dh">History</h3><ul class="evl">${ev || "<li class='muted'>No events yet.</li>"}</ul>`;
  }

  async function openDetail(id) {
    lastFocus = document.activeElement;
    const res = await fetch("/api/alerts/" + id);
    const d = await res.json().catch(() => ({ error: "Server error " + res.status }));
    if (!res.ok) { $("aSub").textContent = d.error || "Could not open the alert."; return; }
    openId = id;
    renderDetail(d);
    $("drawer").classList.add("open"); $("scrim").classList.add("open");
    $("drawer").setAttribute("aria-hidden", "false");
    $("dClose").focus();
  }

  function closeDetail() {
    $("drawer").classList.remove("open"); $("scrim").classList.remove("open");
    $("drawer").setAttribute("aria-hidden", "true");
    openId = null;
    if (lastFocus) lastFocus.focus();
  }

  async function doAct(action) {
    const msg = $("dMsg");
    msg.textContent = "";
    const name = $("dName").value.trim();
    const tok = token || ($("dTok") ? $("dTok").value : "");
    if (!tok) { msg.textContent = "Enter the admin token."; return; }
    document.querySelectorAll("#dBody [data-act]").forEach((b) => (b.disabled = true));
    const res = await fetch(`/api/admin/alerts/${openId}/act`, { method: "POST",
      headers: { "Content-Type": "application/json", "X-Admin-Token": tok },
      body: JSON.stringify({ action, actor: name, note: $("dNote").value, assignee: $("dAsg").value }) });
    const d = await res.json().catch(() => ({ error: "Server error " + res.status }));
    if (!res.ok) {
      if (res.status === 401 || res.status === 429) token = "";
      document.querySelectorAll("#dBody [data-act]").forEach((b) => (b.disabled = false));
      msg.textContent = d.error || "Could not save.";
      return;
    }
    token = tok; setName(name);
    await openDetail(openId);
    load();
  }

  /* ---------- notifications ---------- */
  const NT = { sent: "low", failed: "high", pending: "med" };

  async function nChannels() {
    const res = await fetch("/api/admin/notify/channels");
    const c = await res.json().catch(() => ({}));
    const chip = (name, on) => `<span class="chip ${on ? "empty" : ""}">${name}: ${on ? "configured" : "not configured"}</span>`;
    $("nChan").innerHTML = chip("Email", c.email) + chip("Telegram", c.telegram);
    $("nTestEmail").disabled = !c.email;
    $("nTestTg").disabled = !c.telegram;
    $("nSub").textContent = c.email || c.telegram ? "Active" : "Off. Add settings to .env";
  }

  async function nShow() {
    $("nMsg").textContent = "";
    const tok = token || $("nTok").value;
    if (!tok) { $("nMsg").textContent = "Enter the admin token."; return; }
    const res = await fetch("/api/admin/notify/status", { headers: { "X-Admin-Token": tok } });
    const d = await res.json().catch(() => ({ error: "Server error " + res.status }));
    if (!res.ok) { if (res.status === 401 || res.status === 429) token = ""; $("nMsg").textContent = d.error || "Could not load."; return; }
    token = tok;
    const dest = [d.channels.email ? "email to " + d.to.join(", ") : "", d.channels.telegram ? "Telegram chat " + d.chat : ""].filter(Boolean).join(" · ");
    $("nSub").textContent = (dest || "No channel configured") + " · levels: " + d.levels.join(", ");
    $("nBody").innerHTML = d.recent.length ? d.recent.map((n) =>
      `<tr><td class="mono">${esc(n.when)}</td><td>${esc(n.channel)}</td><td>${esc(n.district)} (${esc(n.disease)})</td>` +
      `<td><span class="tag ${n.level}">${n.level === "high" ? "High" : "Medium"}</span></td>` +
      `<td><span class="tag ${NT[n.status]}">${n.status}</span></td><td class="muted">${esc(n.error) || (n.tries > 1 ? n.tries + " tries" : "")}</td></tr>`).join("")
      : `<tr><td colspan="6" class="muted">Nothing sent yet.</td></tr>`;
  }

  async function nTest(ch) {
    $("nMsg").textContent = "";
    const tok = token || $("nTok").value;
    if (!tok) { $("nMsg").textContent = "Enter the admin token."; return; }
    $("nMsg").textContent = "Sending...";
    const res = await fetch("/api/admin/notify/test", { method: "POST",
      headers: { "Content-Type": "application/json", "X-Admin-Token": tok }, body: JSON.stringify({ channel: ch }) });
    const d = await res.json().catch(() => ({ error: "Server error " + res.status }));
    if (res.status === 401 || res.status === 429) token = "";
    else if (res.ok) token = tok;
    $("nMsg").textContent = res.ok ? "Test message sent. Check your " + (ch === "email" ? "inbox." : "Telegram chat.") : (d.error || "Could not send.");
  }

  $("nShow").addEventListener("click", nShow);
  $("nTestEmail").addEventListener("click", () => nTest("email"));
  $("nTestTg").addEventListener("click", () => nTest("telegram"));
  nChannels();

  $("aBody").addEventListener("click", (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) openDetail(tr.dataset.id); });
  $("dBody").addEventListener("click", (e) => { const b = e.target.closest("button[data-act]"); if (b) doAct(b.dataset.act); });
  $("dClose").addEventListener("click", closeDetail);
  $("scrim").addEventListener("click", closeDetail);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDetail(); });
  ["f_status", "f_disease", "f_level"].forEach((id) => $(id).addEventListener("change", load));
  load().then(() => { const o = new URLSearchParams(location.search).get("open"); if (o) openDetail(o); });
})();