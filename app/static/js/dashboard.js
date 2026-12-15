  async function loadOutlook() {
    $("olSub").textContent = "";
    const res = await fetch("/api/outlook?disease=" + disease);
    const o = await res.json().catch(() => ({ error: "Server error " + res.status }));
    if (!res.ok || o.error) {
      $("olSub").textContent = o.error || "unavailable";
      $("olBody").innerHTML = `<tr><td colspan="6" class="muted">Outlook unavailable: ${esc(o.error || "unknown error")}</td></tr>`;
      $("btBody").innerHTML = "";
      return;
    }
    $("olSub").textContent = "From the week of " + o.origin;
    $("olBody").innerHTML = o.weeks.map((w, i) => {
      const chg = o.last_total ? Math.round(((o.totals[i] - o.last_total) / o.last_total) * 100) : 0;
      return `<tr><td>+${i + 1} · ${esc(w)}</td><td class="num">${Math.round(o.totals[i]).toLocaleString()}</td>` +
        `<td class="num">${chg > 0 ? "+" : ""}${chg}%</td><td class="num">${o.high[i]}</td>` +
        `<td class="num">${o.med[i]}</td><td>${esc(o.top[i])}</td></tr>`;
    }).join("");
    draw("outlook", "olChart", {
      type: "bar",
      data: { labels: ["Last week"].concat(o.weeks),
        datasets: [{ data: [o.last_total].concat(o.totals), borderWidth: 0, borderRadius: 6, barPercentage: 0.7,
          backgroundColor: ["rgba(139,148,169,.45)", C.acc, "rgba(255,107,74,.8)", "rgba(255,107,74,.6)", "rgba(255,107,74,.45)"] }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } },
        scales: { x: { grid: { display: false } },
                  y: { beginAtZero: true, grid: { color: C.rule }, border: { display: false } } } },
    });
    $("olNote").textContent = "Weeks after the first use average weather for that time of year and the model's own earlier forecasts, " +
      "so uncertainty grows. Trust the first week most." + (o.skipped ? ` ${o.skipped} district(s) skipped for missing data.` : "");

    const bt = o.backtest;
    $("btSub").textContent = bt ? `${bt.origins} forecast dates, ${bt.from} to ${bt.to}` : "";
    $("btBody").innerHTML = bt ? bt.rows.map((r) => r.n
      ? `<tr><td>+${r.h} week${r.h > 1 ? "s" : ""}</td><td class="num">${r.mae.toFixed(2)}</td>` +
        `<td class="num">${r.naive_mae == null ? "-" : r.naive_mae.toFixed(2)}</td>` +
        `<td class="num">${r.caught} of ${r.high_weeks}</td><td class="num">${r.false_alarms}</td></tr>`
      : `<tr><td>+${r.h}</td><td colspan="4" class="muted">No test weeks</td></tr>`).join("")
      : `<tr><td colspan="5" class="muted">No test weeks are available to score this yet.</td></tr>`;
  }



