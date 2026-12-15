import json
import math
from datetime import date, timedelta

from app.db import query, execute
from ml.predict import load, predict as run_model

# Colab computed dist_level and the risk thresholds from data up to this date.
TRAIN_END = "2024-12-31"
DISEASES = ("dengue", "malaria")

LABELS = {
    "c1": "Cases last week", "c2": "Cases 2 weeks ago", "c3": "Cases 3 weeks ago",
    "rain_recent": "Recent rainfall", "rain_lag": "Rainfall 4 to 8 weeks ago",
    "temp": "Temperature", "rh": "Humidity",
}


class ValidationError(Exception):
    def __init__(self, errors):
        super().__init__("validation failed")
        self.errors = errors


def _parse(payload):
    errors, v = {}, {}

    def num(key, lo, hi, integer=False):
        try:
            x = float(payload.get(key))
        except (TypeError, ValueError):
            errors[key] = "Enter a number"
            return
        if not math.isfinite(x):
            errors[key] = "Enter a valid number"
        elif not lo <= x <= hi:
            errors[key] = f"Must be between {lo} and {hi}"
        elif integer and x != int(x):
            errors[key] = "Whole number only"
        else:
            v[key] = int(x) if integer else x

    for k in ("c1", "c2", "c3"):
        num(k, 0, 100000, integer=True)
    num("rain_recent_mm", 0, 1500)
    num("rain_lag_mm", 0, 1500)
    num("temp", -5, 55)
    num("rh", 0, 100)

    disease = payload.get("disease")
    if disease not in DISEASES:
        errors["disease"] = "Choose dengue or malaria"
    v["disease"] = disease

    try:
        did = int(payload.get("district"))
    except (TypeError, ValueError):
        did = None
        errors["district"] = "Choose a district"
    v["district"] = did

    try:
        d = date.fromisoformat(str(payload.get("week")))
        v["monday"] = d - timedelta(days=d.weekday())
    except ValueError:
        errors["week"] = "Pick a valid date"

    if errors:
        raise ValidationError(errors)
    return v


def _train_end(disease):
    try:
        return load(disease).get("train_end") or TRAIN_END
    except Exception:
        return TRAIN_END


def _district_level(did, disease):
    r = query("SELECT AVG(cases) AS m FROM cases_weekly "
              "WHERE district_id=%s AND disease=%s AND week_start<=%s",
              (did, disease, _train_end(disease)))
    if not r or r[0]["m"] is None:
        raise ValidationError({"district": "No training data for this district"})
    return math.log1p(float(r[0]["m"]))

def _level(x, med, high):
    return "high" if x >= high else ("med" if x >= med else "low")


def _label(d):
    return f"{d.day} {d.strftime('%b %Y')}"


def build_features(v, dist_level):
    """The exact feature vector the model was trained on."""
    wk = v["monday"].isocalendar()[1]
    return {
        "c1": math.log1p(v["c1"]), "c2": math.log1p(v["c2"]), "c3": math.log1p(v["c3"]),
        "rain_recent": math.log1p(v["rain_recent_mm"]),
        "rain_lag": math.log1p(v["rain_lag_mm"]),
        "temp": v["temp"], "rh": v["rh"],
        "sin_w": math.sin(2 * math.pi * wk / 52), "cos_w": math.cos(2 * math.pi * wk / 52),
        "dist_level": dist_level,
    }


