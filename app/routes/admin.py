from functools import wraps

from flask import Blueprint, Response, current_app, jsonify, request

from app.services import casedata, cutoff, quality, trainer, versions, weatherjob
from app.services import alerts as alertsvc
from app.services import notify

admin_bp = Blueprint("admin", __name__)


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        state = trainer.auth_state(request)
        if state == "disabled":
            return jsonify(error="Training is disabled. Set ADMIN_SECRET_TOKEN (16+ characters) in .env "
                                 "and restart the server."), 503
        if state == "locked":
            return jsonify(error="Too many wrong tokens. Try again in 15 minutes."), 429
        if state == "bad":
            return jsonify(error="Invalid admin token."), 401
        return fn(*args, **kwargs)
    return wrapper


@admin_bp.route("/enabled")
def enabled():
    return jsonify(enabled=trainer.token_enabled())


@admin_bp.route("/verify", methods=["POST"])
@admin_required
def verify():
    trainer.libs_status()   # start the library check as soon as the token is accepted
    return jsonify(ok=True)


@admin_bp.route("/overview")
@admin_required
def overview():
    try:
        return jsonify(trainer.overview())
    except Exception as e:
        return jsonify(error=f"Could not read the database: {e}"), 500


@admin_bp.route("/train", methods=["POST"])
@admin_required
def train():
    if weatherjob.is_running():
        return jsonify(error="A weather refresh is in progress. Wait for it to finish."), 409
    if versions.is_busy() or cutoff.is_busy():
        return jsonify(error="A model restore or cut-off change is in progress. Wait for it to finish."), 409
    libs = trainer.libs_status()
    if libs["ok"] is False:
        return jsonify(error="Training libraries are not available here: " + libs["detail"]), 409
    if libs["ok"] is None:
        return jsonify(error="The library check is still running. Try again in a moment."), 409
    try:
        opts = trainer.validate_opts(request.get_json(silent=True) or {})
    except trainer.OptsError as e:
        return jsonify(error="Please fix the highlighted fields.", fields=e.errors), 400
    try:
        job_id = trainer.start(opts, current_app._get_current_object())
    except trainer.Busy:
        return jsonify(error="A training run is already in progress."), 409
    return jsonify(job_id=job_id), 202


@admin_bp.route("/train/status")
@admin_required
def train_status():
    try:
        since = max(0, int(request.args.get("since", 0)))
    except ValueError:
        since = 0
    return jsonify({**trainer.job_state(since), "libs": trainer.libs_status()})


@admin_bp.route("/history")
@admin_required
def history():
    return jsonify(trainer.history())


@admin_bp.route("/history/<int:job_id>")
@admin_required
def history_log(job_id):
    log = trainer.job_log(job_id)
    if log is None:
        return jsonify(error="Run not found."), 404
    return jsonify(log=log)

# ---------------- case data upload ----------------

@admin_bp.route("/data/template.csv")
def data_template():
    body = ("district,disease,year,epi_week,cases,source\n"
            "Ahmedabad,dengue,2026,40,23,IDSP\n"
            "Surat,dengue,2026,40,17,IDSP\n"
            "Ahmedabad,malaria,2026,40,4,IDSP\n")
    return Response(body, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=cases_template.csv"})


@admin_bp.route("/data/overview")
@admin_required
def data_overview():
    try:
        return jsonify(casedata.db_overview())
    except Exception as e:
        return jsonify(error=f"Could not read the database: {e}"), 500


@admin_bp.route("/data/preview", methods=["POST"])
@admin_required
def data_preview():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="Choose a CSV file first."), 400
    if not f.filename.lower().endswith((".csv", ".txt")):
        return jsonify(error="Only .csv files are accepted."), 400
    try:
        return jsonify(casedata.preview(f.read(), f.filename))
    except casedata.UploadError as e:
        return jsonify(error=str(e)), 400


@admin_bp.route("/data/commit", methods=["POST"])
@admin_required
def data_commit():
    body = request.get_json(silent=True) or {}
    if trainer.job_state()["status"] == "running":
        return jsonify(error="A training run is in progress. Wait for it to finish."), 409
    try:
        result = casedata.commit(body.get("upload_id"), body.get("mode"))
    except casedata.UploadError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=f"Could not save the data: {e}"), 500
    if body.get("retrain"):
        try:
            if trainer.libs_status()["ok"] is not True:
                raise RuntimeError("training libraries are not ready on this machine")
            d = trainer.overview()["defaults"]
            opts = trainer.validate_opts({"train_end": d["train_end"], "val_end": d["val_end"],
                                          "quick": False, "note": "after data upload"})
            result["retrain_job"] = trainer.start(opts, current_app._get_current_object())
        except trainer.OptsError as e:
            result["retrain_error"] = "The new data does not fit the training dates: " + "; ".join(e.errors.values())
        except Exception as e:
            result["retrain_error"] = f"Retraining did not start: {e}"
    return jsonify(result)

# ---------------- weather refresh ----------------

