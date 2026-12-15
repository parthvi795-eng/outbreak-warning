import os
import statistics
from collections import defaultdict
from datetime import timedelta

from app.db import query

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPORT = os.path.join(ROOT, "data", "processed", "cleaning_report.txt")
DISEASES = ("dengue", "malaria")
GAP_ITEMS, SPIKE_ITEMS, SPIKE_LIST = 4, 3, 25


def find_gaps(weeks):
    """weeks: sorted list of Mondays. Returns [(first_missing, last_missing, n_weeks)]."""
    out = []
    for a, b in zip(weeks, weeks[1:]):
        n = (b - a).days // 7 - 1
        if n > 0:
            out.append((a + timedelta(days=7), b - timedelta(days=7), n))
    return out


def find_spikes(points):
    """points: [(week, cases)]. Same rule as pipeline/03_clean.py. Returns (spikes, median)."""
    nz = [c for _, c in points if c > 0]
    med = statistics.median(nz) if nz else 0
    limit = max(30, 8 * med)
    return [(w, c) for w, c in points if c > limit], med


def _status(problem, review):
    return "high" if problem else ("med" if review else "low")


def case_quality():
    names = {r["id"]: r["name"] for r in query("SELECT id, name FROM districts")}
    rows = query("SELECT district_id, disease, week_start, cases FROM cases_weekly "
                 "ORDER BY district_id, disease, week_start")
    series = defaultdict(list)
    for r in rows:
        series[(r["district_id"], r["disease"])].append((r["week_start"], int(r["cases"])))
    last_by = {dis: max((p[-1][0] for (d, x), p in series.items() if x == dis), default=None)
               for dis in DISEASES}

    out, spike_all = [], []
    for did in sorted(names, key=lambda i: names[i]):
        for dis in DISEASES:
            pts = series.get((did, dis))
            if not pts:
                out.append({"district": names[did], "disease": dis, "first": None, "last": None, "present": 0,
                            "expected": 0, "missing": 0, "longest": 0, "stale": None, "spikes": 0,
                            "gaps": [], "spike_items": [], "status": "high", "note": "no case data"})
                continue
            weeks = [w for w, _ in pts]
            gaps = find_gaps(weeks)
            spikes, med = find_spikes(pts)
            expected = (weeks[-1] - weeks[0]).days // 7 + 1
            missing = sum(g[2] for g in gaps)
            stale = (last_by[dis] - weeks[-1]).days // 7
            problem = stale >= 4 or missing > 0.05 * expected
            review = bool(gaps) or stale > 0 or bool(spikes)
            out.append({
                "district": names[did], "disease": dis, "first": str(weeks[0]), "last": str(weeks[-1]),
                "present": len(weeks), "expected": expected, "missing": missing,
                "longest": max((g[2] for g in gaps), default=0), "stale": stale, "spikes": len(spikes),
                "gaps": [f"{a} to {b} ({n} wk)" for a, b, n in sorted(gaps, key=lambda g: -g[2])[:GAP_ITEMS]],
                "spike_items": [f"{w}: {c}" for w, c in sorted(spikes, key=lambda s: -s[1])[:SPIKE_ITEMS]],
                "status": _status(problem, review), "note": ""})
            spike_all += [{"district": names[did], "disease": dis, "week": str(w), "cases": c,
                           "typical": round(med, 1)} for w, c in spikes]
    spike_all.sort(key=lambda s: -s["cases"])
    return out, spike_all


def weather_quality():
    rows = query("""
        SELECT d.name, COUNT(w.id) AS n, MIN(w.week_start) AS a, MAX(w.week_start) AS b,
               SUM(w.rainfall_mm IS NULL) AS nr, SUM(w.temp_avg_c IS NULL) AS nt,
               SUM(w.humidity_pct IS NULL) AS nh,
               SUM(w.rainfall_mm < 0 OR w.rainfall_mm > 1500 OR w.humidity_pct < 0 OR w.humidity_pct > 100
                   OR w.temp_avg_c < -5 OR w.temp_avg_c > 55) AS bad
        FROM districts d LEFT JOIN weather_weekly w ON w.district_id = d.id
        GROUP BY d.id, d.name ORDER BY d.name""")
    newest = max((r["b"] for r in rows if r["b"]), default=None)
    out = []
    for r in rows:
        n = int(r["n"] or 0)
        if not n:
            out.append({"district": r["name"], "first": None, "last": None, "present": 0, "expected": 0,
                        "missing": 0, "null_rain": 0, "null_temp": 0, "null_rh": 0, "bad": 0,
                        "behind": None, "status": "high"})
            continue
        expected = (r["b"] - r["a"]).days // 7 + 1
        missing = max(0, expected - n)
        nr, nt, nh, bad = (int(r[k] or 0) for k in ("nr", "nt", "nh", "bad"))
        behind = (newest - r["b"]).days // 7
        problem = missing > 0.02 * expected or bad > 0 or behind >= 2
        review = missing or nr or nt or nh or behind
        out.append({"district": r["name"], "first": str(r["a"]), "last": str(r["b"]), "present": n,
                    "expected": expected, "missing": missing, "null_rain": nr, "null_temp": nt,
                    "null_rh": nh, "bad": bad, "behind": behind, "status": _status(problem, review)})
    return out


