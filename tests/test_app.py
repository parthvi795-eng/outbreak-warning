import math
import os
from datetime import date, timedelta

import pytest

from app import create_app
from app.services.risk import ValidationError, _parse, build_features
from ml import predict as mp

DISEASES = ("dengue", "malaria")
HAVE_MODELS = all(os.path.exists(os.path.join(mp.ART, f"model_{d}.json")) for d in DISEASES)
needs_models = pytest.mark.skipif(not HAVE_MODELS, reason="model JSON files are not in ml/artifacts")
@pytest.fixture(autouse=True)
def _reset_lockout():
    from app.services import trainer
    trainer._fails.clear()
    yield
    trainer._fails.clear()

GOOD = {"district": "8", "disease": "dengue", "week": "2026-12-03",
        "c1": "12", "c2": "9", "c3": "7",
        "rain_recent_mm": "35.5", "rain_lag_mm": "60", "temp": "28.4", "rh": "71"}


# ---------- input validation (no database needed) ----------

def test_parse_accepts_valid_input():
    v = _parse(GOOD)
    assert v["c1"] == 12 and v["disease"] == "dengue" and v["district"] == 8
    assert v["temp"] == 28.4


def test_parse_snaps_date_to_monday():
    assert _parse(GOOD)["monday"] == date(2026, 11, 30)   # 3 Dec 2026 is a Thursday


@pytest.mark.parametrize("key,value", [
    ("c1", "-1"), ("c1", "2.5"), ("c1", "abc"), ("c1", "1e9"), ("c2", ""),
    ("rh", "101"), ("temp", "80"),
    ("rain_recent_mm", "-0.1"), ("rain_recent_mm", "nan"), ("rain_lag_mm", "inf"),
    ("week", "not-a-date"),
])
def test_parse_rejects_bad_values(key, value):
    with pytest.raises(ValidationError) as e:
        _parse(dict(GOOD, **{key: value}))
    assert key in e.value.errors


def test_parse_rejects_bad_disease_and_district():
    with pytest.raises(ValidationError) as e:
        _parse(dict(GOOD, disease="zika", district="x"))
    assert {"disease", "district"} <= set(e.value.errors)


# ---------- feature maths ----------

def test_features_are_log_transformed():
    f = build_features(_parse(GOOD), dist_level=1.5)
    assert f["c1"] == pytest.approx(math.log1p(12))
    assert f["c3"] == pytest.approx(math.log1p(7))
    assert f["rain_recent"] == pytest.approx(math.log1p(35.5))
    assert f["temp"] == 28.4 and f["rh"] == 71 and f["dist_level"] == 1.5


def test_season_terms_at_known_weeks():
    v = dict(_parse(GOOD))
    v["monday"] = date.fromisocalendar(2026, 13, 1)
    f = build_features(v, 0)
    assert f["sin_w"] == pytest.approx(1.0) and f["cos_w"] == pytest.approx(0.0, abs=1e-9)
    v["monday"] = date.fromisocalendar(2026, 26, 1)
    f = build_features(v, 0)
    assert f["sin_w"] == pytest.approx(0.0, abs=1e-9) and f["cos_w"] == pytest.approx(-1.0)


# ---------- exported models ----------

@needs_models
@pytest.mark.parametrize("disease", DISEASES)
def test_feature_names_match_the_model_export(disease):
    model = mp.load(disease)
    ours = set(build_features(_parse(GOOD), 1.0))
    assert set(model["features"]) == ours, "Flask builds different features than Colab trained on"


@needs_models
@pytest.mark.parametrize("disease", DISEASES)
def test_predict_matches_colab(disease):
    p = mp.load(disease)["parity"]
    out = mp.predict(disease, p["features"])
    assert out["cases"] == pytest.approx(p["cases"], abs=0.01)
    for got, want in zip(out["probs"].values(), p["probs"]):
        assert got == pytest.approx(want, abs=1e-4)


@needs_models
@pytest.mark.parametrize("disease", DISEASES)
def test_prediction_is_well_formed(disease):
    out = mp.predict(disease, mp.load(disease)["parity"]["features"])
    assert out["cases"] > 0 and math.isfinite(out["cases"])
    assert sum(out["probs"].values()) == pytest.approx(1.0)
    assert out["level"] in ("low", "med", "high")


@needs_models
@pytest.mark.parametrize("disease", DISEASES)
def test_high_cutoff_flags_high(disease):
    cut = mp.load(disease).get("high_cutoff")
    assert cut is not None and 0 < cut < 1
    assert mp.level_of([0.5, 0.2, cut + 0.01], cut) == 2
    assert mp.level_of([0.6, 0.3, cut - 0.01], cut) == 0


