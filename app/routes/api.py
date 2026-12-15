import csv 
import json
import io
from app.services.risk import score, autofill, ValidationError
from app.services import outlook
from app.services import report as reportsvc
from app.services import alerts as alertsvc
from datetime import date,timedelta
from flask import Blueprint, Response, jsonify, request
from app.db import query

api_bp = Blueprint("api", __name__)
DISEASES = ("dengue", "malaria")


def _pearson(xs, ys):
    n = len(xs)
    if n < 10:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sxx * syy) ** 0.5


def _label(d):
    return f"{d.day} {d.strftime('%b')}"


@api_bp.route("/health")
def health():
    return jsonify(status="ok")


@api_bp.route("/db-check")
def db_check():
    try:
        rows = query("SELECT COUNT(*) AS districts FROM districts")
        tables = query("SHOW TABLES")
        return jsonify(status="connected", districts=rows[0]["districts"], tables=len(tables))
    except Exception as e:
        return jsonify(status="error", detail=str(e)), 500


@api_bp.route("/dashboard")
def dashboard():
    disease = request.args.get("disease", "dengue")
    if disease not in DISEASES:
        disease = "dengue"

    last = query("SELECT MAX(week_start) AS w FROM cases_weekly WHERE disease=%s", (disease,))[0]["w"]
    if last is None:
        return jsonify(error="No case data loaded. Run the pipeline scripts."), 404
    nxt = last + timedelta(days=7)

    run = query("SELECT id, model_name, mae, accuracy FROM model_runs "
                "WHERE disease=%s AND purpose='forecast' AND is_active=1 ORDER BY id DESC LIMIT 1", (disease,))
    if not run:
        return jsonify(error="No forecasts found. Run pipeline/05_baseline_forecast.py"), 404
    run = run[0]

    rows = query("""
        SELECT d.id, d.name, d.short_name AS short, d.grid_row AS `row`, d.grid_col AS `col`,
               COALESCE(c.cases, 0) AS last_week, f.predicted_cases, f.risk_level
        FROM districts d
        LEFT JOIN cases_weekly c ON c.district_id=d.id AND c.disease=%s AND c.week_start=%s
        LEFT JOIN forecasts f ON f.district_id=d.id AND f.disease=%s AND f.week_start=%s AND f.model_run_id=%s
        ORDER BY d.id""", (disease, last, disease, nxt, run["id"]))

    districts = []
    for r in rows:
        districts.append({
            "id": r["id"],
            "name": r["name"], "short": r["short"], "row": r["row"], "col": r["col"],
            "last_week": int(r["last_week"]),
            "forecast": int(round(float(r["predicted_cases"] or 0))),
            "level": r["risk_level"] or "low",
        })

    last_total = sum(d["last_week"] for d in districts)
    fc_total = sum(d["forecast"] for d in districts)
    change = round((fc_total - last_total) / last_total * 100, 1) if last_total else 0

    alerts = []
    for d in sorted(districts, key=lambda x: x["forecast"], reverse=True):
        if d["level"] != "low":
            pct = round((d["forecast"] - d["last_week"]) / max(d["last_week"], 1) * 100)
            alerts.append({"name": d["name"], "level": d["level"], "forecast": d["forecast"], "change": pct})

    start = last - timedelta(days=7 * 29)
    act = {r["week_start"]: float(r["n"]) for r in query(
        "SELECT week_start, SUM(cases) AS n FROM cases_weekly WHERE disease=%s AND week_start BETWEEN %s AND %s "
        "GROUP BY week_start", (disease, start, last))}
    fcs = {r["week_start"]: float(r["n"]) for r in query(
        "SELECT week_start, SUM(predicted_cases) AS n FROM forecasts WHERE disease=%s AND model_run_id=%s "
        "AND week_start BETWEEN %s AND %s GROUP BY week_start", (disease, run["id"], start, nxt))}
    weeks = [start + timedelta(days=7 * i) for i in range(31)]
    trend = {
        "labels": [_label(w) for w in weeks],
        "actual": [round(act[w]) if w in act else None for w in weeks],
        "forecast": [round(fcs[w]) if w in fcs else None for w in weeks],
    }

    cs = {r["week_start"]: float(r["n"]) for r in query(
        "SELECT week_start, SUM(cases) AS n FROM cases_weekly WHERE disease=%s GROUP BY week_start", (disease,))}
    rn = {r["week_start"]: float(r["n"]) for r in query(
        "SELECT week_start, AVG(rainfall_mm) AS n FROM weather_weekly WHERE rainfall_mm IS NOT NULL "
        "GROUP BY week_start")}
    lag_vals = []
    for k in range(9):
        pairs = [(rn[w - timedelta(days=7 * k)], cs[w]) for w in cs if (w - timedelta(days=7 * k)) in rn]
        lag_vals.append(round(_pearson([p[0] for p in pairs], [p[1] for p in pairs]), 2))

    synthetic = query("SELECT COUNT(*) AS n FROM cases_weekly WHERE disease=%s AND source='SYNTHETIC'",
                      (disease,))[0]["n"] > 0

    return jsonify({
        "disease": disease,
        "meta": {
            "last_week": _label(last), "next_week": _label(nxt), "synthetic": synthetic,
            "model": run["model_name"], "mae": float(run["mae"] or 0),
            "accuracy": float(run["accuracy"] or 0),
        },
        "summary": {
            "last_week_cases": last_total, "forecast_cases": fc_total, "change_pct": change,
            "high": sum(d["level"] == "high" for d in districts),
            "med": sum(d["level"] == "med" for d in districts),
            "districts": len(districts),
        },
        "districts": districts, "alerts": alerts, "trend": trend,
        "lag": {"labels": [str(i) for i in range(9)], "values": lag_vals},
    })

