import json
import os

from flask import current_app

from app.db import query

DISEASES = ("dengue", "malaria")
CLASS_NAMES = ["Low", "Medium", "High"]


def _read(name):
    path = os.path.join(current_app.config["MODEL_DIR"], name)
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _cm_cells(cm):
    rows = []
    for i, row in enumerate(cm):
        tot = sum(row) or 1
        cells = []
        for j, v in enumerate(row):
            a = 0.12 + 0.78 * v / tot
            rgb = "52,211,153" if i == j else "251,90,90"
            fg = "#fff" if a > 0.55 else "#e8ecf4"
            cells.append({"v": v, "pct": round(100 * v / tot),
                          "style": f"background:rgba({rgb},{a:.2f});color:{fg}"})
        rows.append({"name": CLASS_NAMES[i], "cells": cells})
    return rows


def model_sections():
    """One dict per disease, built from the Colab export. Empty list if the export is absent."""
    report = _read("metrics.json") or {}
    out = []
    for d in DISEASES:
        model = _read(f"model_{d}.json") or {}
        rep = report.get(d) or model.get("metrics")
        if not rep:
            continue
        reg = sorted(rep["regression"].items(), key=lambda kv: kv[1]["MAE"])
        clf = list(rep["classifier"].items())
        logi = rep["classifier"].get("Logistic", {})
        cm = logi.get("confusion")
        nb = rep["regression"].get("NegBinomial", {})
        naive = rep["regression"].get("Naive (last week)", {})
        out.append({
            "disease": d, "test_rows": rep.get("test_rows") or 0,
            "reg": reg, "clf": clf, "cm": _cm_cells(cm) if cm else None,
            "alpha": rep.get("nb_alpha") or 0, "C": rep.get("logistic_C"),
            "trained_through": model.get("trained_through"),
            "n_features": len(model.get("features", [])),
            "best": reg[0][0], "best_mae": reg[0][1]["MAE"],
            "nb_mae": nb.get("MAE"), "naive_mae": naive.get("MAE"),
            "high_recall": logi.get("high_recall"),
            "accuracy": logi.get("accuracy"),
            "cutoff": model.get("high_cutoff"),
        })
    return out


def data_facts():
    """What is actually in the database right now (None if it cannot be read)."""
    try:
        c = query("SELECT MIN(week_start) AS a, MAX(week_start) AS b, COUNT(*) AS n, "
                  "SUM(source='SYNTHETIC') AS s FROM cases_weekly")[0]
        w = query("SELECT MIN(week_start) AS a, MAX(week_start) AS b, COUNT(*) AS n "
                  "FROM weather_weekly")[0]
        h = query("SELECT COUNT(*) AS n FROM prediction_history")[0]
    except Exception:
        return None
    if not c["n"]:
        return None
    return {
        "case_rows": int(c["n"]), "case_from": c["a"], "case_to": c["b"],
        "synthetic": int(c["s"] or 0) > 0,
        "weather_rows": int(w["n"]), "weather_from": w["a"], "weather_to": w["b"],
        "assessments": int(h["n"]),
    }