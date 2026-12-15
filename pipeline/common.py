import csv, os
from collections import defaultdict
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
PROC = os.path.join(ROOT, "data", "processed")


def week_monday(d):
    return d - timedelta(days=d.weekday())


def to_float(x):
    try:
        return float(x) if x not in ("", None) else None
    except ValueError:
        return None


def avg(v):
    return sum(v) / len(v) if v else None


def weekly_weather():
    """Raw daily CSV -> {(district, monday): {...}}, complete 7-day weeks only."""
    acc = defaultdict(list)
    with open(os.path.join(RAW, "weather_daily.csv"), newline="") as fh:
        for r in csv.DictReader(fh):
            acc[(r["district"], week_monday(date.fromisoformat(r["date"])))].append(r)
    out = {}
    for key, rows in acc.items():
        if len(rows) < 7:
            continue

        def col(c):
            return [to_float(r[c]) for r in rows if to_float(r[c]) is not None]

        rain = col("rain_mm")
        out[key] = {
            "rain": sum(rain) / len(rain) * 7 if len(rain) >= 5 else None,
            "t_mean": avg(col("t_mean")), "t_min": avg(col("t_min")),
            "t_max": avg(col("t_max")), "rh": avg(col("rh_mean")),
        }
    return out


def connect():
    import pymysql
    from dotenv import load_dotenv
    from pymysql.cursors import DictCursor
    load_dotenv(os.path.join(ROOT, ".env"), override=True)
    return pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"), port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "root"), password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "outbreak_ews"), charset="utf8mb4",
        cursorclass=DictCursor, autocommit=False,
    )