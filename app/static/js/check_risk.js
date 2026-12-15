(function () {
  const LABEL = { low: "Low", med: "Medium", high: "High" };
  const KEYS = ["week", "c1", "c2", "c3", "rain_recent_mm", "rain_lag_mm", "temp", "rh"];
  const $ = (id) => document.getElementById(id);
  let disease = "dengue";
  let dirty = false;

  function clearErrors() {
    document.querySelectorAll(".err").forEach((e) => (e.textContent = ""));
    document.querySelectorAll(".inp.bad, .sel.bad").forEach((e) => e.classList.remove("bad"));
    $("formMsg").textContent = "";
  }

  function showErrors(fields) {
    Object.entries(fields || {}).forEach(([k, msg]) => {
      const e = $("e_" + k);
      if (e) e.textContent = msg;
      const input = $("f_" + k);
      if (input) input.classList.add("bad");
    });
  }

    function setForm(d) {
    KEYS.forEach((k) => {
      const v = d[k] === null || d[k] === undefined ? "" : d[k];
      if (k === "week") ui.setDate("f_week", v);
      else $("f_" + k).value = v;
    });
    $("basedOn").textContent = d.based_on ? "Values from week of " + d.based_on : "";
    dirty = false;
  }

  async function fill() {
    clearErrors();
    const res = await fetch(`/api/autofill?district=${$("f_district").value}&disease=${disease}`);
    const d = await res.json();
    if (!res.ok) { $("formMsg").textContent = d.error || "Could not load latest data."; return; }
    setForm(d);
  }

  function collect() {
    const body = { district: $("f_district").value, disease };
    KEYS.forEach((k) => { body[k] = $("f_" + k).value; });
    return body;
  }

  function renderResult(r) {
    $("resultEmpty").style.display = "none";
    $("resultBody").style.display = "block";
    $("resultSub").textContent = `${r.district} · ${r.disease} · week of ${r.week}`;

    $("rLevel").innerHTML = `<span class="tag big ${r.level}">${LABEL[r.level]}</span>`;
    $("rCases").textContent = r.cases.toLocaleString(undefined, { maximumFractionDigits: 1 });
    const pct = Math.round(((r.cases - r.last_week_cases) / Math.max(r.last_week_cases, 1)) * 100);
    $("rChange").textContent = `${pct > 0 ? "+" : ""}${pct}% vs. last week (${r.last_week_cases})`;
    $("rModel").textContent = r.model + " forecast, logistic classifier";

    $("rProbs").innerHTML = ["low", "med", "high"].map((k) => {
      const p = r.probs[k] * 100;
      return `<div class="prob"><span class="pl">${LABEL[k]}</span>` +
        `<div class="pbar"><i class="${k}" style="width:${p.toFixed(1)}%"></i></div>` +
        `<span class="pv">${p.toFixed(0)}%</span></div>`;
    }).join("");

    let ctx = `In ${r.district}, ${r.disease} is Medium from ${r.medium_min} cases a week and High from ${r.high_min}.`;
    if (r.rule_level && r.rule_level !== r.level) {
      ctx += ` Using those cut-offs on the forecast alone gives ${LABEL[r.rule_level]}, so the two methods disagree. Treat this as a borderline case.`;
    }
    if (r.synthetic) ctx += " The model was trained on synthetic cases, so this is a demonstration result.";
    $("rCtx").textContent = ctx;

    $("rWarn").innerHTML = r.warnings.map((w) => `<div class="warn"></div>`).join("");
    document.querySelectorAll("#rWarn .warn").forEach((el, i) => { el.textContent = r.warnings[i]; });
    $("rSaved").innerHTML = `Saved to History as <a href="/history?open=${r.id}">#${r.id}</a>.`;
  }

  async function submit(ev) {
    ev.preventDefault();
    clearErrors();
    const btn = $("runBtn");
    btn.disabled = true;
    btn.textContent = "Running...";
    try {
      const res = await fetch("/api/predict", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collect()),
      });
      const d = await res.json();
      if (!res.ok) {
        showErrors(d.fields);
        $("formMsg").textContent = d.error || "Something went wrong.";
        return;
      }
      renderResult(d);
    } catch (e) {
      $("formMsg").textContent = "Could not reach the server.";
    } finally {
      btn.disabled = false;
      btn.textContent = "Run assessment";
    }
  }

  async function init() {
    const list = await (await fetch("/api/districts")).json();
    $("f_district").innerHTML = list.map((x) => `<option value="${x.id}">${x.name}</option>`).join("");
    const ahm = list.find((x) => x.name === "Ahmedabad");
    if (ahm) $("f_district").value = ahm.id;
    ui.sync("f_district");

    KEYS.forEach((k) => $("f_" + k).addEventListener("input", () => { dirty = true; }));
    $("f_district").addEventListener("change", () => { if (!dirty) fill(); });
    document.querySelectorAll("#diseaseSwitch button").forEach((b) => {
      b.addEventListener("click", () => {
        disease = b.dataset.d;
        document.querySelectorAll("#diseaseSwitch button").forEach((x) => x.classList.toggle("on", x === b));
        if (!dirty) fill();
      });
    });
    $("fillBtn").addEventListener("click", fill);
    $("riskForm").addEventListener("submit", submit);
    fill();
  }

  init();
})();