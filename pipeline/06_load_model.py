import csv, json, os
from datetime import date, timedelta
from common import ROOT, PROC, connect

ART = os.path.join(ROOT, "ml", "artifacts")
DISEASES = ("dengue", "malaria")


def need(path, hint):
    if not os.path.exists(path):
        raise SystemExit(f"Missing file: {path}\n{hint}")

def level_of(p_low, p_med, p_high, cut):
    if cut is None:
        return ("low", "med", "high")[max(range(3), key=lambda i: (p_low, p_med, p_high)[i])]
    if p_high >= cut:
        return "high"
    return "med" if p_med > p_low else "low"

def main():
    fc_path = os.path.join(PROC, "forecasts_model.csv")
    need(fc_path, "Copy forecasts_model.csv from the Colab export into data\\processed.")
    models = {}
    for d in DISEASES:
        p = os.path.join(ART, f"model_{d}.json")
        need(p, f"Copy model_{d}.json from the Colab export into ml\\artifacts.")
        with open(p) as fh:
            models[d] = json.load(fh)
    with open(fc_path, newline="") as fh:
        fc_rows = list(csv.DictReader(fh))

    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM districts")
    ids = {r["name"]: r["id"] for r in cur.fetchall()}
    unknown = {r["district"] for r in fc_rows} - set(ids)
    if unknown:
        raise SystemExit(f"District names in forecasts_model.csv not in the database: {sorted(unknown)}")

    for d in DISEASES:
        m = models[d]
        rep = m["metrics"]

        # remove earlier loads of these two models (keeps re-runs clean)
        cur.execute("SELECT id FROM model_runs WHERE disease=%s AND model_name IN ('NegBinomial','Logistic')", (d,))
        old = [r["id"] for r in cur.fetchall()]
        if old:
            fmt = ",".join(["%s"] * len(old))
            cur.execute(f"DELETE FROM forecasts WHERE model_run_id IN ({fmt})", old)
            cur.execute(f"UPDATE prediction_history SET model_run_id=NULL WHERE model_run_id IN ({fmt})", old)
            cur.execute(f"DELETE FROM model_runs WHERE id IN ({fmt})", old)

        cur.execute("SELECT MIN(week_start) AS a, MAX(week_start) AS b FROM cases_weekly WHERE disease=%s", (d,))
        span = cur.fetchone()
        trained = date.fromisoformat(m["trained_through"])
        reg = rep["regression"]["NegBinomial"]
        clf = rep["classifier"]["Logistic"]

        cur.execute("UPDATE model_runs SET is_active=0 WHERE disease=%s", (d,))
        cur.execute(
            "INSERT INTO model_runs (disease, model_name, purpose, train_from, train_to, test_from, test_to,"
            " mae, rmse, accuracy, metrics_json, is_active) VALUES (%s,'NegBinomial','forecast',%s,%s,%s,%s,%s,%s,%s,%s,1)",
            (d, span["a"], trained, trained + timedelta(days=1), span["b"],
             round(reg["MAE"], 3), round(reg["RMSE"], 3), round(clf["accuracy"], 4), json.dumps(rep)))
        run_id = cur.lastrowid
        cur.execute(
            "INSERT INTO model_runs (disease, model_name, purpose, train_from, train_to, test_from, test_to,"
            " accuracy, metrics_json, is_active) VALUES (%s,'Logistic','classifier',%s,%s,%s,%s,%s,%s,1)",
            (d, span["a"], trained, trained + timedelta(days=1), span["b"],
             round(clf["accuracy"], 4), json.dumps(rep["classifier"])))

        cut = m.get("high_cutoff")
        rows = [(ids[r["district"]], d, int(r["year"]), int(r["epi_week"]), r["week_start"],
                 float(r["predicted_cases"]),
                 level_of(float(r["prob_low"]), float(r["prob_med"]), float(r["prob_high"]), cut),
                 float(r["prob_low"]), float(r["prob_med"]), float(r["prob_high"]), run_id)
                for r in fc_rows if r["disease"] == d]
        cur.executemany(
            "INSERT INTO forecasts (district_id, disease, year, epi_week, week_start, predicted_cases,"
            " risk_level, prob_low, prob_med, prob_high, model_run_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            rows)

        # training-only thresholds from the model export
        n_thr = 0
        for name, (med, high) in m["thresholds"].items():
            cur.execute(
                "INSERT INTO risk_thresholds (district_id, disease, medium_min, high_min) VALUES (%s,%s,%s,%s)"
                " ON DUPLICATE KEY UPDATE medium_min=VALUES(medium_min), high_min=VALUES(high_min)",
                (ids[name], d, int(med), int(high)))
            n_thr += 1

        nxt = max(r[4] for r in rows)
        nxt_rows = [r for r in rows if r[4] == nxt]
        print(f"{d}: run {run_id} | cutoff {cut} | {len(rows)} forecasts | {n_thr} thresholds | "
              f"test MAE {reg['MAE']:.2f}, classifier accuracy {clf['accuracy']:.1%} | "
              f"next week {nxt}: {sum(r[6]=='high' for r in nxt_rows)} high, "
              f"{sum(r[6]=='med' for r in nxt_rows)} medium")

    conn.commit()
    conn.close()


if __name__ == "__main__":
    main()