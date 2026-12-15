from datetime import datetime, timedelta

from app.db import query
from app.services import alerts as alertsvc
from app.services import outlook
from app.services.pdfdoc import H, W, Pdf, text_width, wrap
from ml import predict as mp

DISEASES = ("dengue", "malaria")
M = 40
CW = W - 2 * M
INK, GREY, RULE, PANEL = (31, 29, 24), (110, 106, 95), (205, 200, 188), (244, 241, 233)
TEAL, ORANGE = (45, 150, 140), (225, 100, 60)
LVL = {"low": (46, 139, 104), "med": (190, 130, 20), "high": (196, 58, 48)}
LVL_TXT = {"low": "Low", "med": "Medium", "high": "High"}
STATE_COL = {"Stable": LVL["low"], "Elevated": LVL["med"], "Critical": LVL["high"]}
ALERT_TXT = {"open": "Open", "acknowledged": "Acknowledged", "assigned": "Assigned",
             "resolved": "Resolved", "closed": "Dismissed"}


def _lbl(d, year=True):
    return f"{d.day} {d.strftime('%b')}" + (f" {d.year}" if year else "")


# ---------------- data ----------------

def gather(disease):
    last = query("SELECT MAX(week_start) AS w FROM cases_weekly WHERE disease=%s", (disease,))[0]["w"]
    if last is None:
        raise ValueError("No case data is loaded.")
    nxt = last + timedelta(days=7)
    run = query("SELECT id, model_name FROM model_runs WHERE disease=%s AND purpose='forecast' "
                "AND is_active=1 ORDER BY id DESC LIMIT 1", (disease,))
    if not run:
        raise ValueError("No forecasts are loaded. Run pipeline/06_load_model.py.")
    run = run[0]

    rows = query("""
        SELECT d.id, d.name, COALESCE(c.cases, 0) AS last_week, f.predicted_cases, f.risk_level
        FROM districts d
        LEFT JOIN cases_weekly c ON c.district_id=d.id AND c.disease=%s AND c.week_start=%s
        LEFT JOIN forecasts f ON f.district_id=d.id AND f.disease=%s AND f.week_start=%s AND f.model_run_id=%s
        ORDER BY d.name""", (disease, last, disease, nxt, run["id"]))

    amap, alerts_ok = {}, True
    try:
        alertsvc.ensure_tables()
        iso = nxt.isocalendar()
        for r in query("SELECT district_id, status FROM alerts WHERE disease=%s AND year=%s AND epi_week=%s",
                       (disease, iso[0], iso[1])):
            amap[r["district_id"]] = r["status"]
    except Exception:  # noqa: BLE001 - the report is still useful without alert statuses
        alerts_ok = False

    districts = []
    for r in rows:
        last_w, fc = int(r["last_week"]), int(round(float(r["predicted_cases"] or 0)))
        districts.append({"id": r["id"], "name": r["name"], "last": last_w, "fc": fc,
                          "level": r["risk_level"] or "low", "alert": amap.get(r["id"], "")})
    high = sum(d["level"] == "high" for d in districts)
    med = sum(d["level"] == "med" for d in districts)
    n = len(districts)
    last_total, fc_total = sum(d["last"] for d in districts), sum(d["fc"] for d in districts)
    state = "Critical" if (high >= 3 or (n and high / n > 0.1)) else ("Elevated" if (high >= 1 or med >= 4) else "Stable")

    start = last - timedelta(days=7 * 25)
    act = {r["week_start"]: float(r["n"]) for r in query(
        "SELECT week_start, SUM(cases) AS n FROM cases_weekly WHERE disease=%s AND week_start BETWEEN %s AND %s "
        "GROUP BY week_start", (disease, start, last))}
    fcs = {r["week_start"]: float(r["n"]) for r in query(
        "SELECT week_start, SUM(predicted_cases) AS n FROM forecasts WHERE disease=%s AND model_run_id=%s "
        "AND week_start BETWEEN %s AND %s GROUP BY week_start", (disease, run["id"], start, nxt))}
    weeks = [start + timedelta(days=7 * i) for i in range(26)] + [nxt]
    trend = {"labels": weeks, "actual": [act.get(w) for w in weeks], "forecast": [fcs.get(w) for w in weeks]}

    try:
        o = outlook.get(disease)
        bt = {r["h"]: r["mae"] for r in ((o.get("backtest") or {}).get("rows") or [])}
        outl = {"weeks": o["weeks"], "totals": o["totals"], "high": o["high"], "med": o["med"], "top": o["top"],
                "mae": [bt.get(h) for h in range(1, 5)]}
    except Exception:  # noqa: BLE001
        outl = None

    model = {"name": run["model_name"], "mae": None, "recall": None, "cutoff": None, "through": None}
    try:
        m = mp.load(disease)
        rep = m.get("metrics") or {}
        model.update(mae=((rep.get("regression") or {}).get("NegBinomial") or {}).get("MAE"),
                     recall=((rep.get("classifier") or {}).get("Logistic") or {}).get("high_recall"),
                     cutoff=m.get("high_cutoff"), through=m.get("trained_through"))
    except Exception:  # noqa: BLE001
        pass
    synthetic = query("SELECT COUNT(*) AS n FROM cases_weekly WHERE disease=%s AND source='SYNTHETIC'",
                      (disease,))[0]["n"] > 0
    return {"disease": disease, "last_week": last, "next_week": nxt, "last_total": last_total, "fc_total": fc_total,
            "change": round((fc_total - last_total) / last_total * 100) if last_total else 0,
            "high": high, "med": med, "n": n, "state": state, "districts": districts, "trend": trend,
            "outlook": outl, "model": model, "synthetic": synthetic, "alerts_ok": alerts_ok}


