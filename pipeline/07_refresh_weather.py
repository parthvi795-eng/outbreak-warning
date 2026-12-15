"""Fetch new complete weeks of weather from Open-Meteo and add them to weather_weekly.
Exit codes: 0 ok / nothing to do, 1 some districts failed, 2 cannot start."""
import argparse, json, sys, time, urllib.parse, urllib.request
from datetime import date, timedelta

from common import avg, connect, to_float, week_monday
from districts import DISTRICT_INFO

LIMITS = {"rain": (0, 1500), "t_mean": (-5, 55), "t_min": (-5, 55), "t_max": (-5, 55), "rh": (0, 100)}


def say(pct, msg):
    print(f"##PROGRESS {int(pct)} {msg}", flush=True)


def target_end(lag):
    """Last Sunday that the archive should already have (same rule as app/services/weatherjob.py)."""
    a = date.today() - timedelta(days=lag)
    return a - timedelta(days=(a.weekday() + 1) % 7)


def fetch(lat, lon, start, end):
    params = {
        "latitude": lat, "longitude": lon,
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "daily": "precipitation_sum,temperature_2m_mean,temperature_2m_max,"
                 "temperature_2m_min,relative_humidity_2m_mean",
        "timezone": "Asia/Kolkata",
    }
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(params)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            wait = 10 * (attempt + 1)
            print(f"   retry in {wait}s ({e})", flush=True)
            time.sleep(wait)
    return None


def weeks_from(d):
    """Daily arrays -> [(monday, {...})], complete 7-day weeks only, stopping at the first unusable week."""
    by = {}
    for i, day in enumerate(d["time"]):
        by.setdefault(week_monday(date.fromisoformat(day)), []).append(i)
    out = []
    for mon in sorted(by):
        idx = by[mon]
        if len(idx) < 7:
            break

        def col(key):
            vals = [to_float(d[key][i]) for i in idx]
            return [v for v in vals if v is not None]

        rain = col("precipitation_sum")
        w = {"rain": sum(rain) / len(rain) * 7 if len(rain) >= 5 else None,
             "t_mean": avg(col("temperature_2m_mean")), "t_min": avg(col("temperature_2m_min")),
             "t_max": avg(col("temperature_2m_max")), "rh": avg(col("relative_humidity_2m_mean"))}
        for k, (lo, hi) in LIMITS.items():
            if w[k] is not None and not lo <= w[k] <= hi:
                w[k] = None
        if w["rain"] is None or w["t_mean"] is None or w["rh"] is None:
            break
        out.append((mon, w))
    return out


def r2(x):
    return None if x is None else round(x, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lag", type=int, default=6)
    a = ap.parse_args()
    end = target_end(a.lag)

    say(2, "Reading the current weather range")
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM districts")
    ids = {r["name"]: r["id"] for r in cur.fetchall()}
    cur.execute("SELECT district_id, MAX(week_start) AS m FROM weather_weekly GROUP BY district_id")
    last = {r["district_id"]: r["m"] for r in cur.fetchall()}

    todo = []
    for name, lat, lon, *_ in DISTRICT_INFO:
        did = ids.get(name)
        if did is None or did not in last:
            print(f"SKIP {name}: no weather history yet (run pipeline 01 to 04 first)", flush=True)
            continue
        start = last[did] + timedelta(days=7)
        if start + timedelta(days=6) <= end:
            todo.append((did, name, lat, lon, start))
    if not todo:
        print(f"Nothing to fetch: every district already has weather through the week ending {end}.", flush=True)
        say(100, "Weather is already up to date")
        return 0

    added, failed = 0, []
    for i, (did, name, lat, lon, start) in enumerate(todo):
        say(5 + 90 * i / len(todo), f"{name} ({i + 1}/{len(todo)})")
        data = fetch(lat, lon, start, end)
        if not data or "daily" not in data:
            failed.append(name)
            print(f"FAILED {name}: no data from Open-Meteo", flush=True)
            continue
        rows = []
        for mon, w in weeks_from(data["daily"]):
            iso = mon.isocalendar()
            rows.append((did, iso[0], iso[1], mon, r2(w["rain"]), r2(w["t_mean"]), r2(w["t_min"]),
                         r2(w["t_max"]), r2(w["rh"])))
        if rows:
            cur.executemany(
                "INSERT INTO weather_weekly (district_id, year, epi_week, week_start, rainfall_mm, temp_avg_c,"
                " temp_min_c, temp_max_c, humidity_pct) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                " ON DUPLICATE KEY UPDATE week_start=VALUES(week_start), rainfall_mm=VALUES(rainfall_mm),"
                " temp_avg_c=VALUES(temp_avg_c), temp_min_c=VALUES(temp_min_c),"
                " temp_max_c=VALUES(temp_max_c), humidity_pct=VALUES(humidity_pct)", rows)
            conn.commit()
            added += len(rows)
        time.sleep(1.5)
    conn.close()

    print(f"Saved {added} district-weeks for {len(todo) - len(failed)} of {len(todo)} districts.", flush=True)
    if failed:
        print("Failed: " + ", ".join(failed) + ". Run the refresh again to retry them.", flush=True)
        return 1
    say(100, "Weather updated")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: {e}", flush=True)
        sys.exit(2)