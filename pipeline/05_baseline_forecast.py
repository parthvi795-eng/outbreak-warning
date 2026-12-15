from collections import defaultdict
from datetime import timedelta
from common import connect

N_BACK = 12


def predict(series, T):
    c1 = series.get(T - timedelta(days=7))
    if c1 is None:
        return None
    c2 = series.get(T - timedelta(days=14), c1)
    c3 = series.get(T - timedelta(days=21), c2)
    base = 0.5 * c1 + 0.3 * c2 + 0.2 * c3
    a, b = series.get(T - timedelta(days=364)), series.get(T - timedelta(days=371))
    ratio = 1.0
    if a is not None and b is not None:
        ratio = min(1.8, max(0.6, (a + 1) / (b + 1)))
        ratio = 1 + 0.6 * (ratio - 1)
    return base * ratio


def level(x, med, high):
    return "high" if x >= high else ("med" if x >= med else "low")


def main():
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT id FROM districts")
    dids = [r["id"] for r in cur.fetchall()]

    for dis in ("dengue", "malaria"):
        cur.execute("SELECT district_id, week_start, cases FROM cases_weekly WHERE disease=%s", (dis,))
        series = defaultdict(dict)
        for r in cur.fetchall():
            series[r["district_id"]][r["week_start"]] = r["cases"]
        cur.execute("SELECT district_id, medium_min, high_min FROM risk_thresholds WHERE disease=%s", (dis,))
        thr = {r["district_id"]: (r["medium_min"], r["high_min"]) for r in cur.fetchall()}

        all_weeks = [w for s in series.values() for w in s]
        last, first = max(all_weeks), min(all_weeks)
        targets = [last - timedelta(days=7 * i) for i in range(N_BACK - 1, -1, -1)] + [last + timedelta(days=7)]

        rows, abs_e, sq_e, hit, n = [], 0.0, 0.0, 0, 0
        for T in targets:
            iso = T.isocalendar()
            for did in dids:
                s = series.get(did, {})
                p = predict(s, T)
                if p is None:
                    continue
                p = round(p, 2)
                m, h = thr[did]
                lv = level(p, m, h)
                rows.append([did, dis, iso[0], iso[1], T, p, lv])
                actual = s.get(T)
                if actual is not None:
                    e = p - actual
                    abs_e += abs(e)
                    sq_e += e * e
                    n += 1
                    hit += lv == level(actual, m, h)

        cur.execute("SELECT id FROM model_runs WHERE disease=%s AND model_name='SeasonalBaseline'", (dis,))
        old = [r["id"] for r in cur.fetchall()]
        if old:
            fmt = ",".join(["%s"] * len(old))
            cur.execute(f"DELETE FROM forecasts WHERE model_run_id IN ({fmt})", old)
        cur.execute("UPDATE model_runs SET is_active=0 WHERE disease=%s AND purpose='forecast'", (dis,))
        mae, rmse, acc = abs_e / n, (sq_e / n) ** 0.5, hit / n
        cur.execute(
            "INSERT INTO model_runs (disease, model_name, purpose, train_from, train_to, test_from, test_to,"
            " mae, rmse, accuracy, is_active) VALUES (%s,'SeasonalBaseline','forecast',%s,%s,%s,%s,%s,%s,%s,1)",
            (dis, first, targets[0] - timedelta(days=7), targets[0], last, round(mae, 3), round(rmse, 3), round(acc, 4)))
        run_id = cur.lastrowid
        cur.executemany(
            "INSERT INTO forecasts (district_id, disease, year, epi_week, week_start, predicted_cases,"
            " risk_level, model_run_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            [r + [run_id] for r in rows])
        nxt = [r for r in rows if r[4] == targets[-1]]
        print(f"{dis}: backtest MAE {mae:.2f}, RMSE {rmse:.2f}, risk-level accuracy {acc:.1%} | "
              f"next week: {sum(r[6]=='high' for r in nxt)} high, {sum(r[6]=='med' for r in nxt)} medium")
    conn.commit()
    conn.close()


if __name__ == "__main__":
    main()