# ---------------- layout ----------------

class Doc:
    def __init__(self, title):
        self.p = Pdf(title)
        self.y = 0

    def new_page(self, first=False):
        if not first:
            self.p.new_page()
        self.p.text(M, 28, "Vector-Borne Disease Watch  |  Weekly situation report", 8, color=GREY)
        self.p.line(M, 34, M + CW, 34, RULE)
        self.y = 52

    def ensure(self, h):
        if self.y + h > H - 50:
            self.new_page()

    def heading(self, left, right="", rcol=INK, size=14):
        self.ensure(44)
        self.p.text(M, self.y + size, left, size, True, INK)
        if right:
            self.p.text(M + CW, self.y + size, right, size, True, rcol, "r")
        self.y += size + 5
        self.p.line(M, self.y, M + CW, self.y, INK, 0.8)
        self.y += 12

    def sub(self, s):
        self.ensure(28)
        self.p.text(M, self.y + 9, s, 10, True, INK)
        self.y += 16

    def para(self, s, size=8.5, color=GREY, gap=6):
        for ln in wrap(s, size, CW):
            self.ensure(size + 5)
            self.p.text(M, self.y + size, ln, size, color=color)
            self.y += size + 3.5
        self.y += gap

    def notice(self, s):
        lines = wrap(s, 8.5, CW - 22)
        h = len(lines) * 12 + 12
        self.ensure(h + 8)
        self.p.rect(M, self.y, CW, h, fill=(253, 244, 225))
        self.p.rect(M, self.y, 4, h, fill=LVL["med"])
        for i, ln in enumerate(lines):
            self.p.text(M + 14, self.y + 15 + i * 12, ln, 8.5, color=(90, 60, 0))
        self.y += h + 12

    def kpis(self, items):
        gap, h = 8, 54
        w = (CW - gap * 3) / 4
        self.ensure(h + 12)
        for i, (lab, val, sub, col) in enumerate(items):
            x = M + i * (w + gap)
            self.p.rect(x, self.y, w, h, fill=PANEL, stroke=RULE)
            self.p.text(x + 8, self.y + 14, lab, 7.5, color=GREY)
            self.p.text(x + 8, self.y + 35, val, 17, True, col)
            self.p.text(x + 8, self.y + 47, sub, 7.5, color=GREY)
        self.y += h + 14

    def chart(self, tr):
        lab, act, fc = tr["labels"], tr["actual"], tr["forecast"]
        n, h = len(lab), 90
        self.ensure(h + 44)
        self.p.text(M, self.y + 9, "Weekly cases, state total: reported (bars) and model forecast (line)", 8, color=GREY)
        top = self.y + 18
        base = top + h
        mx = max([v for v in act + fc if v is not None] + [1])
        step = CW / n
        bw = step * 0.62

        def yv(v):
            return base - (v / mx) * h

        self.p.line(M, base, M + CW, base, RULE)
        for i, v in enumerate(act):
            if v:
                self.p.rect(M + i * step + (step - bw) / 2, yv(v), bw, base - yv(v), fill=TEAL)
        pts = [(M + i * step + step / 2, yv(v)) for i, v in enumerate(fc) if v is not None]
        for a, b in zip(pts, pts[1:]):
            self.p.line(a[0], a[1], b[0], b[1], ORANGE, 1.4)
        if pts:
            self.p.rect(pts[-1][0] - 2.5, pts[-1][1] - 2.5, 5, 5, fill=ORANGE)
        self.p.text(M, top + 9, f"max {round(mx):,}", 7, color=GREY)
        for i in (0, n // 2, n - 1):
            al = "l" if i == 0 else ("r" if i == n - 1 else "c")
            x = M if i == 0 else (M + CW if i == n - 1 else M + i * step + step / 2)
            self.p.text(x, base + 11, _lbl(lab[i], False) + (" (forecast)" if i == n - 1 else ""), 7, color=GREY, align=al)
        self.y = base + 24

    def _cell(self, x, w, al, s, size, bold, color):
        s = str(s)
        while len(s) > 1 and text_width(s, size, bold) > w - 8:
            s = s[:-2] + "."
        yb = self.y + self._rh - 5
        if al == "r":
            self.p.text(x + w - 4, yb, s, size, bold, color, "r")
        else:
            self.p.text(x + 4, yb, s, size, bold, color)

    def table(self, cols, rows, size=8.5, rh=16):
        self._rh = rh

        def head():
            self.p.rect(M, self.y, CW, rh, fill=PANEL)
            x = M
            for lab, w, al in cols:
                self._cell(x, w, al, lab, size - 0.5, True, GREY)
                x += w
            self.y += rh

        self.ensure(rh * 2)
        head()
        for r in rows:
            if self.y + rh > H - 50:
                self.new_page()
                head()
            x = M
            for (lab, w, al), c in zip(cols, r):
                t, col, b = c if isinstance(c, tuple) else (c, INK, False)
                self._cell(x, w, al, t, size, b, col)
                x += w
            self.p.line(M, self.y + rh, M + CW, self.y + rh, RULE, 0.4)
            self.y += rh
        self.y += 10

    def finish(self, generated):
        n = len(self.p.pages)
        for i, ops in enumerate(self.p.pages, 1):
            self.p.cur = ops
            self.p.line(M, H - 38, M + CW, H - 38, RULE)
            self.p.text(M, H - 26, "Decision support only. Confirm in the field before acting.", 7.5, color=GREY)
            self.p.text(M + CW, H - 26, f"Generated {generated:%d %b %Y, %H:%M}  |  Page {i} of {n}", 7.5, color=GREY, align="r")
        return self.p.output()


def _chg(v):
    return f"{v:+d}%"


def section(d, s):
    name = s["disease"].capitalize()
    d.heading(name, s["state"], STATE_COL[s["state"]])
    d.kpis([
        ("Cases, last week", f"{s['last_total']:,}", f"week of {_lbl(s['last_week'])}", INK),
        ("Forecast, next week", f"{s['fc_total']:,}", f"{_chg(s['change'])} vs last week", INK),
        ("High-risk districts", str(s["high"]), f"of {s['n']}", LVL["high"] if s["high"] else INK),
        ("Medium-risk districts", str(s["med"]), f"of {s['n']}", LVL["med"] if s["med"] else INK),
    ])
    d.chart(s["trend"])

    flagged = sorted([x for x in s["districts"] if x["level"] != "low"], key=lambda x: -x["fc"])
    if flagged:
        d.sub(f"Districts needing attention ({len(flagged)})" + (", top 15 shown" if len(flagged) > 15 else ""))
        shown = flagged[:15]
    else:
        d.sub("No district is forecast above Low risk. Highest forecasts:")
        shown = sorted(s["districts"], key=lambda x: -x["fc"])[:5]
    cols = [("District", 150, "l"), ("Level", 65, "l"), ("Last week", 70, "r"), ("Forecast", 70, "r"),
            ("Change", 70, "r"), ("Alert status", 90, "l")]
    rows = []
    for x in shown:
        pct = round((x["fc"] - x["last"]) / max(x["last"], 1) * 100)
        alert = ALERT_TXT.get(x["alert"], "-" if s["alerts_ok"] else "n/a")
        rows.append([x["name"], (LVL_TXT[x["level"]], LVL[x["level"]], True), str(x["last"]), str(x["fc"]), _chg(pct), alert])
    d.table(cols, rows)

    o = s["outlook"]
    if o:
        d.sub("Four-week outlook (state total)")
        cols = [("Week", 105, "l"), ("Cases", 70, "r"), ("vs last week", 70, "r"), ("High", 45, "r"),
                ("Medium", 50, "r"), ("Highest district", 110, "l"), ("Typical error", 65, "r")]
        rows = []
        for i, w in enumerate(o["weeks"]):
            ch = round((o["totals"][i] - s["last_total"]) / s["last_total"] * 100) if s["last_total"] else 0
            mae = o["mae"][i]
            rows.append([f"+{i + 1}  {w}", f"{round(o['totals'][i]):,}", _chg(ch), str(o["high"][i]), str(o["med"][i]),
                         o["top"][i], "-" if mae is None else f"+/-{mae:.1f}"])
        d.table(cols, rows)
        d.para("Weeks after the first use average weather for that time of year and the model's own earlier forecasts, "
               "so uncertainty grows. Trust the first week most. Typical error is the average miss per district-week "
               "on the model's test weeks.")
    else:
        d.para("The four-week outlook could not be computed for this report.")

    m = s["model"]
    bits = [f"Model: {m['name']}"]
    if m["mae"] is not None:
        bits.append(f"test MAE {m['mae']:.2f} cases per district-week")
    if m["recall"] is not None:
        bits.append(f"caught {m['recall'] * 100:.0f}% of High weeks on the test weeks")
    if m["cutoff"] is not None:
        bits.append(f"High flagged when P(High) is at least {m['cutoff'] * 100:.1f}%")
    if m["through"]:
        bits.append(f"trained through {m['through']}")
    d.para(". ".join(bits) + ".", 8, GREY)


def render(sections, generated=None):
    generated = generated or datetime.now()
    first = sections[0]
    nx = first["next_week"]
    iso = nx.isocalendar()
    names = " and ".join(s["disease"] for s in sections)
    d = Doc(f"Weekly situation report, week {iso[0]}-W{iso[1]:02d}")
    d.new_page(first=True)
    d.y = 58
    d.p.text(M, d.y + 20, "Weekly situation report", 22, True, INK)
    d.p.text(M + CW, d.y + 20, f"Week {iso[1]} / {iso[0]}", 14, True, ORANGE, "r")
    d.y += 34
    d.p.text(M, d.y + 10, f"Gujarat, {names}. Forecast for the week of {_lbl(nx)}. "
                          f"Reported data through the week of {_lbl(first['last_week'])}.", 9, color=GREY)
    d.y += 26
    if any(s["synthetic"] for s in sections):
        d.notice("Synthetic case data. The weekly case counts behind this report were generated, not reported by "
                 "hospitals, so model scores show the generated pattern and not real-world accuracy. Do not use these "
                 "figures for operational decisions.")
    if len(sections) > 1:
        d.heading("Summary", size=13)
        cols = [("Disease", 110, "l"), ("Status", 90, "l"), ("High", 50, "r"), ("Medium", 55, "r"),
                ("Cases, last week", 100, "r"), ("Forecast", 110, "r")]
        rows = [[s["disease"].capitalize(), (s["state"], STATE_COL[s["state"]], True), str(s["high"]), str(s["med"]),
                 f"{s['last_total']:,}", f"{s['fc_total']:,}  ({_chg(s['change'])})"] for s in sections]
        d.table(cols, rows, size=9, rh=18)
    for i, s in enumerate(sections):
        if i:
            d.new_page()
        section(d, s)
    d.heading("How to read this report", size=11)
    d.para("Risk levels compare each district's forecast with its own history: Medium is the 70th and High the 90th "
           "percentile of its weekly cases in the training years. The High alert is raised on a model probability "
           "cut-off, which deliberately catches more outbreaks at the cost of extra false alarms. Alert status comes "
           "from the Alerts page.", 8.5, GREY, 0)
    return d.finish(generated)


def build(diseases):
    secs = [gather(x) for x in diseases]
    data = render(secs)
    iso = secs[0]["next_week"].isocalendar()
    return data, f"vector-borne-report-{iso[0]}-W{iso[1]:02d}.pdf"