import csv, os, re, statistics
from collections import defaultdict
from datetime import date, timedelta
from common import RAW, PROC, weekly_weather
from districts import DISTRICT_INFO

CANON = [d[0] for d in DISTRICT_INFO]


def norm(s):
    return re.sub(r"[^a-z]", "", s.lower())


ALIAS = {norm(n): n for n in CANON}
for k, v in {"Kachchh": "Kutch", "Ahmadabad": "Ahmedabad", "Mahesana": "Mehsana",
             "Dangs": "Dang", "The Dangs": "Dang", "Dwarka": "Devbhumi Dwarka",
             "Panchmahals": "Panchmahal", "Panch Mahals": "Panchmahal",
             "Chhotaudepur": "Chhota Udaipur", "Chotaudepur": "Chhota Udaipur",
             "Baroda": "Vadodara"}.items():
    ALIAS[norm(k)] = v

report = []


def log(msg):
    report.append(msg)
    print(msg)


def interpolate(v, max_gap=2):
    filled, i, n = 0, 0, len(v)
    while i < n:
        if v[i] is None:
            j = i
            while j < n and v[j] is None:
                j += 1
            if i > 0 and j < n and (j - i) <= max_gap:
                a, b = v[i - 1], v[j]
                for k in range(i, j):
                    v[k] = a + (b - a) * (k - i + 1) / (j - i + 1)
                    filled += 1
            i = j
        else:
            i += 1
    return filled


LIMITS = {"rain": (0, 1500), "t_mean": (-5, 55), "t_min": (-5, 55), "t_max": (-5, 55), "rh": (0, 100)}


def clean_weather():
    wk = weekly_weather()
    by_d = defaultdict(dict)
    for (d, mon), v in wk.items():
        by_d[d][mon] = v
    out, filled_total, bad_total = [], 0, 0
    for d in CANON:
        if d not in by_d:
            log(f"WEATHER: no data for {d}")
            continue
        weeks = sorted(by_d[d])
        grid = [weeks[0] + timedelta(days=7 * i) for i in range(((weeks[-1] - weeks[0]).days) // 7 + 1)]
        series = {c: [by_d[d].get(w, {}).get(c) for w in grid] for c in LIMITS}
        for c, (lo, hi) in LIMITS.items():
            for i, x in enumerate(series[c]):
                if x is not None and not (lo <= x <= hi):
                    series[c][i] = None
                    bad_total += 1
            filled_total += interpolate(series[c])
        for i, w in enumerate(grid):
            iso = w.isocalendar()

            def g(c):
                x = series[c][i]
                return "" if x is None else round(x, 2)
            out.append([d, iso[0], iso[1], w.isoformat(), g("rain"), g("t_mean"), g("t_min"), g("t_max"), g("rh")])
    log(f"WEATHER: {len(out)} district-weeks | out-of-range values removed: {bad_total} | gaps interpolated: {filled_total}")
    with open(os.path.join(PROC, "weather_clean.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["district", "year", "epi_week", "week_start", "rainfall_mm",
                    "temp_avg_c", "temp_min_c", "temp_max_c", "humidity_pct"])
        w.writerows(out)


def clean_cases():
    path = os.path.join(RAW, "cases_raw.csv")
    if not os.path.exists(path):
        raise SystemExit("data/raw/cases_raw.csv missing. Run 02_make_synthetic_cases.py or add real data.")
    dropped, unknown, seen = defaultdict(int), set(), {}
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        d = ALIAS.get(norm(r.get("district", "")))
        if not d:
            dropped["unknown district"] += 1
            unknown.add(r.get("district", ""))
            continue
        dis = r.get("disease", "").strip().lower()
        if dis not in ("dengue", "malaria"):
            dropped["unknown disease"] += 1
            continue
        try:
            year, wk, n = int(r["year"]), int(r["epi_week"]), int(float(r["cases"]))
        except (ValueError, KeyError):
            dropped["non-numeric field"] += 1
            continue
        if n < 0:
            dropped["negative cases"] += 1
            continue
        try:
            ws = date.fromisocalendar(year, wk, 1)
        except ValueError:
            dropped["invalid year/week"] += 1
            continue
        key = (d, dis, ws)
        if key in seen:
            dropped["duplicate (later row kept)"] += 1
        seen[key] = (year, wk, n, (r.get("source") or "").strip() or "unknown")

    log(f"CASES: {len(rows)} raw rows -> {len(seen)} clean rows")
    for k, v in dropped.items():
        log(f"  dropped {v}: {k}")
    if unknown:
        log(f"  unrecognised district names: {sorted(unknown)}")

    series = defaultdict(list)
    for (d, dis, ws), v in seen.items():
        series[(d, dis)].append((ws, v[2]))
    gaps, outliers = 0, []
    for (d, dis), pts in series.items():
        pts.sort()
        gaps += ((pts[-1][0] - pts[0][0]).days // 7 + 1) - len(pts)
        nz = [c for _, c in pts if c > 0]
        med = statistics.median(nz) if nz else 0
        for ws, c in pts:
            if c > max(30, 8 * med):
                outliers.append((d, dis, ws.isoformat(), c))
    log(f"  missing weeks inside series (not filled): {gaps}")
    log(f"  suspicious spikes (kept, please review): {len(outliers)}")
    for o in outliers[:5]:
        log(f"    {o}")

    with open(os.path.join(PROC, "cases_clean.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["district", "disease", "year", "epi_week", "week_start", "cases", "source"])
        for (d, dis, ws) in sorted(seen):
            year, wk, n, src = seen[(d, dis, ws)]
            w.writerow([d, dis, year, wk, ws.isoformat(), n, src])


if __name__ == "__main__":
    os.makedirs(PROC, exist_ok=True)
    clean_weather()
    clean_cases()
    with open(os.path.join(PROC, "cleaning_report.txt"), "w") as fh:
        fh.write("\n".join(report))