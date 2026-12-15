  const olCache = {};

  async function loadOutlook(did) {
    $("olMsg").textContent = "";
    if (!olCache[disease]) {
      const res = await fetch("/api/outlook?disease=" + disease);
      const o = await res.json().catch(() => ({ error: "Server error " + res.status }));
      if (!res.ok || o.error) { $("olBody").innerHTML = ""; $("olMsg").textContent = o.error || "Outlook unavailable."; return; }
      olCache[disease] = o;
    }
    const o = olCache[disease], x = o.districts.find((d) => d.id === did);
    if (!x) { $("olBody").innerHTML = ""; $("olMsg").textContent = "This district has no outlook (missing data)."; return; }
    const bt = o.backtest ? o.backtest.rows : [];
    $("olSub").textContent = "From the week of " + o.origin;
    $("olBody").innerHTML = x.h.map((h, i) => {
      const err = bt[i] && bt[i].mae != null ? "±" + bt[i].mae.toFixed(1) : "-";
      return `<tr><td>+${i + 1} · ${o.weeks[i]}</td><td class="num">${h.cases}</td>` +
        `<td><span class="tag ${h.level}">${LABEL[h.level]}</span></td>` +
        `<td class="num">${Math.round(h.p_high * 100)}%</td><td class="num">${err}</td></tr>`;
    }).join("");
    $("olMsg").textContent = "Weeks after the first use average weather for that time of year and the model's own earlier " +
      "forecasts. Typical error is the state-wide average per district-week for that horizon, from the test weeks.";
  }