@admin_bp.route("/weather/status")
@admin_required
def weather_status():
    try:
        since = max(0, int(request.args.get("since", 0)))
    except ValueError:
        since = 0
    try:
        info = weatherjob.overview()
    except Exception as e:
        return jsonify(error=f"Could not read the database: {e}"), 500
    return jsonify({**info, "job": weatherjob.job_state(since)})


@admin_bp.route("/weather/refresh", methods=["POST"])
@admin_required
def weather_refresh():
    if trainer.job_state()["status"] == "running":
        return jsonify(error="A training run is in progress. Wait for it to finish."), 409
    try:
        weatherjob.start(current_app._get_current_object())
    except weatherjob.Busy:
        return jsonify(error="A weather refresh is already running."), 409
    return jsonify(ok=True), 202

# ---------------- data quality ----------------

@admin_bp.route("/quality")
@admin_required
def data_quality():
    try:
        return jsonify(quality.report())
    except Exception as e:
        return jsonify(error=f"Could not read the database: {e}"), 500

# ---------------- model versions ----------------

@admin_bp.route("/models/versions")
@admin_required
def models_versions():
    try:
        return jsonify(versions.list_versions())
    except Exception as e:
        return jsonify(error=f"Could not read the backups: {e}"), 500


@admin_bp.route("/models/restore", methods=["POST"])
@admin_required
def models_restore():
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(versions.restore(body.get("id")))
    except versions.Bad as e:
        return jsonify(error=str(e)), 400
    except versions.Busy:
        return jsonify(error="Training, a weather refresh or another restore is running. Wait for it to finish."), 409
    except versions.Fail as e:
        return jsonify(error=str(e)), 500
    except Exception as e:
        return jsonify(error=f"Restore failed: {e}"), 500    

# ---------------- candidate (held) models ----------------

@admin_bp.route("/models/candidate")
@admin_required
def models_candidate():
    return jsonify(trainer.candidate_info())


@admin_bp.route("/models/candidate/promote", methods=["POST"])
@admin_required
def models_candidate_promote():
    if weatherjob.is_running() or versions.is_busy():
        return jsonify(error="A weather refresh or a restore is running. Wait for it to finish."), 409
    if not trainer.candidate_info()["exists"]:
        return jsonify(error="There is no candidate to promote."), 404
    probs = versions._problems(trainer.STAGING)
    if probs:
        return jsonify(error="The candidate failed its checks: " + "; ".join(probs)), 400
    try:
        return jsonify(job_id=trainer.start_promote(current_app._get_current_object())), 202
    except trainer.Busy:
        return jsonify(error="A training run is already in progress."), 409
    except trainer.Fail as e:
        return jsonify(error=str(e)), 400


@admin_bp.route("/models/candidate/discard", methods=["POST"])
@admin_required
def models_candidate_discard():
    if trainer.job_state()["status"] == "running":
        return jsonify(error="A job is running. Wait for it to finish."), 409
    trainer.discard_candidate()
    return jsonify(ok=True)

# ---------------- High cut-off ----------------

@admin_bp.route("/models/cutoff")
@admin_required
def models_cutoff():
    return jsonify(cutoff.state())


@admin_bp.route("/models/cutoff/curve", methods=["POST"])
@admin_required
def models_cutoff_curve():
    try:
        cutoff.compute()
    except cutoff.Busy:
        return jsonify(error="Training, a restore or another change is running. Wait for it to finish."), 409
    except cutoff.Fail as e:
        return jsonify(error=str(e)), 500
    return jsonify(cutoff.state())


@admin_bp.route("/models/cutoff/apply", methods=["POST"])
@admin_required
def models_cutoff_apply():
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(cutoff.apply(body.get("disease"), body.get("cutoff")))
    except cutoff.Bad as e:
        return jsonify(error=str(e)), 400
    except cutoff.Busy:
        return jsonify(error="Training, a restore or another change is running. Wait for it to finish."), 409
    except cutoff.Fail as e:
        return jsonify(error=str(e)), 500
    except Exception as e:
        return jsonify(error=f"Could not apply the cut-off: {e}"), 500

# ---------------- alert workflow ----------------

@admin_bp.route("/alerts/<int:aid>/act", methods=["POST"])
@admin_required
def alerts_act(aid):
    b = request.get_json(silent=True) or {}
    try:
        alertsvc.act(aid, b.get("action"), b.get("actor"), b.get("note"), b.get("assignee"))
    except alertsvc.Bad as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=f"Could not save: {e}"), 500
    return jsonify(ok=True)

# ---------------- notifications ----------------

@admin_bp.route("/notify/channels")
def notify_channels():
    return jsonify(notify.channels())


@admin_bp.route("/notify/status")
@admin_required
def notify_status():
    try:
        return jsonify(notify.status())
    except Exception as e:
        return jsonify(error=f"Could not read notifications: {e}"), 500


@admin_bp.route("/notify/test", methods=["POST"])
@admin_required
def notify_test():
    ch = (request.get_json(silent=True) or {}).get("channel")
    try:
        notify.test_send(ch)
    except notify.Bad as e:
        return jsonify(error=str(e)), 400
    except notify.Busy:
        return jsonify(error="Wait 30 seconds between test messages."), 429
    return jsonify(ok=True)