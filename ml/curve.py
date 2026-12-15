"""Score the live models on their own test weeks at many High cut-offs.
Exit codes: 0 ok, 2 bad data, 3 libraries missing."""
import argparse, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "pipeline")]
ART = os.path.join(ROOT, "ml", "artifacts")

from ml import train as T          # exits with code 3 if the libraries are missing
from ml.predict import predict_with, stamp
import numpy as np
import pandas as pd

GRID = [round(float(c), 3) for c in np.arange(0.05, 0.8001, 0.025)]


def point(y, P, cut):
    pred = T.decide(P, cut)
    mt = T.metrics_clf(y, pred)
    tp = int(((pred == 2) & (y == 2)).sum())
    fp = int(((pred == 2) & (y != 2)).sum())
    fn = int(((pred != 2) & (y == 2)).sum())
    flagged = tp + fp
    return {"cut": cut, "flagged": flagged, "tp": tp, "fp": fp, "fn": fn,
            "recall": tp / (tp + fn) if tp + fn else 0.0,
            "precision": tp / flagged if flagged else None,
            "accuracy": mt["accuracy"], "macro_F1": mt["macro_F1"], "confusion": mt["confusion"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        cases, wx = T.load_frames()
    except T.DataError as e:
        print(f"DATA_ERROR: {e}", flush=True)
        sys.exit(2)
    out = {}
    for d in T.DISEASES:
        with open(os.path.join(ART, f"model_{d}.json")) as fh:
            m = json.load(fh)
        if m.get("features") != T.FEATURES:
            out[d] = {"error": "The live model uses different features, so it cannot be scored here."}
            continue
        train_end = pd.Timestamp(m.get("train_end") or "2024-12-31")
        val_end = pd.Timestamp(m["trained_through"])
        df = T.prepare(T.build(cases, wx, d), train_end)
        last = df.loc[df.cases.notna(), "week_start"].max()
        te = T.split(df, val_end, last)
        if len(te) < 150:
            out[d] = {"error": f"Only {len(te)} test rows after {val_end.date()}. Add newer cases first."}
            continue
        recs = te[T.FEATURES].to_dict("records")
        P = np.array([[predict_with(m, r)["probs"][c] for c in T.CLASSES] for r in recs])
        y = te.level.astype(int).values
        out[d] = {"stamp": stamp(m), "trained_through": str(val_end.date()),
                  "from": str(te.week_start.min().date()), "to": str(te.week_start.max().date()),
                  "test_rows": int(len(te)), "high_weeks": int((y == 2).sum()),
                  "top_class": point(y, P, None), "points": [point(y, P, c) for c in GRID]}
        print(f"{d}: {len(te)} test rows, {int((y == 2).sum())} High weeks", flush=True)
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=1)


if __name__ == "__main__":
    main()