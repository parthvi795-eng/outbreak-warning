import csv, json, os, time, urllib.parse, urllib.request
from datetime import date
from common import RAW
from districts import DISTRICT_INFO

START, END = date(2019, 1, 7), date(2026, 11, 22)   # Monday .. Sunday, whole weeks
OUT = os.path.join(RAW, "weather_daily.csv")
HEAD = ["district", "date", "rain_mm", "t_mean", "t_max", "t_min", "rh_mean"]


def fetch(lat, lon):
    params = {
        "latitude": lat, "longitude": lon,
        "start_date": START.isoformat(), "end_date": END.isoformat(),
        "daily": "precipitation_sum,temperature_2m_mean,temperature_2m_max,"
                 "temperature_2m_min,relative_humidity_2m_mean",
        "timezone": "Asia/Kolkata",
    }
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return json.load(r)
        except Exception as e:
            wait = 20 * (attempt + 1)
            print(f"   retry in {wait}s ({e})")
            time.sleep(wait)
    raise SystemExit("Open-Meteo failed repeatedly. Paste the error to me.")


def main():
    os.makedirs(RAW, exist_ok=True)
    done = set()
    if os.path.exists(OUT):
        with open(OUT, newline="") as fh:
            done = {r["district"] for r in csv.DictReader(fh)}
    is_new = not os.path.exists(OUT)
    with open(OUT, "a", newline="") as fh:
        w = csv.writer(fh)
        if is_new:
            w.writerow(HEAD)
        for name, lat, lon, *_ in DISTRICT_INFO:
            if name in done:
                print("skip", name)
                continue
            print("fetching", name)
            d = fetch(lat, lon)["daily"]
            for i, day in enumerate(d["time"]):
                w.writerow([name, day, d["precipitation_sum"][i], d["temperature_2m_mean"][i],
                            d["temperature_2m_max"][i], d["temperature_2m_min"][i],
                            d["relative_humidity_2m_mean"][i]])
            fh.flush()
            time.sleep(3)
    print("done ->", OUT)


if __name__ == "__main__":
    main()