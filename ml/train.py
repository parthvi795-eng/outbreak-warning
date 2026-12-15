"""Retrain the dengue and malaria models from MySQL and write the export to --out.
Exit codes: 0 ok, 2 bad data, 3 libraries missing, 4 sanity check failed."""
import argparse, json, math, os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "pipeline")]


def say(pct, msg):
    print(f"##PROGRESS {int(pct)} {msg}", flush=True)


try:
    import numpy as np
    import pandas as pd
    import statsmodels.api as sm
    from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score,
                                 mean_absolute_error, mean_squared_error)
except (ImportError, OSError) as e:
    print(f"MISSING_LIBRARY: {e}", flush=True)
    sys.exit(3)

from ml.predict import predict_with

DISEASES = ("dengue", "malaria")
FEATURES = ["c1", "c2", "c3", "rain_recent", "rain_lag", "temp", "rh", "sin_w", "cos_w", "dist_level"]
CLASSES = ["low", "med", "high"]
CUTS = np.round(np.arange(0.10, 0.61, 0.025), 3)
EARLY = pd.Timestamp("1900-01-01")
MIN_ROWS = {"train": 1000, "validation": 300, "test": 150}


class DataError(Exception):
    pass


def load_frames():
    from common import connect
    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT c.week_start, c.cases, c.disease, d.name AS district "
                "FROM cases_weekly c JOIN districts d ON d.id = c.district_id")
    cases = pd.DataFrame(cur.fetchall())
    cur.execute("SELECT w.week_start, w.rainfall_mm, w.temp_avg_c, w.humidity_pct, d.name AS district "
                "FROM weather_weekly w JOIN districts d ON d.id = w.district_id")
    wx = pd.DataFrame(cur.fetchall())
    conn.close()
    if cases.empty or wx.empty:
        raise DataError("MySQL has no case or weather rows. Run pipeline scripts 01 to 04 first.")
    cases["week_start"] = pd.to_datetime(cases["week_start"])
    cases["cases"] = cases["cases"].map(float)
    wx["week_start"] = pd.to_datetime(wx["week_start"])
    for c in ("rainfall_mm", "temp_avg_c", "humidity_pct"):
        wx[c] = wx[c].map(lambda v: float(v) if v is not None else np.nan)
    return cases, wx


def build(cases, wx, disease):
    c = cases[cases.disease == disease][["district", "week_start", "cases"]]
    df = wx[["district", "week_start", "rainfall_mm", "temp_avg_c", "humidity_pct"]].merge(
        c, on=["district", "week_start"], how="left")
    last = c.week_start.max()                 # last week that has case counts, not last weather week
    df = df[df.week_start <= last]
    fut = pd.DataFrame({"district": df.district.unique(), "week_start": last + pd.Timedelta(days=7)})
    df = pd.concat([df, fut], ignore_index=True).sort_values(["district", "week_start"]).reset_index(drop=True)
    g = df.groupby("district")
    for k in (1, 2, 3):
        df[f"c{k}"] = np.log1p(g["cases"].shift(k))
    df["rain_recent"] = np.log1p(g["rainfall_mm"].transform(lambda s: s.shift(1).rolling(3).mean()))
    df["rain_lag"] = np.log1p(g["rainfall_mm"].transform(lambda s: s.shift(4).rolling(5).mean()))
    df["temp"] = g["temp_avg_c"].shift(1)
    df["rh"] = g["humidity_pct"].shift(1)
    wk = df.week_start.dt.isocalendar().week.astype(int)
    df["sin_w"] = np.sin(2 * np.pi * wk / 52)
    df["cos_w"] = np.cos(2 * np.pi * wk / 52)
    df["is_future"] = df.week_start > last
    return df


def prepare(df, train_end):
    df = df.copy()
    tr = df[(df.week_start <= train_end) & df.cases.notna()]
    df["dist_level"] = np.log1p(df.district.map(tr.groupby("district")["cases"].mean()))
    q = tr.groupby("district")["cases"].quantile([0.7, 0.9]).unstack()
    med = np.maximum(1, q[0.7].round())
    high = np.maximum(med + 1, q[0.9].round())
    df["med_min"] = df.district.map(med)
    df["high_min"] = df.district.map(high)
    df["level"] = np.where(df.cases >= df.high_min, 2, np.where(df.cases >= df.med_min, 1, 0))
    df.loc[df.cases.isna(), "level"] = np.nan
    return df