@api_bp.route("/model-performance")
def model_performance():
    disease = request.args.get("disease", "dengue")
    if disease not in DISEASES:
        disease = "dengue"
    rows = query(
        "SELECT model_name, mae, rmse, accuracy, metrics_json, train_to, test_from, test_to "
        "FROM model_runs WHERE disease=%s AND purpose='forecast' AND is_active=1 "
        "ORDER BY id DESC LIMIT 1", (disease,))
    if not rows:
        return jsonify(error="No active model found. Run pipeline/06_load_model.py"), 404
    r = rows[0]
    detail = None
    if r["metrics_json"]:
        try:
            detail = json.loads(r["metrics_json"])
        except ValueError:
            detail = None
    return jsonify({
        "disease": disease, "model": r["model_name"],
        "trained_through": str(r["train_to"]) if r["train_to"] else None,
        "test_from": str(r["test_from"]) if r["test_from"] else None,
        "test_to": str(r["test_to"]) if r["test_to"] else None,
        "mae": float(r["mae"] or 0), "rmse": float(r["rmse"] or 0),
        "accuracy": float(r["accuracy"] or 0), "detail": detail,
    })

def _level(x, med, high):
    return "high" if x >= high else ("med" if x >= med else "low")


@api_bp.route("/districts")
def districts_list():
    return jsonify(query("SELECT id, name FROM districts ORDER BY name"))