(function () {
    const COLORS = { ink: "#e8ecf4", ink2: "#8b94a9", rule: "rgba(255,255,255,.07)", low: "#34d399", med: "#fbbf24", high: "#ff6b4a" };
  const LABEL = { low: "Low", med: "Medium", high: "High" };
  const $ = (id) => document.getElementById(id);

  Chart.defaults.font.family = '"IBM Plex Mono", Consolas, monospace';
  Chart.defaults.font.size = 11;
  Chart.defaults.color = COLORS.ink2;

  const params = new URLSearchParams(location.search);
  let disease = params.get("disease") === "malaria" ? "malaria" : "dengue";
  let districtId = params.get("district");
  const charts = {};

  function draw(key, canvasId, config) {
    if (charts[key]) charts[key].destroy();
    charts[key] = new Chart($(canvasId), config);
  }

  function syncSwitch() {
    document.querySelectorAll("#diseaseSwitch button").forEach((b) =>
      b.classList.toggle("on", b.dataset.d === disease));
  }

  function renderFigures(s) {
    const up = s.change_pct !== null && s.change_pct > 0;
    const figs = [
      [s.last_week_cases.toLocaleString(), "Last week", ""],
      [s.forecast === null ? "n/a" : s.forecast.toLocaleString(), "Forecast, next week", ""],
      [s.change_pct === null ? "n/a" : (up ? "+" : "") + s.change_pct + "%", "Expected change", up ? "" : "good"],
      [s.level ? LABEL[s.level] : "n/a", "Risk level", s.level ? "lvl-" + s.level : ""],
      [`${s.medium_min} / ${s.high_min}`, "Medium / High threshold", "small"],
    ];
    $("fFigures").innerHTML = figs.map((f) =>
      `<div class="stat"><div class="stat-v ${f[2]}">${f[0]}</div><div class="stat-l">${f[1]}</div></div>`).join("");
  }

  function renderTrend(t) {
    const flat = (v) => t.labels.map(() => v);
    draw("trend", "trendChart", {
      type: "line",
      data: {
        labels: t.labels,
        datasets: [
          { label: "Reported", data: t.actual, borderColor: COLORS.ink, backgroundColor: COLORS.ink,
            borderWidth: 2, pointRadius: 1.5, tension: 0.25 },
          { label: "Forecast", data: t.forecast, borderColor: COLORS.high, backgroundColor: COLORS.high,
            borderWidth: 2, borderDash: [6, 4], pointRadius: 2, tension: 0.25 },
          { label: "Medium threshold", data: flat(t.medium), borderColor: COLORS.med, borderWidth: 1,
            borderDash: [2, 3], pointRadius: 0 },
          { label: "High threshold", data: flat(t.high), borderColor: COLORS.high, borderWidth: 1,
            borderDash: [2, 3], pointRadius: 0 },
        ],
      },
      options: {
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "top", align: "end", labels: { boxWidth: 18, boxHeight: 2 } } },
        scales: {
          x: { grid: { display: false }, ticks: { maxTicksLimit: 12 } },
          y: { beginAtZero: true, grid: { color: COLORS.rule }, border: { display: false } },
        },
      },
    });
  }

  function renderProb(s, meta) {
    if (!s.prob) {
      $("probSub").textContent = "";
      $("probBox").innerHTML = `<p class="chart-note">Class probabilities are not available for the ${meta.model} model. ` +
        `Run pipeline/06_load_model.py to load the trained classifier.</p>`;
      $("probNote").textContent = "";
      return;
    }
    $("probSub").textContent = "Week of " + meta.next_week;
    $("probBox").innerHTML = ["low", "med", "high"].map((k) => {
      const pct = s.prob[k] * 100;
      return `<div class="prob"><span class="pl">${LABEL[k]}</span>` +
        `<div class="pbar"><i class="${k}" style="width:${pct.toFixed(1)}%"></i></div>` +
        `<span class="pv">${pct.toFixed(0)}%</span></div>`;
    }).join("");
    $("probNote").textContent = `Predicted level: ${LABEL[s.level]}. ` +
      `Probabilities come from the multinomial logistic classifier.`;
  }

  function renderRain(r) {
    draw("rain", "rainChart", {
      type: "bar",
      data: {
        labels: r.labels,
        datasets: [
          { type: "bar", label: "Rainfall (mm/week)", data: r.rainfall, backgroundColor: "#b9b095",
            yAxisID: "y", order: 2, barPercentage: 0.9 },
          { type: "line", label: "Cases", data: r.cases, borderColor: COLORS.ink, backgroundColor: COLORS.ink,
            borderWidth: 2, pointRadius: 1.5, tension: 0.25, yAxisID: "y1", order: 1 },
        ],
      },
      options: {
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "top", align: "end", labels: { boxWidth: 18, boxHeight: 6 } } },
        scales: {
          x: { grid: { display: false }, ticks: { maxTicksLimit: 12 } },
          y: { beginAtZero: true, position: "left", grid: { color: COLORS.rule }, border: { display: false },
               title: { display: true, text: "mm" } },
          y1: { beginAtZero: true, position: "right", grid: { drawOnChartArea: false }, border: { display: false },
                title: { display: true, text: "cases" } },
        },
      },
    });
  }

  function renderLag(l, name, synthetic) {
    draw("lag", "lagChart", {
      type: "bar",
      data: {
        labels: l.labels,
        datasets: [{ data: l.values, borderWidth: 0, barPercentage: 0.8,
          backgroundColor: l.values.map((_, i) => (i === l.peak ? COLORS.high : "#b9b095")) }],
      },
      options: {
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { display: false }, title: { display: true, text: "Lag (weeks)" } },
          y: { min: -0.5, max: 1, grid: { color: COLORS.rule }, border: { display: false } },
        },
      },
    });
    $("lagNote").textContent =
      `In ${name}, rainfall is most strongly linked to cases ${l.peak} weeks later (r = ${l.values[l.peak].toFixed(2)}).` +
      (synthetic ? " The cases are synthetic, so this shows the pattern built into the generator, not a real finding." : "");
  }

  function renderLedger(rows, s) {
    $("ledgerSub").textContent = s.district_mae === null ? "" :
      `District backtest MAE ${s.district_mae} cases over ${s.backtest_weeks} weeks`;
    const tag = (lv) => lv ? `<span class="tag ${lv}">${LABEL[lv]}</span>` : `<span class="muted">pending</span>`;
    $("ledgerBody").innerHTML = rows.map((r) => {
      const hit = r.actual_level && r.actual_level === r.pred_level;
      const err = r.error === null ? "" : (r.error > 0 ? "+" : "") + r.error;
      return `<tr><td>${r.week}</td><td class="num">${r.actual === null ? "-" : r.actual}</td>` +
        `<td class="num">${r.forecast}</td><td class="num">${err}</td>` +
        `<td>${tag(r.pred_level)}</td><td>${tag(r.actual_level)}${hit ? ' <span class="ok">match</span>' : ""}</td></tr>`;
    }).join("");
  }

  async function load() {
    const q = `?disease=${disease}` + (districtId ? `&district=${districtId}` : "");
    const res = await fetch("/api/forecast" + q);
    const d = await res.json();
    if (!res.ok || d.error) {
      $("fMeta").textContent = "Forecast error: " + (d.error || res.status);
      $("fFigures").innerHTML = "";
      return;
    }
    districtId = String(d.district.id);
    $("districtSel").value = districtId;
    history.replaceState(null, "", `/forecast?district=${districtId}&disease=${disease}`);
    document.title = `${d.district.name} forecast · Vector-Borne Disease Watch`;

    $("fMeta").textContent =
      `${d.district.name}, ${disease}. Reported through week of ${d.meta.last_week}, forecast for week of ${d.meta.next_week}. Model: ${d.meta.model}.`;
    $("dataFlag").style.display = d.meta.synthetic ? "inline-block" : "none";
    $("trendSub").textContent = d.district.name;

    renderFigures(d.summary);
    renderTrend(d.trend);
    renderProb(d.summary, d.meta);
    renderRain(d.rain);
    renderLag(d.lag, d.district.name, d.meta.synthetic);
    renderLedger(d.table, d.summary);
    loadOutlook(d.district.id);
  }

  async function init() {
    const list = await (await fetch("/api/districts")).json();
    $("districtSel").innerHTML = list.map((x) => `<option value="${x.id}">${x.name}</option>`).join("");
    $("districtSel").addEventListener("change", (e) => { districtId = e.target.value; load(); });
    document.querySelectorAll("#diseaseSwitch button").forEach((b) => {
      b.addEventListener("click", () => { disease = b.dataset.d; syncSwitch(); load(); });
    });
    syncSwitch();
    load();
  }

  init();
})();