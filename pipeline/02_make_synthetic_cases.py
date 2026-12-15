import csv, math, os, random, sys
from collections import defaultdict
from common import RAW, weekly_weather
from districts import DISTRICT_INFO

OUT = os.path.join(RAW, "cases_raw.csv")
if os.path.exists(OUT) and "--force" not in sys.argv:
    raise SystemExit("cases_raw.csv already exists (maybe real data). Not overwriting. Use --force.")

rng = random.Random(2026)


def poisson(lam):
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        k += 1
        p *= rng.random()
        if p <= L:
            return k - 1


def negbin(mu, k=6.0):
    return poisson(rng.gammavariate(k, mu / k)) if mu > 0 else 0


YEAR_F = {}


def year_factor(dis, yr):
    if (dis, yr) not in YEAR_F:
        YEAR_F[(dis, yr)] = math.exp(rng.gauss(0, 0.35))
    return YEAR_F[(dis, yr)]


PARAMS = {  # rain lag window (weeks), optimal temp, temp width, rain half-sat, base level
    "dengue": dict(lags=(4, 8), t_opt=29, t_w=6, rain_k=40, base=40, idx=3),
    "malaria": dict(lags=(2, 5), t_opt=27, t_w=7, rain_k=50, base=30, idx=4),
}


def fill_forward(vals, default):
    out, prev = [], default
    for v in vals:
        prev = v if v is not None else prev
        out.append(prev)
    return out


def main():
    wk = weekly_weather()
    by_d = defaultdict(dict)
    for (d, mon), v in wk.items():
        by_d[d][mon] = v
    rows = []
    for info in DISTRICT_INFO:
        name = info[0]
        weeks = sorted(by_d[name])
        rain = fill_forward([by_d[name][w]["rain"] for w in weeks], 0.0)
        tmean = fill_forward([by_d[name][w]["t_mean"] for w in weeks], 28.0)
        rh = fill_forward([by_d[name][w]["rh"] for w in weeks], 60.0)
        for dis, p in PARAMS.items():
            scale, level = info[p["idx"]], 0.1
            lo, hi = p["lags"]
            for i in range(8, len(weeks)):
                rl = sum(rain[i - k] for k in range(lo, hi + 1)) / (hi - lo + 1)
                rain_eff = 1 - math.exp(-rl / p["rain_k"])
                temp_f = math.exp(-((tmean[i] - p["t_opt"]) / p["t_w"]) ** 2)
                hum_f = min(1.0, max(0.2, rh[i] / 100)) ** 1.5
                iso = weeks[i].isocalendar()
                driver = 0.04 + rain_eff * temp_f * hum_f
                level = 0.55 * level + 0.45 * driver * year_factor(dis, iso[0])
                rows.append([name, dis, iso[0], iso[1], negbin(scale * p["base"] * level), "SYNTHETIC"])
    with open(OUT, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["district", "disease", "year", "epi_week", "cases", "source"])
        w.writerows(rows)
    print(f"wrote {len(rows)} rows -> {OUT}")


if __name__ == "__main__":
    main()