@api_bp.route("/forecast")
def forecast_detail():
    disease = request.args.get("disease", "dengue")
    if disease not in DISEASES:
        disease = "dengue"
    try:
        did = int(request.args.get("district", ""))
    except ValueError:
        did = None
    dist = query("SELECT id, name FROM districts WHERE id=%s", (did,)) if did else []
    if not dist:
        dist = (query("SELECT id, name FROM districts WHERE name='Ahmedabad'")
                or query("SELECT id, name FROM districts ORDER BY id LIMIT 1"))
    if not dist:
        return jsonify(error="No districts found. Run sql/seed_districts.sql"), 404
    dist = dist[0]
    did = dist["id"]

    last = query("SELECT MAX(week_start) AS w FROM cases_weekly WHERE disease=%s", (disease,))[0]["w"]
    if last is None:
        return jsonify(error="No case data loaded. Run the pipeline scripts."), 404
    nxt = last + timedelta(days=7)

    run = query("SELECT id, model_name FROM model_runs WHERE disease=%s AND purpose='forecast' "
                "AND is_active=1 ORDER BY id DESC LIMIT 1", (disease,))
    if not run:
        return jsonify(error="No active model. Run pipeline/05 or 06."), 404
    run = run[0]

    thr = query("SELECT medium_min, high_min FROM risk_thresholds WHERE district_id=%s AND disease=%s",
                (did, disease))
    if not thr:
        return jsonify(error="No thresholds for this district."), 404
    med, high = int(thr[0]["medium_min"]), int(thr[0]["high_min"])

    start = last - timedelta(days=7 * 51)
    weeks = [start + timedelta(days=7 * i) for i in range(52)]

    act = {r["week_start"]: int(r["cases"]) for r in query(
        "SELECT week_start, cases FROM cases_weekly WHERE district_id=%s AND disease=%s "
        "AND week_start BETWEEN %s AND %s", (did, disease, start, last))}
    fc = {r["week_start"]: r for r in query(
        "SELECT week_start, predicted_cases, risk_level, prob_low, prob_med, prob_high FROM forecasts "
        "WHERE district_id=%s AND disease=%s AND model_run_id=%s AND week_start BETWEEN %s AND %s",
        (did, disease, run["id"], start, nxt))}

    # trend
    all_w = weeks + [nxt]
    trend = {
        "labels": [_label(w) for w in all_w],
        "actual": [act.get(w) for w in all_w],
        "forecast": [round(float(fc[w]["predicted_cases"])) if w in fc else None for w in all_w],
        "medium": med, "high": high,
    }

    # rainfall detail
    rn = {r["week_start"]: float(r["rainfall_mm"]) for r in query(
        "SELECT week_start, rainfall_mm FROM weather_weekly WHERE district_id=%s AND rainfall_mm IS NOT NULL",
        (did,))}
    cs = {r["week_start"]: float(r["cases"]) for r in query(
        "SELECT week_start, cases FROM cases_weekly WHERE district_id=%s AND disease=%s", (did, disease))}
    lag_vals = []
    for k in range(9):
        pairs = [(rn[w - timedelta(days=7 * k)], cs[w]) for w in cs if (w - timedelta(days=7 * k)) in rn]
        lag_vals.append(round(_pearson([p[0] for p in pairs], [p[1] for p in pairs]), 2))
    peak = max(range(9), key=lambda i: lag_vals[i])
    rain = {
        "labels": [_label(w) for w in weeks],
        "rainfall": [round(rn[w], 1) if w in rn else None for w in weeks],
        "cases": [act.get(w) for w in weeks],
    }

    # backtest ledger
    table, errs = [], []
    for w in sorted(fc, reverse=True):
        f = float(fc[w]["predicted_cases"])
        a = act.get(w)
        row = {"week": _label(w), "forecast": round(f), "actual": a,
               "pred_level": fc[w]["risk_level"],
               "actual_level": _level(a, med, high) if a is not None else None,
               "error": round(f - a) if a is not None else None}
        if a is not None:
            errs.append(abs(f - a))
        table.append(row)

    nf = fc.get(nxt)
    fcast = float(nf["predicted_cases"]) if nf else None
    last_cases = act.get(last, 0)
    prob = None
    if nf and nf["prob_low"] is not None:
        prob = {"low": float(nf["prob_low"]), "med": float(nf["prob_med"]), "high": float(nf["prob_high"])}

    synthetic = query("SELECT COUNT(*) AS n FROM cases_weekly WHERE disease=%s AND source='SYNTHETIC'",
                      (disease,))[0]["n"] > 0

    return jsonify({
        "district": dist, "disease": disease,
        "meta": {"last_week": _label(last), "next_week": _label(nxt),
                 "model": run["model_name"], "synthetic": synthetic},
        "summary": {
            "last_week_cases": last_cases,
            "forecast": round(fcast) if fcast is not None else None,
            "change_pct": round((fcast - last_cases) / max(last_cases, 1) * 100, 1) if fcast is not None else None,
            "level": nf["risk_level"] if nf else None,
            "medium_min": med, "high_min": high,
            "prob": prob,
            "district_mae": round(sum(errs) / len(errs), 2) if errs else None,
            "backtest_weeks": len(errs),
        },
        "trend": trend, "rain": rain,
        "lag": {"labels": [str(i) for i in range(9)], "values": lag_vals, "peak": peak},
        "table": table,
    })