def score(payload):
    v = _parse(payload)
    disease = v["disease"]
    dist = query("SELECT id, name FROM districts WHERE id=%s", (v["district"],))
    if not dist:
        raise ValidationError({"district": "Unknown district"})
    dist = dist[0]

    feats = build_features(v, _district_level(dist["id"], disease))
    
    out = run_model(disease, feats)

    model = load(disease)
    warnings = []
    for name, mu, sd in zip(model["features"], model["mean"], model["std"]):
        if name in ("sin_w", "cos_w", "dist_level") or not sd:
            continue
        z = (feats[name] - mu) / sd
        if abs(z) > 4:
            warnings.append(f"{LABELS[name]} is far outside the range the model was trained on "
                            f"(z = {z:+.1f}). Treat this result with caution.")

    thr = query("SELECT medium_min, high_min FROM risk_thresholds WHERE district_id=%s AND disease=%s",
                (dist["id"], disease))
    med, high = (int(thr[0]["medium_min"]), int(thr[0]["high_min"])) if thr else (None, None)
    rule = _level(out["cases"], med, high) if med is not None else None

    run = query("SELECT id, model_name FROM model_runs WHERE disease=%s AND purpose='forecast' "
                "AND is_active=1 ORDER BY id DESC LIMIT 1", (disease,))
    run_id = run[0]["id"] if run else None
    synthetic = query("SELECT COUNT(*) AS n FROM cases_weekly WHERE disease=%s AND source='SYNTHETIC'",
                      (disease,))[0]["n"] > 0

    probs = out["probs"]
    hist_id = execute(
        "INSERT INTO prediction_history (district_id, disease, rainfall_mm, temp_avg_c, humidity_pct,"
        " last_week_cases, inputs_json, predicted_cases, risk_level, prob_low, prob_med, prob_high,"
        " model_run_id, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (dist["id"], disease, v["rain_recent_mm"], v["temp"], v["rh"], v["c1"],
         json.dumps({"week": v["monday"].isoformat(), "cases": [v["c1"], v["c2"], v["c3"]],
                     "rain_recent_mm": v["rain_recent_mm"], "rain_lag_mm": v["rain_lag_mm"],
                     "temp": v["temp"], "rh": v["rh"], "features": feats, "warnings": warnings}),
         round(out["cases"], 2), out["level"],
         round(probs["low"], 4), round(probs["med"], 4), round(probs["high"], 4),
         run_id, "form"))

    return {
        "id": hist_id, "district": dist["name"], "disease": disease,
        "week": _label(v["monday"]), "cases": round(out["cases"], 1),
        "last_week_cases": v["c1"], "level": out["level"], "probs": probs,
        "medium_min": med, "high_min": high, "rule_level": rule,
        "warnings": warnings, "synthetic": synthetic,
        "model": run[0]["model_name"] if run else "NegBinomial",
    }


def autofill(did, disease):
    """Latest values from MySQL, laid out the way the form (and the model) expects."""
    if disease not in DISEASES:
        raise ValueError("Unknown disease")
    last = query("SELECT MAX(week_start) AS w FROM cases_weekly WHERE disease=%s", (disease,))[0]["w"]
    if last is None:
        raise ValueError("No case data loaded. Run the pipeline scripts.")
    wk = lambda k: last - timedelta(days=7 * k)

    cs = {r["week_start"]: int(r["cases"]) for r in query(
        "SELECT week_start, cases FROM cases_weekly WHERE district_id=%s AND disease=%s "
        "AND week_start BETWEEN %s AND %s", (did, disease, wk(2), last))}
    wx = {r["week_start"]: r for r in query(
        "SELECT week_start, rainfall_mm, temp_avg_c, humidity_pct FROM weather_weekly "
        "WHERE district_id=%s AND week_start BETWEEN %s AND %s", (did, wk(8), last))}

    def mean_rain(offsets):
        vals = [float(wx[wk(k)]["rainfall_mm"]) for k in offsets
                if wk(k) in wx and wx[wk(k)]["rainfall_mm"] is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    now = wx.get(last)
    if any(wk(k) not in cs for k in range(3)) or now is None:
        raise ValueError("The latest weeks are incomplete for this district.")
    return {
        "week": (last + timedelta(days=7)).isoformat(),
        "c1": cs[wk(0)], "c2": cs[wk(1)], "c3": cs[wk(2)],
        "rain_recent_mm": mean_rain(range(0, 3)),
        "rain_lag_mm": mean_rain(range(3, 8)),
        "temp": round(float(now["temp_avg_c"]), 2) if now["temp_avg_c"] is not None else None,
        "rh": round(float(now["humidity_pct"]), 2) if now["humidity_pct"] is not None else None,
        "based_on": _label(last),
    }