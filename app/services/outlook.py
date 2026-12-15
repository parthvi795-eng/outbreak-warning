import math
from collections import defaultdict
from datetime import date, timedelta

from app.db import query
from ml import predict as mp

HORIZONS = 4
MAX_ORIGINS = 60
_cache = {}


def _wadd(w, n):
    return w + timedelta(days=7 * n)


def _f(x):
    return None if x is None else float(x)


def _label(d):
    return f"{d.day} {d.strftime('%b')}"


def _clim_at(clim, w):
    c = clim.get(w.isocalendar()[1])
    return c if c is not None else clim.get(52)


def chain(m, dl, actual, wx, clim, origin, horizons=HORIZONS):
    """Recursive forecast from `origin` (the last week with known cases).
    actual: {week: cases}; wx: {week: (rain, temp, rh)}; clim: {iso_week: (rain, temp, rh)}.
    Returns [(week, cases, level, p_high)] or None if an input is missing."""
    pred, out = {}, []
    for h in range(1, horizons + 1):
        t = _wadd(origin, h)
        lags = []
        for k in (1, 2, 3):
            w = _wadd(t, -k)
            v = actual.get(w) if w <= origin else pred.get(w)
            if v is None:
                return None
            lags.append(math.log1p(v))
        rows = []
        for k in range(1, 9):
            w = _wadd(t, -k)
            row = wx.get(w) if w <= origin else None     # weather after the origin is not used
            if row is None or None in row:
                row = _clim_at(clim, w)
            if row is None:
                return None
            rows.append(row)
        wk = t.isocalendar()[1]
        feats = {"c1": lags[0], "c2": lags[1], "c3": lags[2],
                 "rain_recent": math.log1p(sum(r[0] for r in rows[:3]) / 3),
                 "rain_lag": math.log1p(sum(r[0] for r in rows[3:8]) / 5),
                 "temp": rows[0][1], "rh": rows[0][2],
                 "sin_w": math.sin(2 * math.pi * wk / 52), "cos_w": math.cos(2 * math.pi * wk / 52),
                 "dist_level": dl}
        o = mp.predict_with(m, feats)
        pred[t] = o["cases"]
        out.append((t, o["cases"], o["level"], o["probs"]["high"]))
    return out


def _load(disease, train_end):
    names = {r["id"]: r["name"] for r in query("SELECT id, name FROM districts")}
    actual = defaultdict(dict)
    for r in query("SELECT district_id, week_start, cases FROM cases_weekly WHERE disease=%s", (disease,)):
        actual[r["district_id"]][r["week_start"]] = float(r["cases"])
    wx, acc = defaultdict(dict), defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0.0, 0.0]))
    for r in query("SELECT district_id, week_start, rainfall_mm, temp_avg_c, humidity_pct FROM weather_weekly"):
        row = (_f(r["rainfall_mm"]), _f(r["temp_avg_c"]), _f(r["humidity_pct"]))
        did, ws = r["district_id"], r["week_start"]
        wx[did][ws] = row
        if ws <= train_end and None not in row:
            a = acc[did][ws.isocalendar()[1]]
            a[0] += 1
            a[1] += row[0]; a[2] += row[1]; a[3] += row[2]
    clim = {did: {k: (a[1] / a[0], a[2] / a[0], a[3] / a[0]) for k, a in per.items()}
            for did, per in acc.items()}
    dl = {r["district_id"]: math.log1p(float(r["m"])) for r in query(
        "SELECT district_id, AVG(cases) AS m FROM cases_weekly WHERE disease=%s AND week_start<=%s "
        "GROUP BY district_id", (disease, train_end))}
    return names, actual, wx, clim, dl