def split(df, a, b):
    m = (df.week_start > pd.Timestamp(a)) & (df.week_start <= pd.Timestamp(b)) & df.cases.notna()
    return df[m].dropna(subset=FEATURES)


def scale(d, mu, sd):
    return (d[FEATURES] - mu) / sd


def fit_nb(d):
    mu, sd = d[FEATURES].mean(), d[FEATURES].std().replace(0, 1)
    X = sm.add_constant(scale(d, mu, sd), has_constant="add")
    y = d["cases"].astype(float)
    pois = sm.GLM(y, X, family=sm.families.Poisson()).fit()
    m = pois.mu
    alpha = max(1e-3, float((((y - m) ** 2 - y).sum()) / (m ** 2).sum()))
    nb = sm.GLM(y, X, family=sm.families.NegativeBinomial(alpha=alpha)).fit()
    return {"mu": mu, "sd": sd, "beta": nb.params, "alpha": alpha}


def pred_nb(M, d):
    X = sm.add_constant(scale(d, M["mu"], M["sd"]), has_constant="add")
    return np.exp(np.clip(X.values @ M["beta"].values, -10, 12))


def metrics_reg(y, p):
    return {"MAE": float(mean_absolute_error(y, p)), "RMSE": float(mean_squared_error(y, p) ** 0.5)}


def metrics_clf(y, pred):
    cm = confusion_matrix(y, pred, labels=[0, 1, 2])
    return {"accuracy": float(accuracy_score(y, pred)),
            "macro_F1": float(f1_score(y, pred, average="macro")),
            "high_recall": float(cm[2, 2] / max(cm[2].sum(), 1)),
            "confusion": cm.tolist()}


def rule_level(p, d):
    return np.where(p >= d.high_min, 2, np.where(p >= d.med_min, 1, 0))


def decide(P, cut):
    P = np.asarray(P)
    if cut is None:
        return P.argmax(1)
    lvl = np.where(P[:, 1] > P[:, 0], 1, 0)
    lvl[P[:, 2] >= cut] = 2
    return lvl


def f2_high(y, pred):
    tp = int(((pred == 2) & (y == 2)).sum())
    fp = int(((pred == 2) & (y != 2)).sum())
    fn = int(((pred != 2) & (y == 2)).sum())
    if tp == 0:
        return 0.0
    p, r = tp / (tp + fp), tp / (tp + fn)
    return 5 * p * r / (4 * p + r)

def compare(incumbent, base, te, yte, new_reg, new_clf, new_cut, val_end):
    """Score the live model on the same test rows as the candidate."""
    out = {"test_rows": int(len(te)), "status": "scored", "leak": False, "note": "", "incumbent": None,
           "candidate": {"MAE": new_reg["MAE"], "RMSE": new_reg["RMSE"], "accuracy": new_clf["accuracy"],
                         "macro_F1": new_clf["macro_F1"], "high_recall": new_clf["high_recall"],
                         "cutoff": new_cut}}
    if not incumbent:
        out.update(status="no_incumbent", note="There is no live model to compare with.")
        return out
    if incumbent.get("features") != FEATURES:
        out.update(status="incompatible", note="The live model uses different features, so it cannot be scored on the new test weeks.")
        return out
    old_end = pd.Timestamp(incumbent.get("train_end") or "2024-12-31")
    dl = prepare(base, old_end).groupby("district")["dist_level"].first()
    X = te[FEATURES].copy()
    X["dist_level"] = te.district.map(dl).values
    if X.isna().any().any():
        out.update(status="incompatible", note="The live model's district levels do not cover every district.")
        return out
    preds, lv = [], []
    for rec in X.to_dict("records"):
        o = predict_with(incumbent, rec)
        preds.append(o["cases"])
        lv.append(CLASSES.index(o["level"]))
    r, c = metrics_reg(te.cases, np.array(preds)), metrics_clf(yte, np.array(lv))
    out["incumbent"] = {"MAE": r["MAE"], "RMSE": r["RMSE"], "accuracy": c["accuracy"], "macro_F1": c["macro_F1"],
                        "high_recall": c["high_recall"], "cutoff": incumbent.get("high_cutoff"),
                        "trained_through": incumbent.get("trained_through")}
    tt = incumbent.get("trained_through")
    if tt and pd.Timestamp(tt) > val_end:
        out["leak"] = True
        out["note"] = "The live model was trained on some of these test weeks, so it has an unfair advantage."
    return out