@api_bp.route("/autofill")
def autofill_route():
    disease = request.args.get("disease", "dengue")
    try:
        did = int(request.args.get("district", ""))
    except ValueError:
        return jsonify(error="Choose a district first."), 400
    try:
        return jsonify(autofill(did, disease))
    except ValueError as e:
        return jsonify(error=str(e)), 404


@api_bp.route("/predict", methods=["POST"])
def predict_route():
    payload = request.get_json(silent=True) or {}
    try:
        return jsonify(score(payload))
    except ValidationError as e:
        return jsonify(error="Please fix the highlighted fields.", fields=e.errors), 400
    except FileNotFoundError:
        return jsonify(error="Model files not found in ml/artifacts. Copy model_dengue.json and "
                             "model_malaria.json from the Colab export."), 503
    except Exception as e:
        return jsonify(error=f"Prediction failed: {e}"), 500

  

PER_PAGE = 15
LEVELS = ("low", "med", "high")
def _history_filters(args):
    """Build a WHERE clause from fixed fragments; every value goes in as a parameter."""
    where, params = [], []
    try:
        where.append("h.district_id=%s")
        params.append(int(args.get("district", "")))
    except ValueError:
        where.pop()
    if args.get("disease") in DISEASES:
        where.append("h.disease=%s")
        params.append(args["disease"])
    if args.get("level") in LEVELS:
        where.append("h.risk_level=%s")
        params.append(args["level"])
    try:
        a = date.fromisoformat(args.get("from", ""))
        where.append("h.created_at >= %s")
        params.append(a)
    except ValueError:
        pass
    try:
        b = date.fromisoformat(args.get("to", ""))
        where.append("h.created_at < %s")
        params.append(b + timedelta(days=1))
    except ValueError:
        pass
    return (" WHERE " + " AND ".join(where)) if where else "", params


def _parse_inputs(raw):
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {}