@needs_models
@pytest.mark.parametrize("disease", DISEASES)
def test_extreme_inputs_stay_finite(disease):
    feats = dict(mp.load(disease)["parity"]["features"], c1=50.0, c2=50.0, rain_recent=20.0, temp=500.0)
    out = mp.predict(disease, feats)
    assert math.isfinite(out["cases"]) and math.isfinite(sum(out["probs"].values()))


@needs_models
@pytest.mark.parametrize("disease", DISEASES)
def test_thresholds_are_ordered(disease):
    thr = mp.load(disease)["thresholds"]
    assert len(thr) == 33
    assert all(m >= 1 and h > m for m, h in thr.values())


# ---------- web app ----------

@pytest.fixture()
def client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.get_json() == {"status": "ok"}


def test_unknown_page_gets_styled_404(client):
    r = client.get("/no-such-page")
    assert r.status_code == 404 and b"Page not found" in r.data


def test_unknown_api_path_gets_json_404(client):
    r = client.get("/api/no-such-route")
    assert r.status_code == 404 and r.get_json()["error"] == "Page not found"


def test_predict_rejects_empty_payload(client):
    r = client.post("/api/predict", json={})
    assert r.status_code == 400
    assert {"c1", "district", "disease"} <= set(r.get_json()["fields"])


def test_predict_rejects_wrong_method(client):
    assert client.get("/api/predict").status_code == 405


def test_about_page_renders(client):
    r = client.get("/about")
    assert r.status_code == 200 and b"ABOUT THIS SYSTEM" in r.data

def test_admin_flag_endpoint(client):
    assert "enabled" in client.get("/api/admin/enabled").get_json()


def test_training_page_renders(client):
    r = client.get("/admin/train")
    assert r.status_code == 200 and b"model training" in r.data.lower()


def test_admin_token_flow():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    assert c.post("/api/admin/verify", headers={"X-Admin-Token": "wrong-token-value"}).status_code == 401
    assert c.post("/api/admin/verify", headers={"X-Admin-Token": "x" * 32}).status_code == 200


def test_admin_disabled_without_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="")
    assert app.test_client().post("/api/admin/verify").status_code == 503    

from app.services.casedata import UploadError, parse_text

NAMES = ["Ahmedabad", "Surat", "Kutch"]
CSV = ("district,disease,year,epi_week,cases,source\n"
       "Ahmedabad,dengue,2026,10,12,IDSP\n"
       "kachchh,Dengue,2026,10,3,IDSP\n"
       "Nowhere,dengue,2026,10,3,IDSP\n"
       "Surat,dengue,2026,10,-4,IDSP\n"
       "Surat,dengue,2026,60,4,IDSP\n"
       "Surat,malaria,2026,10,2.5,IDSP\n"
       "Ahmedabad,dengue,2026,10,15,IDSP\n"
       "Surat,dengue,2027,10,5,IDSP\n")


def test_csv_rules():
    r = parse_text(CSV, NAMES, today=date(2026, 12, 9))
    assert len(r["accepted"]) == 2
    assert r["accepted"][("Ahmedabad", "dengue", date.fromisocalendar(2026, 10, 1))][2] == 15
    assert r["unknown"] == ["Nowhere"] and r["duplicates"] == 1
    assert sum(r["dropped"].values()) == 5


def test_csv_missing_column_and_empty():
    with pytest.raises(UploadError):
        parse_text("district,disease,year\nSurat,dengue,2026\n", NAMES)
    with pytest.raises(UploadError):
        parse_text("", NAMES)


def test_data_endpoints_need_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    assert c.post("/api/admin/data/preview").status_code == 401
    assert c.get("/api/admin/data/template.csv").status_code == 200    

def test_weather_target_end_is_a_lagged_sunday():
    from app.services.weatherjob import LAG_DAYS, target_end
    for day in (date(2026, 12, 9), date(2026, 12, 6), date(2026, 12, 7), date(2026, 12, 13)):
        e = target_end(day)
        assert e.weekday() == 6
        assert 0 <= (day - timedelta(days=LAG_DAYS) - e).days <= 6


def test_weather_endpoints_need_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    assert c.get("/api/admin/weather/status").status_code == 401
    assert c.post("/api/admin/weather/refresh").status_code == 401    

