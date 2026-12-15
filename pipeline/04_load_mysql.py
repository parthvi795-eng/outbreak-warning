import csv, math, os
from collections import defaultdict
from common import PROC, connect


def read(name):
    with open(os.path.join(PROC, name), newline="") as fh:
        return list(csv.DictReader(fh))


def nz(x):
    return None if x == "" else float(x)


def pct(vals, p):
    s = sorted(vals)
    k = (len(s) - 1) * p / 100
    lo = int(math.floor(k))
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def batches(rows, n=4000):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def main():
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM districts")
    ids = {r["name"]: r["id"] for r in cur.fetchall()}

    weather = [(ids[r["district"]], int(r["year"]), int(r["epi_week"]), r["week_start"],
                nz(r["rainfall_mm"]), nz(r["temp_avg_c"]), nz(r["temp_min_c"]),
                nz(r["temp_max_c"]), nz(r["humidity_pct"])) for r in read("weather_clean.csv")]
    cur.execute("DELETE FROM weather_weekly")
    for b in batches(weather):
        cur.executemany(
            "INSERT INTO weather_weekly (district_id, year, epi_week, week_start, rainfall_mm,"
            " temp_avg_c, temp_min_c, temp_max_c, humidity_pct) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", b)
    print("weather rows:", len(weather))

    cases_rows = read("cases_clean.csv")
    cases = [(ids[r["district"]], r["disease"], int(r["year"]), int(r["epi_week"]),
              r["week_start"], int(r["cases"]), r["source"]) for r in cases_rows]
    cur.execute("DELETE FROM forecasts")
    cur.execute("DELETE FROM cases_weekly")
    for b in batches(cases):
        cur.executemany(
            "INSERT INTO cases_weekly (district_id, disease, year, epi_week, week_start, cases, source)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s)", b)
    print("case rows:", len(cases))

    series = defaultdict(list)
    for c in cases:
        series[(c[0], c[1])].append(c[5])
    for (did, dis), vals in series.items():
        medium = max(1, round(pct(vals, 70)))
        high = max(medium + 1, round(pct(vals, 90)))
        cur.execute(
            "INSERT INTO risk_thresholds (district_id, disease, medium_min, high_min) VALUES (%s,%s,%s,%s)"
            " ON DUPLICATE KEY UPDATE medium_min=VALUES(medium_min), high_min=VALUES(high_min)",
            (did, dis, medium, high))
    print("thresholds updated:", len(series))
    conn.commit()
    conn.close()


if __name__ == "__main__":
    main()