(function () {
  const C = { ink: "#e8ecf4", ink2: "#8b94a9", rule: "rgba(255,255,255,.07)",
              low: "#34d399", med: "#fbbf24", high: "#fb5a5a", acc: "#ff6b4a", acc2: "#2dd4bf" };
  const LABEL = { low: "Low", med: "Medium", high: "High" };
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let disease = "dengue";
  const charts = {};

  Chart.defaults.font.family = '"JetBrains Mono", Consolas, monospace';
  Chart.defaults.font.size = 11;
  Chart.defaults.color = C.ink2;

  function draw(key, id, cfg) {
    if (charts[key]) charts[key].destroy();
    charts[key] = new Chart($(id), cfg);
  }

  const IC = {
    bars: '<svg class="ico" viewBox="0 0 24 24"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>',
    target: '<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/></svg>',
    pin: '<svg class="ico" viewBox="0 0 24 24"><path d="M12 22s7-6.2 7-12a7 7 0 1 0-14 0c0 5.8 7 12 7 12Z"/><circle cx="12" cy="10" r="2.5"/></svg>',
    shield: '<svg class="ico" viewBox="0 0 24 24"><path d="M12 3 4 6v6c0 4.5 3.4 8 8 9 4.6-1 8-4.5 8-9V6l-8-3Z"/><path d="M12 8v5M12 16h.01"/></svg>',
  };

  const pc = (a, b) => (b ? Math.round(((a - b) / b) * 100) : 0);
  const chip = (v, upBad) => v === null ? "" :
    `<span class="delta ${v === 0 ? "flat" : ((v > 0) === upBad ? "bad" : "good")}">${v > 0 ? "+" : ""}${v}%</span>`;

  function spark(vals, color) {
    const v = vals.filter((x) => x != null).slice(-13);
    if (v.length < 2) return "";
    const w = 96, h = 34, mn = Math.min(...v), rg = (Math.max(...v) - mn) || 1;
    const pts = v.map((y, i) => `${((i / (v.length - 1)) * w).toFixed(1)},${(h - 3 - ((y - mn) / rg) * (h - 6)).toFixed(1)}`).join(" ");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}"><polyline pathLength="1" points="${pts}" fill="none" ` +
           `stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  }

  const topOf = (d) => [...d].sort((a, b) => b.forecast - a.forecast)[0];
  const fcLink = (d) => (d && d.id ? `/forecast?district=${d.id}&disease=${disease}` : "/forecast");

  function renderHero(data) {
    const s = data.summary, m = data.meta, top = topOf(data.districts);
    let state = "Stable", cls = "low";
    if (s.high >= 3 || s.high / s.districts > 0.1) { state = "Critical"; cls = "high"; }
    else if (s.high >= 1 || s.med >= 4) { state = "Elevated"; cls = "med"; }
    const msg = (s.high + s.med === 0
      ? `No district is forecast above Low risk for the week of ${m.next_week}. `
      : `${s.high} high-risk and ${s.med} medium-risk districts are forecast for the week of ${m.next_week}. `) +
      `Statewide ${disease} cases are expected to ${s.change_pct > 0 ? "rise" : "fall"} ${Math.abs(s.change_pct)}% to ${s.forecast_cases.toLocaleString()} (from ${s.last_week_cases.toLocaleString()}).`;
    $("hero").innerHTML =
      `<i class="hero-orb o1"></i><i class="hero-orb o2"></i>` +
      `<div class="hero-k">Statewide outlook · ${esc(disease)} · week of ${esc(m.next_week)}</div>` +
      `<div class="hero-state lvl-${cls}"><i class="hero-dot"></i>${state}</div>` +
      `<p class="hero-msg">${esc(msg)}</p>` +
      `<div class="hero-facts">` +
      `<div class="hf"><b>${top ? esc(top.name) : "-"}</b><span>Highest forecast (${top ? top.forecast : 0})</span></div>` +
      `<div class="hf"><b>${s.high + s.med} / ${s.districts}</b><span>Districts flagged</span></div>` +
      `<div class="hf"><b>${esc(m.model)}</b><span>MAE ${m.mae.toFixed(1)} · accuracy ${(m.accuracy * 100).toFixed(0)}%</span></div></div>` +
      `<div class="hero-actions"><a class="btn primary as-link" href="/check-risk">Run a checklist</a>` +
      `<a class="btn ghost as-link" href="${fcLink(top)}">Open district forecast</a>` +
      `<a class="btn ghost as-link" href="/api/report.pdf?disease=${disease}">PDF report: ${esc(disease)}</a>` +
      `<a class="btn ghost as-link" href="/api/report.pdf?disease=both">PDF report: both</a></div>`;
  }

  function renderDonut(s) {
    const low = s.districts - s.high - s.med;
    draw("donut", "donut", {
      type: "doughnut",
      data: { labels: ["Low", "Medium", "High"],
              datasets: [{ data: [low, s.med, s.high], backgroundColor: [C.low, C.med, C.high], borderWidth: 0, borderRadius: 6, spacing: 3 }] },
      options: { maintainAspectRatio: false, cutout: "74%", plugins: { legend: { display: false } } },
    });
    $("donutC").innerHTML = `<b>${s.districts}</b><span>districts</span>`;
    $("donutLeg").innerHTML = [["low", "Low", low], ["med", "Medium", s.med], ["high", "High", s.high]]
      .map(([k, l, n]) => `<li><i class="dot ${k}"></i>${l}<b>${n}</b></li>`).join("");
  }

  function renderFigures(data) {
    const s = data.summary, t = data.trend, d = data.districts;
    const act = t.actual.filter((x) => x != null);
    const wk = act.length > 1 ? pc(act[act.length - 1], act[act.length - 2]) : null;
    const top = topOf(d);
    const low = s.districts - s.high - s.med;
    const pct = (n) => ((n / s.districts) * 100).toFixed(1);
    const cards = [
      [IC.bars, chip(wk, true), s.last_week_cases.toLocaleString(), "Cases, last week", spark(t.actual, C.acc2), ""],
      [IC.target, chip(s.change_pct, true), s.forecast_cases.toLocaleString(), "Forecast, next week", spark(t.forecast, C.acc), ""],
      [IC.pin, top ? `<span class="tag ${top.level}">${LABEL[top.level]}</span>` : "", String(top ? top.forecast : 0),
        "Highest district · " + (top ? esc(top.name) : "-"), "", ""],
      [IC.shield, `<span class="delta flat">${s.districts} total</span>`, String(s.high + s.med), "Districts at Medium or High risk", "",
        `<div class="seg"><i class="low" style="width:${pct(low)}%"></i><i class="med" style="width:${pct(s.med)}%"></i><i class="high" style="width:${pct(s.high)}%"></i></div>`],
    ];
    $("figures").innerHTML = cards.map((c) =>
      `<div class="stat"><div class="stat-top"><span class="stat-ic">${c[0]}</span>${c[1]}</div>` +
      `<div class="stat-v">${c[2]}</div><div class="stat-l">${c[3]}</div>${c[4]}${c[5]}</div>`).join("");
  }

  function renderMap(districts) {
    const map = $("tilemap");
    map.innerHTML = "";
    districts.forEach((d) => {
      const t = document.createElement("div");
      t.className = "tile " + d.level;
      t.style.gridRow = d.row + 1;
      t.style.gridColumn = d.col + 1;
      t.innerHTML = `<b>${esc(d.short)}</b><i>${d.forecast}</i>`;
      t.addEventListener("mouseenter", () => {
        document.querySelectorAll(".tile.sel").forEach((x) => x.classList.remove("sel"));
        t.classList.add("sel");
        $("readout").textContent = `${d.name}: ${LABEL[d.level]} risk, forecast ${d.forecast} (last week ${d.last_week})`;
      });
      t.addEventListener("click", () => { location.href = fcLink(d); });
      map.appendChild(t);
    });
  }

  function renderAlerts(alerts) {
    $("alertCount").textContent = alerts.length + (alerts.length === 1 ? " district flagged" : " districts flagged");
    $("alertBody").innerHTML = alerts.length ? alerts.map((a) => {
      const sign = a.change > 0 ? "+" : "";
      return `<tr><td>${esc(a.name)}</td><td><span class="tag ${a.level}">${LABEL[a.level]}</span></td>` +
             `<td class="num">${a.forecast}</td><td class="num">${sign}${a.change}%</td></tr>`;
    }).join("") : `<tr><td colspan="4" class="muted">No district is forecast above Low risk next week.</td></tr>`;
  }

  function renderTop(districts) {
    const top = [...districts].sort((a, b) => b.forecast - a.forecast).slice(0, 8);
    const mx = Math.max(1, top[0] ? top[0].forecast : 1);
    $("topList").innerHTML = top.map((d, i) => {
      const inner = `<span class="rk">${String(i + 1).padStart(2, "0")}</span><span>${esc(d.name)}</span>` +
        `<span class="bar"><i class="${d.level}" style="width:${Math.max(4, (d.forecast / mx) * 100).toFixed(1)}%"></i></span>` +
        `<span class="v">${d.forecast}</span>`;
      return d.id ? `<a class="tl" href="${fcLink(d)}">${inner}</a>` : `<div class="tl">${inner}</div>`;
    }).join("");
  }

  function renderTrend(t) {
    draw("trend", "trendChart", {
      type: "line",
      data: { labels: t.labels, datasets: [
        { label: "Reported", data: t.actual, borderColor: C.acc2, borderWidth: 2.5, pointRadius: 2, tension: 0.3, fill: true,
          backgroundColor: (ctx) => {
            const a = ctx.chart.chartArea;
            if (!a) return "transparent";
            const g = ctx.chart.ctx.createLinearGradient(0, a.top, 0, a.bottom);
            g.addColorStop(0, "rgba(45,212,191,.28)"); g.addColorStop(1, "rgba(45,212,191,0)");
            return g;
          } },
        { label: "Forecast", data: t.forecast, borderColor: C.acc, backgroundColor: C.acc, borderWidth: 2.5,
          borderDash: [6, 4], pointRadius: 0, tension: 0.3 },
      ] },
      options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "top", align: "end", labels: { boxWidth: 18, boxHeight: 2 } } },
        scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 12 } },
                  y: { beginAtZero: true, grid: { color: C.rule }, border: { display: false } } } },
    });
  }

  function renderLag(l) {
    const peak = l.values.indexOf(Math.max(...l.values));
    $("lagNote").textContent = `Rainfall is most strongly linked to cases ${peak} weeks later (r = ${l.values[peak].toFixed(2)}).`;
    draw("lag", "lagChart", {
      type: "bar",
      data: { labels: l.labels, datasets: [{ data: l.values, borderWidth: 0, borderRadius: 6, barPercentage: 0.78,
        backgroundColor: l.values.map((_, i) => (i === peak ? C.acc : "rgba(139,148,169,.35)")) }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } },
        scales: { x: { grid: { display: false }, title: { display: true, text: "Lag (weeks)" } },
                  y: { min: -0.5, max: 1, grid: { color: C.rule }, border: { display: false } } } },
    });
  }

  function renderPerf(p) {
    if (!p.detail) {
      $("perfSub").textContent = p.model + " (summary only)";
      $("perfReg").innerHTML = `<p class="chart-note">Only summary metrics are stored for this model: MAE ${p.mae.toFixed(1)}, RMSE ${p.rmse.toFixed(1)}. Run pipeline/06_load_model.py to load the trained models.</p>`;
      $("perfClf").innerHTML = ""; $("perfCm").innerHTML = "";
      return;
    }
    const d = p.detail;
    $("perfSub").textContent = `Test ${p.test_from} to ${p.test_to} · ${d.test_rows.toLocaleString()} district-weeks`;
    const reg = Object.entries(d.regression).sort((a, b) => a[1].MAE - b[1].MAE);
    $("perfReg").innerHTML =
      `<table class="ledger"><thead><tr><th>Forecast model</th><th class="num">MAE</th><th class="num">RMSE</th></tr></thead><tbody>` +
      reg.map(([n, m], i) => `<tr><td>${esc(n)}` + (n === p.model ? ` <span class="tag low">deployed</span>` : "") +
        (i === 0 ? ` <span class="tag med">lowest MAE</span>` : "") +
        `</td><td class="num">${m.MAE.toFixed(2)}</td><td class="num">${m.RMSE.toFixed(2)}</td></tr>`).join("") + `</tbody></table>`;
    $("perfClf").innerHTML =
      `<table class="ledger"><thead><tr><th>Risk classifier</th><th class="num">Accuracy</th><th class="num">Macro F1</th><th class="num">High recall</th></tr></thead><tbody>` +
      Object.entries(d.classifier).map(([n, m]) => `<tr><td>${esc(n)}</td><td class="num">${(m.accuracy * 100).toFixed(1)}%</td>` +
        `<td class="num">${m.macro_F1.toFixed(2)}</td><td class="num">${(m.high_recall * 100).toFixed(0)}%</td></tr>`).join("") + `</tbody></table>`;
    const cm = d.classifier.Logistic.confusion, names = ["Low", "Medium", "High"];
    let h = `<table class="cm"><thead><tr><th></th><th colspan="3">Predicted</th></tr><tr><th>Actual</th>${names.map((n) => `<th>${n}</th>`).join("")}</tr></thead><tbody>`;
    cm.forEach((row, i) => {
      const tot = row.reduce((a, b) => a + b, 0) || 1;
      h += `<tr><th>${names[i]}</th>` + row.map((v, j) => {
        const a = 0.12 + 0.78 * v / tot, rgb = i === j ? "52,211,153" : "251,90,90";
        return `<td style="background:rgba(${rgb},${a.toFixed(2)});color:${a > 0.55 ? "#fff" : C.ink}"><b>${v}</b><span>${Math.round(100 * v / tot)}%</span></td>`;
      }).join("") + `</tr>`;
    });
    $("perfCm").innerHTML = h + `</tbody></table>`;
  }

  async function loadPerf() {
    const res = await fetch("/api/model-performance?disease=" + disease);
    const p = await res.json();
    if (!res.ok || p.error) { $("perfSub").textContent = p.error || "unavailable"; return; }
    renderPerf(p);
  }

  async function load() {
    const res = await fetch("/api/dashboard?disease=" + disease);
    const data = await res.json();
    if (!res.ok || data.error) {
      $("meta").textContent = "Dashboard error: " + (data.error || res.status);
      $("figures").innerHTML = ""; $("hero").innerHTML = "";
      return;
    }
    const m = data.meta;
    $("meta").textContent = `Reported: week of ${m.last_week}. Forecast: week of ${m.next_week}. ` +
      `Model: ${m.model} (backtest MAE ${m.mae.toFixed(1)}, risk-level accuracy ${(m.accuracy * 100).toFixed(0)}%).`;
    ui.blur($("meta"));
    $("dataFlag").style.display = m.synthetic ? "inline-block" : "none";

    renderHero(data);
    renderDonut(data.summary);
    renderFigures(data);
    renderMap(data.districts);
    renderAlerts(data.alerts);
    renderTop(data.districts);
    renderTrend(data.trend);
    renderLag(data.lag);
    $("readout").textContent = "Hover a district for details.";
    loadPerf();
    loadOutlook();
  }

  document.querySelectorAll("#diseaseSwitch button").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("#diseaseSwitch button").forEach((x) => x.classList.remove("on"));
      b.classList.add("on");
      disease = b.dataset.d;
      load();
    });
  });

  load();
})();