def test_find_gaps():
    from app.services.quality import find_gaps
    mon = date(2026, 1, 5)
    weeks = [mon + timedelta(days=7 * i) for i in (0, 1, 4, 5, 9)]
    assert [(a, b, n) for a, b, n in find_gaps(weeks)] == [
        (mon + timedelta(days=14), mon + timedelta(days=21), 2),
        (mon + timedelta(days=42), mon + timedelta(days=56), 3)]
    assert find_gaps(weeks[:2]) == [] and find_gaps([]) == []


def test_find_spikes_matches_cleaning_rule():
    from app.services.quality import find_spikes
    mon = date(2026, 1, 5)
    pts = [(mon + timedelta(days=7 * i), c) for i, c in enumerate([5, 6, 4, 5, 7, 6, 90])]
    spikes, med = find_spikes(pts)
    assert med == 6 and [c for _, c in spikes] == [90]
    assert find_spikes([(mon, 0), (mon, 0)])[0] == []


def test_quality_endpoint_needs_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    assert app.test_client().get("/api/admin/quality").status_code == 401    

def test_restore_rejects_path_tricks():
    from app.services import versions
    for bad in ("../etc", "20261209_12290", "", None, "..\\x", "20261209_122903/../.."):
        with pytest.raises(versions.Bad):
            versions.restore(bad)


def test_backup_with_missing_files_is_not_restorable(tmp_path):
    from app.services import versions
    (tmp_path / "metrics.json").write_text("{}")
    probs = versions._problems(str(tmp_path))
    assert any("model_dengue.json" in p for p in probs)


@needs_models
def test_live_model_folder_passes_the_restore_check(tmp_path):
    import shutil
    from app.services import versions
    for f in ("model_dengue.json", "model_malaria.json", "metrics.json"):
        shutil.copy(os.path.join(mp.ART, f), tmp_path / f)
    (tmp_path / "forecasts_model.csv").write_text("x\n")
    assert versions._problems(str(tmp_path)) == []


def test_version_endpoints_need_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    assert c.get("/api/admin/models/versions").status_code == 401
    assert c.post("/api/admin/models/restore", json={"id": "20261209_122903"}).status_code == 401    

def test_lockout_after_five_wrong_tokens():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    codes = [c.post("/api/admin/verify", headers={"X-Admin-Token": "wrong"}).status_code for _ in range(6)]
    assert codes == [401, 401, 401, 401, 401, 429]
    assert c.post("/api/admin/verify", headers={"X-Admin-Token": "x" * 32}).status_code == 429

def _cmp(inc_mae, cand_mae, inc_rec=0.9, cand_rec=0.9, status="scored", leak=False):
    return {"dengue": {"status": status, "leak": leak, "note": "",
                       "candidate": {"MAE": cand_mae, "high_recall": cand_rec},
                       "incumbent": {"MAE": inc_mae, "high_recall": inc_rec} if status == "scored" else None}}


def test_verdict_rules():
    from app.services.trainer import verdict
    assert verdict(_cmp(2.57, 2.57))[0]                              # identical retrain passes
    assert verdict(_cmp(2.57, 2.60))[0]                              # within the 2% tolerance
    assert not verdict(_cmp(2.57, 2.70))[0]                          # MAE clearly worse
    assert verdict(_cmp(2.57, 2.40, 0.90, 0.88))[0]                  # recall down 2 points is allowed
    assert not verdict(_cmp(2.57, 2.40, 0.90, 0.80))[0]              # recall down 10 points is not
    assert verdict(_cmp(0, 2.5, status="no_incumbent"))[0]           # first ever model
    assert not verdict(_cmp(2.57, 2.0, leak=True))[0]                # unfair comparison is held
    assert not verdict(_cmp(0, 2.5, status="incompatible"))[0]
    assert not verdict({})[0]


def test_decide_policies():
    from app.services.trainer import decide
    worse = _cmp(2.57, 3.5)
    assert decide("auto", worse) == (False, [])
    assert decide("review", _cmp(2.57, 2.0))[0] is True
    assert decide("guarded", worse)[0] is True
    assert decide("guarded", _cmp(2.57, 2.5))[0] is False


def test_candidate_endpoints_need_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    assert c.get("/api/admin/models/candidate").status_code == 401
    assert c.post("/api/admin/models/candidate/promote").status_code == 401
    assert c.post("/api/admin/models/candidate/discard").status_code == 401

def test_cutoff_apply_validates_before_touching_anything():
    from app.services import cutoff
    for disease, cut in (("zika", 0.3), ("dengue", "abc"), ("dengue", None), ("dengue", 0.01), ("dengue", 0.95)):
        with pytest.raises(cutoff.Bad):
            cutoff.apply(disease, cut)