def _backtest(m, names, actual, wx, clim, dl, last, val_end):
    thr = m.get("thresholds") or {}
    acc = [{"n": 0, "ae": 0.0, "nn": 0, "nae": 0.0, "hw": 0, "hc": 0, "fa": 0} for _ in range(HORIZONS)]
    origins = 0
    for i in range(1, MAX_ORIGINS + 1):
        o = _wadd(last, -i)
        if o + timedelta(days=7) <= val_end:          # every target must be after the validation period
            break
        origins += 1
        for did, name in names.items():
            if did not in dl:
                continue
            ch = chain(m, dl[did], actual.get(did, {}), wx.get(did, {}), clim.get(did, {}), o)
            if ch is None:
                continue
            base = actual[did].get(o)
            hi = (thr.get(name) or [None, None])[1]
            for h, (t, cases, level, _p) in enumerate(ch):
                a = actual[did].get(t)
                if a is None:
                    continue
                s = acc[h]
                s["n"] += 1
                s["ae"] += abs(cases - a)
                if base is not None:
                    s["nn"] += 1
                    s["nae"] += abs(base - a)
                if hi is not None:
                    is_high = a >= hi
                    s["hw"] += is_high
                    if level == "high":
                        if is_high:
                            s["hc"] += 1
                        else:
                            s["fa"] += 1
    if not origins:
        return None
    rows = [{"h": h + 1, "n": s["n"], "mae": round(s["ae"] / s["n"], 2) if s["n"] else None,
             "naive_mae": round(s["nae"] / s["nn"], 2) if s["nn"] else None,
             "high_weeks": s["hw"], "caught": s["hc"], "false_alarms": s["fa"]} for h, s in enumerate(acc)]
    return {"origins": origins, "from": _label(_wadd(last, -origins + 1)), "to": _label(_wadd(last, -1)),
            "rows": rows}


def _compute(disease, m):
    train_end = date.fromisoformat(m.get("train_end") or "2024-12-31")
    val_end = date.fromisoformat(m["trained_through"])
    names, actual, wx, clim, dl = _load(disease, train_end)
    last = max((w for s in actual.values() for w in s), default=None)
    if last is None:
        raise ValueError("No case data is loaded.")
    districts, totals = [], [0.0] * HORIZONS
    high, med, best = [0] * HORIZONS, [0] * HORIZONS, [("", -1.0)] * HORIZONS
    skipped = 0
    for did in sorted(names, key=names.get):
        ch = chain(m, dl[did], actual.get(did, {}), wx.get(did, {}), clim.get(did, {}), last) if did in dl else None
        if ch is None:
            skipped += 1
            continue
        hs = []
        for h, (t, cases, level, ph) in enumerate(ch):
            totals[h] += cases
            high[h] += level == "high"
            med[h] += level == "med"
            if cases > best[h][1]:
                best[h] = (names[did], cases)
            hs.append({"cases": round(cases, 1), "level": level, "p_high": round(ph, 3)})
        districts.append({"id": did, "name": names[did], "h": hs})
    return {"disease": disease, "origin": _label(last), "origin_iso": last.isoformat(),
            "weeks": [_label(_wadd(last, h)) for h in range(1, HORIZONS + 1)],
            "last_total": round(sum(actual[d].get(last, 0) for d in actual), 1),
            "totals": [round(x, 1) for x in totals], "high": high, "med": med,
            "top": [b[0] for b in best], "districts": districts, "skipped": skipped,
            "backtest": _backtest(m, names, actual, wx, clim, dl, last, val_end),
            "model": {"trained_through": m["trained_through"], "cutoff": m.get("high_cutoff")}}


def get(disease):
    m = mp.load(disease)
    c = query("SELECT MAX(week_start) AS a, COUNT(*) AS n FROM cases_weekly WHERE disease=%s", (disease,))[0]
    w = query("SELECT MAX(week_start) AS a, COUNT(*) AS n FROM weather_weekly")[0]
    if not c["a"]:
        raise ValueError("No case data is loaded.")
    key = (mp.stamp(m), m.get("high_cutoff"), c["a"], c["n"], w["a"], w["n"])
    hit = _cache.get(disease)
    if hit and hit[0] == key:
        return hit[1]
    res = _compute(disease, m)
    _cache[disease] = (key, res)
    return res