def _cleaning_report():
    try:
        with open(REPORT, encoding="utf-8", errors="replace") as fh:
            text = fh.read(20000)
        return {"text": text, "modified": os.path.getmtime(REPORT)}
    except OSError:
        return None


def _check(name, status, detail):
    return {"name": name, "status": status, "detail": detail}


def report():
    cases, spikes = case_quality()
    weather = weather_quality()
    total_d = len(weather)

    nowhere = [c for c in cases if c["note"]]
    miss = sum(c["missing"] for c in cases)
    exp = sum(c["expected"] for c in cases)
    stale = [c for c in cases if c["stale"] and c["stale"] >= 1]
    wmiss = sum(w["missing"] for w in weather)
    wexp = sum(w["expected"] for w in weather)
    wnull = sum(w["null_rain"] + w["null_temp"] + w["null_rh"] for w in weather)
    wbad = sum(w["bad"] for w in weather)

    unmatched = {r["disease"]: int(r["n"]) for r in query(
        "SELECT c.disease, COUNT(*) AS n FROM cases_weekly c LEFT JOIN weather_weekly w "
        "ON w.district_id = c.district_id AND w.week_start = c.week_start "
        "WHERE w.id IS NULL GROUP BY c.disease")}
    un_total = sum(unmatched.values())
    mon = query("SELECT (SELECT COUNT(*) FROM cases_weekly WHERE WEEKDAY(week_start) <> 0) AS a, "
                "(SELECT COUNT(*) FROM weather_weekly WHERE WEEKDAY(week_start) <> 0) AS b")[0]
    off_monday = int(mon["a"] or 0) + int(mon["b"] or 0)
    sources = [{"source": r["source"] or "unknown", "rows": int(r["n"])} for r in query(
        "SELECT source, COUNT(*) AS n FROM cases_weekly GROUP BY source ORDER BY n DESC")]
    synthetic = sum(s["rows"] for s in sources if s["source"] == "SYNTHETIC")

    checks = [
        _check("Every district has cases for both diseases", "low" if not nowhere else "high",
               "All present." if not nowhere else f"{len(nowhere)} district-disease series have no rows."),
        _check("No missing weeks inside case series", "low" if not miss else "med",
               "No gaps." if not miss else f"{miss} missing weeks out of {exp:,} expected. They are not filled in."),
        _check("Every series reaches the latest case week", "low" if not stale else "med",
               "All current." if not stale else f"{len(stale)} series end earlier than the newest week."),
        _check("No unusual spikes", "low" if not spikes else "med",
               "None found." if not spikes else f"{len(spikes)} weeks above max(30, 8 x the typical week). Confirm they are real."),
        _check("Weather has no missing weeks", "low" if not wmiss else "high",
               "Complete." if not wmiss else f"{wmiss} weeks missing out of {wexp:,}."),
        _check("Weather values are present and in range", "low" if not (wnull or wbad) else "high",
               "All valid." if not (wnull or wbad) else f"{wnull} empty fields and {wbad} out-of-range values."),
        _check("Every case week has weather", "low" if not un_total else "med",
               "All matched." if not un_total else
               f"{un_total:,} case rows have no weather, so the model cannot use them."),
        _check("All weeks start on a Monday", "low" if not off_monday else "high",
               "Yes." if not off_monday else f"{off_monday} rows start on another day."),
        _check("Case counts are real", "low" if not synthetic else "med",
               "No synthetic rows." if not synthetic else
               f"{synthetic:,} rows are synthetic. Results show the generator's pattern, not real accuracy."),
    ]
    return {
        "checks": checks,
        "summary": {"case_complete": round(100 * (1 - miss / exp), 2) if exp else None,
                    "weather_complete": round(100 * (1 - wmiss / wexp), 2) if wexp else None,
                    "districts": total_d, "spikes": len(spikes), "stale": len(stale),
                    "unmatched": un_total, "synthetic": synthetic},
        "cases": cases, "weather": weather, "spikes": spikes[:SPIKE_LIST], "spike_total": len(spikes),
        "sources": sources, "cleaning": _cleaning_report(),
    }