@needs_models
def test_model_stamp_is_stable():
    m = mp.load("dengue")
    assert mp.stamp(m) == mp.stamp(dict(m, high_cutoff=0.5))      # a cut-off change keeps the curve valid


def test_cutoff_endpoints_need_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    assert c.get("/api/admin/models/cutoff").status_code == 401
    assert c.post("/api/admin/models/cutoff/curve").status_code == 401
    assert c.post("/api/admin/models/cutoff/apply", json={"disease": "dengue", "cutoff": 0.3}).status_code == 401

def _toy_model():
    f = ["c1", "c2", "c3", "rain_recent", "rain_lag", "temp", "rh", "sin_w", "cos_w", "dist_level"]
    return {"features": f, "mean": [0.0] * 10, "std": [1.0] * 10,
            "nb": {"intercept": 0.0, "coef": [1.0] + [0.0] * 9, "alpha": 0.1},
            "clf": {"classes": ["low", "med", "high"], "intercept": [0, 0, 0], "coef": [[0.0] * 10] * 3}}


def test_outlook_chain_feeds_forecasts_forward():
    from app.services.outlook import chain
    origin = date(2026, 11, 16)
    actual = {origin - timedelta(days=7 * k): 10.0 for k in range(10)}
    clim = {w: (1.0, 28.0, 60.0) for w in range(1, 54)}
    out = chain(_toy_model(), 1.0, actual, {}, clim, origin)
    # this toy model adds one case per step: exp(log1p(prev)) = prev + 1
    assert [round(c, 6) for _, c, _, _ in out] == [11, 12, 13, 14]
    assert [t for t, *_ in out] == [origin + timedelta(days=7 * h) for h in (1, 2, 3, 4)]


def test_outlook_chain_ignores_data_after_the_origin():
    from app.services.outlook import chain
    origin = date(2026, 11, 16)
    actual = {origin - timedelta(days=7 * k): 10.0 for k in range(10)}
    actual[origin + timedelta(days=7)] = 999.0          # a future actual must not leak in
    clim = {w: (1.0, 28.0, 60.0) for w in range(1, 54)}
    out = chain(_toy_model(), 1.0, actual, {}, clim, origin)
    assert round(out[0][1], 6) == 11


def test_outlook_chain_returns_none_when_history_is_missing():
    from app.services.outlook import chain
    assert chain(_toy_model(), 1.0, {}, {}, {}, date(2026, 11, 16)) is None

def test_alert_actions_are_validated_before_the_database():
    from app.services import alerts as a
    bad = [("noop", "Asha", "x", ""), ("resolve", "Asha", "", ""), ("dismiss", "Asha", "ab", ""),
           ("assign", "Asha", "", ""), ("note", "Asha", "", ""), ("note", "A", "hello", ""),
           ("note", "Asha", "x" * 501, "")]
    for action, actor, note, who in bad:
        with pytest.raises(a.Bad):
            a.act(1, action, actor, note, who)


def test_alert_transitions_table():
    from app.services.alerts import ACTIVE, MAP
    assert MAP["acknowledge"][1] == ("open",)
    assert set(MAP["resolve"][1]) == set(ACTIVE) and set(MAP["dismiss"][1]) == set(ACTIVE)
    assert MAP["reopen"][0] == "open" and "resolved" in MAP["reopen"][1]


def test_alert_write_needs_token_and_page_renders(client):
    assert client.get("/alerts").status_code == 200
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    r = app.test_client().post("/api/admin/alerts/1/act", json={"action": "note", "actor": "Asha", "note": "hi"})
    assert r.status_code == 401

def test_notification_message_format():
    from app.services.notify import compose
    items = [{"district": "Surat", "disease": "dengue", "level": "high", "year": 2026, "week": 48,
              "cases": 98.4, "change": 12}]
    subject, body = compose(items, "http://x:5000/")
    assert "1 district at High risk" in subject and "\n" not in subject
    assert "Surat (dengue): forecast 98 cases, +12% vs last week, week 2026 W48" in body
    assert "http://x:5000/alerts" in body and "Confirm in the field" in body
    many = [dict(items[0], district=f"D{i}") for i in range(45)]
    assert "...and 5 more." in compose(many)[1]


def test_notification_settings_are_validated(monkeypatch):
    from app.services import notify
    monkeypatch.setenv("NOTIFY_EMAIL_TO", "a@b.com; bad address, c@d.org, x@y")
    assert notify._recipients() == ["a@b.com", "c@d.org"]
    monkeypatch.setenv("NOTIFY_LEVELS", "Medium, nonsense")
    assert notify._levels() == ["med"]
    monkeypatch.setenv("NOTIFY_LEVELS", "")
    assert notify._levels() == ["high"]
    assert notify._clean("Hi\r\nBcc: evil@x.com") == "Hi Bcc: evil@x.com"
    assert notify._mask_email("officer@dept.gov.in") == "o***@dept.gov.in"