def train_disease(disease, cases, wx, train_end, val_end, quick, prog, incumbent=None):
    base = build(cases, wx, disease)
    df = prepare(base, train_end)
    last_known = df.loc[df.cases.notna(), "week_start"].max()
    tr, va = split(df, EARLY, train_end), split(df, train_end, val_end)
    trv, te = split(df, EARLY, val_end), split(df, val_end, last_known)
    for name, part in (("train", tr), ("validation", va), ("test", te)):
        if len(part) < MIN_ROWS[name]:
            raise DataError(f"{disease}: only {len(part)} {name} rows (need {MIN_ROWS[name]}). Adjust the dates.")
    if set(tr.level.astype(int)) != {0, 1, 2}:
        raise DataError(f"{disease}: a risk class is missing from the training years.")

    # ---- tune on validation ----
    prog(0.05, f"{disease}: fitting Negative Binomial on training years")
    M = fit_nb(tr)
    leaf, mf = 3, 0.5
    if not quick:
        best = None
        combos = [(l, f) for l in (3, 10) for f in (0.5, 1.0)]
        for i, (l, f) in enumerate(combos):
            prog(0.10 + 0.20 * i / len(combos), f"{disease}: tuning Random Forest ({i + 1}/{len(combos)})")
            rf = RandomForestRegressor(n_estimators=300, min_samples_leaf=l, max_features=f,
                                       n_jobs=-1, random_state=0).fit(tr[FEATURES], np.log1p(tr.cases))
            mae = metrics_reg(va.cases, np.expm1(rf.predict(va[FEATURES])))["MAE"]
            if best is None or mae < best[0]:
                best = (mae, l, f)
        leaf, mf = best[1], best[2]

    prog(0.35, f"{disease}: choosing logistic strength")
    Xtr, Xva = scale(tr, M["mu"], M["sd"]), scale(va, M["mu"], M["sd"])
    ytr, yva = tr.level.astype(int), va.level.astype(int).values
    bestC = None
    for C in (0.1, 1, 10):
        lr_ = LogisticRegression(C=C, max_iter=2000, class_weight="balanced").fit(Xtr, ytr)
        f1 = metrics_clf(yva, lr_.predict(Xva))["macro_F1"]
        if bestC is None or f1 > bestC[0]:
            bestC = (f1, C, lr_)
    C, lr_val = bestC[1], bestC[2]

    prog(0.45, f"{disease}: choosing the High cut-off on validation")
    if (yva == 2).sum() == 0:
        cut = None
    else:
        Pva = lr_val.predict_proba(Xva)
        sweep = [(c, f2_high(yva, decide(Pva, c))) for c in CUTS]
        cut = float(max(sweep, key=lambda t: (t[1], t[0]))[0])

    # ---- final fit on train+validation, score once on test ----
    prog(0.55, f"{disease}: refitting on train + validation")
    M2 = fit_nb(trv)
    Xtrv, Xte = scale(trv, M2["mu"], M2["sd"]), scale(te, M2["mu"], M2["sd"])
    lr = LogisticRegression(C=C, max_iter=2000, class_weight="balanced").fit(Xtrv, trv.level.astype(int))
    if list(lr.classes_) != [0, 1, 2]:
        raise DataError(f"{disease}: a risk class is missing from train + validation data.")
    p_te = pred_nb(M2, te)
    Pte = lr.predict_proba(Xte)
    yte = te.level.astype(int).values

    prog(0.65, f"{disease}: scoring on the test weeks")
    reg = {"NegBinomial": metrics_reg(te.cases, p_te)}
    if not quick:
        rf = RandomForestRegressor(n_estimators=300, min_samples_leaf=leaf, max_features=mf,
                                   n_jobs=-1, random_state=0).fit(trv[FEATURES], np.log1p(trv.cases))
        reg["RandomForest"] = metrics_reg(te.cases, np.expm1(rf.predict(te[FEATURES])))
    reg["Naive (last week)"] = metrics_reg(te.cases, np.expm1(te.c1))
    reg["3-week average"] = metrics_reg(
        te.cases, 0.5 * np.expm1(te.c1) + 0.3 * np.expm1(te.c2) + 0.2 * np.expm1(te.c3))
    clf = {"Logistic": metrics_clf(yte, decide(Pte, cut))}
    if not quick:
        rfc = RandomForestClassifier(n_estimators=300, min_samples_leaf=5, class_weight="balanced",
                                     n_jobs=-1, random_state=0).fit(trv[FEATURES], trv.level.astype(int))
        clf["RandomForest"] = metrics_clf(yte, rfc.predict(te[FEATURES]))
    clf["Rule on NB forecast"] = metrics_clf(yte, rule_level(p_te, te))
    clf["Logistic (top class)"] = metrics_clf(yte, Pte.argmax(1))
    rep = {"test_rows": int(len(te)), "regression": reg, "classifier": clf,
           "nb_alpha": float(M2["alpha"]), "logistic_C": C, "high_cutoff": cut}
    rep["comparison"] = compare(incumbent, base, te, yte, reg["NegBinomial"], clf["Logistic"], cut, val_end)

    # ---- forecasts: last 12 known weeks + next week ----
    prog(0.85, f"{disease}: writing forecasts")
    fw = df[df.week_start >= last_known - pd.Timedelta(days=77)].dropna(subset=FEATURES).copy()
    fw["pred"] = pred_nb(M2, fw)
    pr = lr.predict_proba(scale(fw, M2["mu"], M2["sd"]))
    lv = decide(pr, cut)
    iso = fw.week_start.dt.isocalendar()
    rows = []
    for k, (_, r) in enumerate(fw.iterrows()):
        rows.append([r.district, disease, int(iso.year.iloc[k]), int(iso.week.iloc[k]),
                     r.week_start.date().isoformat(), round(float(r.pred), 2), CLASSES[int(lv[k])],
                     round(float(pr[k, 0]), 4), round(float(pr[k, 1]), 4), round(float(pr[k, 2]), 4)])

    par_i = int(np.where(fw.is_future.values)[0][0])
    par = fw.iloc[par_i]
    thr = df.groupby("district")[["med_min", "high_min"]].first().astype(int)
    model = {
        "disease": disease, "features": FEATURES,
        "mean": [float(M2["mu"][f]) for f in FEATURES], "std": [float(M2["sd"][f]) for f in FEATURES],
        "nb": {"intercept": float(M2["beta"]["const"]), "coef": [float(M2["beta"][f]) for f in FEATURES],
               "alpha": float(M2["alpha"])},
        "clf": {"classes": CLASSES, "intercept": lr.intercept_.tolist(), "coef": lr.coef_.tolist()},
        "thresholds": {d: [int(a), int(b)] for d, (a, b) in thr.iterrows()},
        "trained_through": val_end.date().isoformat(), "train_end": train_end.date().isoformat(),
        "high_cutoff": cut, "metrics": rep,
        "parity": {"features": {f: float(par[f]) for f in FEATURES}, "cases": float(par.pred),
                   "probs": [float(pr[par_i, 0]), float(pr[par_i, 1]), float(pr[par_i, 2])]},
    }
    return model, rep, rows, int(df.district.nunique())