@api_bp.route("/history")
def history_list():
    where, params = _history_filters(request.args)
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1

    counts = query(f"SELECT h.risk_level AS lv, COUNT(*) AS n FROM prediction_history h{where} "
                   "GROUP BY h.risk_level", params)
    by = {r["lv"]: int(r["n"]) for r in counts}
    total = sum(by.values())
    pages = max(1, -(-total // PER_PAGE))
    page = min(page, pages)

    rows = query(f"""
        SELECT h.id, h.created_at, d.name AS district, h.disease, h.last_week_cases,
               h.predicted_cases, h.risk_level, h.prob_low, h.prob_med, h.prob_high
        FROM prediction_history h JOIN districts d ON d.id = h.district_id
        {where} ORDER BY h.id DESC LIMIT %s OFFSET %s""",
        params + [PER_PAGE, (page - 1) * PER_PAGE])

    items = [{
        "id": r["id"], "when": r["created_at"].strftime("%d %b %Y, %H:%M"),
        "district": r["district"], "disease": r["disease"],
        "last_week": r["last_week_cases"],
        "cases": round(float(r["predicted_cases"]), 1), "level": r["risk_level"],
        "probs": {"low": float(r["prob_low"] or 0), "med": float(r["prob_med"] or 0),
                  "high": float(r["prob_high"] or 0)},
    } for r in rows]

    return jsonify({
        "items": items, "total": total, "page": page, "pages": pages, "per_page": PER_PAGE,
        "counts": {k: by.get(k, 0) for k in LEVELS},
    })


@api_bp.route("/history/<int:hid>")
def history_detail(hid):
    rows = query("""
        SELECT h.*, d.name AS district, m.model_name
        FROM prediction_history h
        JOIN districts d ON d.id = h.district_id
        LEFT JOIN model_runs m ON m.id = h.model_run_id
        WHERE h.id=%s""", (hid,))
    if not rows:
        return jsonify(error="Record not found."), 404
    r = rows[0]
    thr = query("SELECT medium_min, high_min FROM risk_thresholds WHERE district_id=%s AND disease=%s",
                (r["district_id"], r["disease"]))
    return jsonify({
        "id": r["id"], "when": r["created_at"].strftime("%d %b %Y, %H:%M"),
        "district_id": r["district_id"], "district": r["district"], "disease": r["disease"],
        "model": r["model_name"], "note": r["note"],
        "cases": round(float(r["predicted_cases"]), 1), "level": r["risk_level"],
        "probs": {"low": float(r["prob_low"] or 0), "med": float(r["prob_med"] or 0),
                  "high": float(r["prob_high"] or 0)},
        "inputs": _parse_inputs(r["inputs_json"]),
        "thresholds": ({"medium_min": int(thr[0]["medium_min"]), "high_min": int(thr[0]["high_min"])}
                       if thr else None),
    })


@api_bp.route("/history/export.csv")
def history_export():
    where, params = _history_filters(request.args)
    rows = query(f"""
        SELECT h.id, h.created_at, d.name AS district, h.disease, h.inputs_json,
               h.predicted_cases, h.risk_level, h.prob_low, h.prob_med, h.prob_high, m.model_name
        FROM prediction_history h
        JOIN districts d ON d.id = h.district_id
        LEFT JOIN model_runs m ON m.id = h.model_run_id
        {where} ORDER BY h.id DESC LIMIT 50000""", params)

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "saved_at", "district", "disease", "forecast_week", "cases_last_week",
                "cases_2_weeks_ago", "cases_3_weeks_ago", "rainfall_last_3wk_mm",
                "rainfall_4_to_8wk_mm", "temp_c", "humidity_pct", "predicted_cases",
                "risk_level", "prob_low", "prob_med", "prob_high", "model"])
    for r in rows:
        i = _parse_inputs(r["inputs_json"])
        c = (i.get("cases") or []) + [None] * 3
        w.writerow([r["id"], r["created_at"].strftime("%Y-%m-%d %H:%M:%S"), r["district"], r["disease"],
                    i.get("week"), c[0], c[1], c[2], i.get("rain_recent_mm"), i.get("rain_lag_mm"),
                    i.get("temp"), i.get("rh"), float(r["predicted_cases"]), r["risk_level"],
                    r["prob_low"], r["prob_med"], r["prob_high"], r["model_name"]])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=assessment_history.csv"})

@api_bp.route("/outlook")
def outlook_route():
    disease = request.args.get("disease", "dengue")
    if disease not in DISEASES:
        disease = "dengue"
    try:
        return jsonify(outlook.get(disease))
    except FileNotFoundError:
        return jsonify(error="Model files not found in ml/artifacts."), 503
    except ValueError as e:
        return jsonify(error=str(e)), 404
    except Exception as e:
        return jsonify(error=f"Could not build the outlook: {e}"), 500

@api_bp.route("/alerts")
def alerts_list():
    try:
        return jsonify(alertsvc.listing(request.args))
    except Exception as e:
        return jsonify(error=f"Could not read alerts: {e}"), 500


@api_bp.route("/alerts/<int:aid>")
def alerts_detail(aid):
    try:
        d = alertsvc.detail(aid)
    except Exception as e:
        return jsonify(error=f"Could not read the alert: {e}"), 500
    if d is None:
        return jsonify(error="Alert not found."), 404
    return jsonify(d)

@api_bp.route("/report.pdf")
def report_pdf():
    d = request.args.get("disease", "both")
    diseases = list(DISEASES) if d == "both" else [d if d in DISEASES else "dengue"]
    try:
        data, name = reportsvc.build(diseases)
    except ValueError as e:
        return jsonify(error=str(e)), 404
    except Exception as e:
        return jsonify(error=f"Could not build the report: {e}"), 500
    return Response(data, mimetype="application/pdf",
             headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})