def test_dispatch_does_nothing_without_channels(monkeypatch):
    from app.services import notify
    for k in ("SMTP_HOST", "SMTP_FROM", "NOTIFY_EMAIL_TO", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(k, raising=False)
    assert notify.dispatch() == {}


def test_notify_endpoints_need_token():
    app = create_app()
    app.config.update(TESTING=True, ADMIN_SECRET_TOKEN="x" * 32)
    c = app.test_client()
    assert c.get("/api/admin/notify/status").status_code == 401
    assert c.post("/api/admin/notify/test", json={"channel": "email"}).status_code == 401
    assert set(c.get("/api/admin/notify/channels").get_json()) == {"email", "telegram"}

def test_pdf_container_is_valid():
    from app.services.pdfdoc import Pdf
    p = Pdf("T")
    p.text(40, 60, "Hello (world) \\ test", 12)
    p.rect(40, 80, 100, 20, fill=(200, 0, 0))
    p.new_page()
    p.text(40, 60, "Page 2", bold=True)
    data = p.output()
    assert data.startswith(b"%PDF-1.4") and data.rstrip().endswith(b"%%EOF")
    assert b"/Count 2" in data and b"\\(world\\)" in data
    sx = int(data.rsplit(b"startxref", 1)[1].split()[0])
    assert data[sx:sx + 4] == b"xref"
    lines = data[sx:].split(b"\n")
    count = int(lines[1].split()[1])
    for i in range(1, count):                      # every xref offset must point at its object
        off = int(lines[2 + i].split()[0])
        assert data[off:].startswith(b"%d 0 obj" % i)


def test_pdf_text_helpers():
    from app.services.pdfdoc import text_width, wrap
    assert text_width("A", 10) == pytest.approx(6.67)
    assert text_width("A", 10, bold=True) > text_width("A", 10)
    maxw = text_width("gamma delta", 10) + 1
    assert wrap("alpha beta gamma delta", 10, maxw) == ["alpha beta", "gamma delta"]
    assert wrap("", 10, 50) == [""]


def _fake_section(disease, state="Critical"):
    dist = [{"id": i, "name": f"District {i}", "last": 10 + i, "fc": 20 + 5 * i,
             "level": "high" if i < 20 else "low", "alert": "open" if i < 5 else ""} for i in range(1, 34)]
    weeks = [date(2026, 5, 25) + timedelta(days=7 * i) for i in range(27)]
    return {"disease": disease, "last_week": date(2026, 11, 16), "next_week": date(2026, 11, 23),
            "last_total": 500, "fc_total": 640, "change": 28, "high": 19, "med": 0, "n": 33, "state": state,
            "districts": dist,
            "trend": {"labels": weeks, "actual": [float(100 + i * 5) for i in range(26)] + [None],
                      "forecast": [None] * 14 + [float(120 + i * 6) for i in range(13)]},
            "outlook": {"weeks": ["30 Nov", "7 Dec", "14 Dec", "21 Dec"], "totals": [650.0, 660.0, 640.0, 600.0],
                        "high": [19, 18, 15, 10], "med": [0, 2, 3, 4], "top": ["Surat"] * 4,
                        "mae": [2.5, 3.1, None, 4.0]},
            "model": {"name": "NegBinomial", "mae": 2.57, "recall": 0.97, "cutoff": 0.225, "through": "2025-12-31"},
            "synthetic": True, "alerts_ok": True}


def test_report_renders_for_both_diseases_and_handles_missing_parts():
    from app.services.report import render
    a, b = _fake_section("dengue"), _fake_section("malaria", "Stable")
    b["outlook"] = None
    b["alerts_ok"] = False
    data = render([a, b])
    assert data.startswith(b"%PDF") and data.rstrip().endswith(b"%%EOF")
    assert b"Critical" in data and b"Synthetic case data" in data
    assert b"could not be computed" in data
    assert data.count(b"/Type /Page ") >= 2


def test_report_endpoint_rejects_nothing_dangerous(client):
    r = client.get("/api/report.pdf?disease=../../etc")      # an unknown value falls back to dengue
    assert r.status_code in (200, 404, 500) and r.headers.get("Content-Type", "").startswith(("application/pdf", "application/json"))