def check_model(model, n_districts):
    problems = []
    vals = (model["mean"] + model["std"] + model["nb"]["coef"] + model["clf"]["intercept"]
            + [model["nb"]["intercept"], model["nb"]["alpha"]]
            + [c for row in model["clf"]["coef"] for c in row])
    if not all(math.isfinite(v) for v in vals):
        problems.append("non-finite coefficients")
    thr = model["thresholds"]
    if len(thr) != n_districts or any(h <= m or m < 1 for m, h in thr.values()):
        problems.append("risk thresholds are incomplete or out of order")
    p = model["parity"]
    out = predict_with(model, p["features"])
    if abs(out["cases"] - p["cases"]) > 0.01 or any(
            abs(a - b) > 1e-4 for a, b in zip(out["probs"].values(), p["probs"])):
        problems.append("pure-Python prediction does not match the training run")
    reg = model["metrics"]["regression"]
    if reg["NegBinomial"]["MAE"] > 1.25 * reg["Naive (last week)"]["MAE"]:
        problems.append(f"MAE {reg['NegBinomial']['MAE']:.2f} is much worse than repeating last week "
                        f"({reg['Naive (last week)']['MAE']:.2f})")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--train-end", default="2024-12-31")
    ap.add_argument("--val-end", default="2025-12-31")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--baseline", help="folder holding the live model files to compare against")
    a = ap.parse_args()
    train_end, val_end = pd.Timestamp(a.train_end), pd.Timestamp(a.val_end)
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()

    incumbents = {}
    for d in DISEASES:
        try:
            with open(os.path.join(a.baseline or "", f"model_{d}.json")) as fh:
                incumbents[d] = json.load(fh)
        except (OSError, ValueError):
            incumbents[d] = None
    say(2, "Reading cases and weather from MySQL")
    try:
        cases, wx = load_frames()
        report, fc_rows, models = {}, [], {}
        for i, d in enumerate(DISEASES):
            lo, hi = 5 + 45 * i, 50 + 45 * i
            prog = lambda f, msg, lo=lo, hi=hi: say(lo + (hi - lo) * f, msg)
            model, rep, rows, n = train_disease(d, cases, wx, train_end, val_end, a.quick, prog, incumbents.get(d))
            models[d], report[d] = model, rep
            fc_rows += rows
    except DataError as e:
        print(f"DATA_ERROR: {e}", flush=True)
        sys.exit(2)

    say(96, "Running sanity checks")
    problems = []
    for d in DISEASES:
        problems += [f"{d}: {p}" for p in check_model(models[d], n)]
    if problems:
        for p in problems:
            print(f"REJECTED: {p}", flush=True)
        sys.exit(4)

    for d in DISEASES:
        with open(os.path.join(a.out, f"model_{d}.json"), "w") as fh:
            json.dump(models[d], fh, indent=1)
    with open(os.path.join(a.out, "metrics.json"), "w") as fh:
        json.dump(report, fh, indent=1)
    pd.DataFrame(fc_rows, columns=["district", "disease", "year", "epi_week", "week_start",
                                   "predicted_cases", "risk_level", "prob_low", "prob_med", "prob_high"]
                 ).to_csv(os.path.join(a.out, "forecasts_model.csv"), index=False)
    for d in DISEASES:
        r = report[d]
        print(f"{d}: NB MAE {r['regression']['NegBinomial']['MAE']:.2f} | cutoff {r['high_cutoff']} | "
              f"High recall {r['classifier']['Logistic']['high_recall']:.0%}", flush=True)
    for d in DISEASES:
        c = report[d]["comparison"]
        if c["incumbent"]:
            print(f"{d}: live MAE {c['incumbent']['MAE']:.2f} -> new {c['candidate']['MAE']:.2f} | "
                  f"live High recall {c['incumbent']['high_recall']:.0%} -> new {c['candidate']['high_recall']:.0%}",
                  flush=True)
        if c["note"]:
            print(f"{d}: {c['note']}", flush=True)
    with open(os.path.join(a.out, "comparison.json"), "w") as fh:   # written last: marks a complete candidate
        json.dump({d: report[d]["comparison"] for d in DISEASES}, fh, indent=1)
    for d in DISEASES:
        c = report[d]["comparison"]
        if c["incumbent"]:
            print(f"{d}: live MAE {c['incumbent']['MAE']:.2f} -> new {c['candidate']['MAE']:.2f} | "
                  f"live High recall {c['incumbent']['high_recall']:.0%} -> new {c['candidate']['high_recall']:.0%}",
                  flush=True)
        if c["note"]:
            print(f"{d}: {c['note']}", flush=True)
    with open(os.path.join(a.out, "comparison.json"), "w") as fh:   # written last: marks a complete candidate
        json.dump({d: report[d]["comparison"] for d in DISEASES}, fh, indent=1)
    say(100, f"Training finished in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()