import hmac
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta

from flask import current_app

from app.db import execute, query
from ml import predict as mp

DISEASES = ("dengue", "malaria")
FILES = ("model_dengue.json", "model_malaria.json", "metrics.json")
MAX_SECONDS = 45 * 60

KEEP_BACKUPS = 10
STAGING = os.path.join(mp.ART, "_STAGING")
MAE_TOL, RECALL_TOL = 0.02, 0.03
POLICIES = ("GUARDED", "REVIEW", "AUTO")
LOCK_AFTER, LOCK_SECONDS = 5, 15 * 60

_state_lock = threading.Lock()
_JOB = {"id": None, "status": "idle", "pct": 0, "msg": "", "lines": [], "started": None, "finished": None}
_fails = {}
_libs = {"ok": None, "detail": "", "checked": 0.0, "running": False}
_ready = False


class OptsError(Exception):
    def __init__(self, errors):
        super().__init__("invalid options")
        self.errors = errors


class Busy(Exception):
    pass


class Fail(Exception):
    pass


# ---------------- auth ----------------

def token_enabled():
    return len(current_app.config.get("ADMIN_SECRET_TOKEN") or "") >= 16


def auth_state(req):
    """'ok', 'bad', 'locked' or 'disabled'."""
    if not token_enabled():
        return "disabled"
    expected = current_app.config["ADMIN_SECRET_TOKEN"]
    ip, now = req.remote_addr or "?", time.time()
    n, first = _fails.get(ip, (0, now))
    if now - first >= LOCK_SECONDS:
        n, first = 0, now
    if n >= LOCK_AFTER:
        return "locked"
    given = req.headers.get("X-Admin-Token", "")
    if hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
        _fails.pop(ip, None)
        return "ok"
    _fails[ip] = (n + 1, first)
    return "bad"


# ---------------- environment checks ----------------

def _check_libs():
    code = "import numpy, pandas, statsmodels.api, sklearn"
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
        ok = r.returncode == 0
        detail = "" if ok else (r.stderr.strip().splitlines() or ["import failed"])[-1]
    except subprocess.TimeoutExpired:
        ok, detail = None, "The library check timed out. It will retry."
    _libs.update(ok=ok, detail=detail, checked=time.time(), running=False)


def libs_status():
    stale = _libs["ok"] is None or time.time() - _libs["checked"] > 900
    if stale and not _libs["running"]:
        _libs["running"] = True
        threading.Thread(target=_check_libs, daemon=True).start()
    return {"ok": _libs["ok"], "detail": _libs["detail"]}


def ensure_table():
    global _ready
    if _ready:
        return
    execute("""CREATE TABLE IF NOT EXISTS training_jobs (
        id INT AUTO_INCREMENT PRIMARY KEY,
        started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        finished_at DATETIME NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'running',
        train_end DATE NULL, val_end DATE NULL,
        quick TINYINT(1) NOT NULL DEFAULT 0,
        note VARCHAR(200) NULL,
        summary_json LONGTEXT NULL,
        log_text LONGTEXT NULL,
        KEY idx_started (started_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""", ())
    # a new server process has no running job, so any 'running' row is left over
    execute("UPDATE training_jobs SET status='interrupted', finished_at=NOW() WHERE status='running'", ())
    _ready = True


# ---------------- model info ----------------

def current_models():
    out = {}
    for d in DISEASES:
        p = os.path.join(mp.ART, f"model_{d}.json")
        try:
            with open(p) as fh:
                m = json.load(fh)
        except (OSError, ValueError):
            out[d] = None
            continue
        rep = m.get("metrics") or {}
        nb = (rep.get("regression") or {}).get("NegBinomial") or {}
        lg = (rep.get("classifier") or {}).get("Logistic") or {}
        out[d] = {"trained_through": m.get("trained_through"), "train_end": m.get("train_end"),
                  "cutoff": m.get("high_cutoff"), "mae": nb.get("MAE"), "high_recall": lg.get("high_recall"),
                  "file_time": datetime.fromtimestamp(os.path.getmtime(p)).strftime("%d %b %Y, %H:%M")}
    return out


def overview():
    span = query("SELECT MIN(week_start) AS a, MAX(week_start) AS b FROM cases_weekly")[0]
    models = current_models()
    ref = models.get("dengue") or {}
    return {"models": models,
            "defaults": {"train_end": ref.get("train_end") or "2024-12-31",
                         "val_end": ref.get("trained_through") or "2025-12-31"},
            "data": {"from": str(span["a"]) if span["a"] else None, "to": str(span["b"]) if span["b"] else None}}


def validate_opts(body):
    errors = {}
    span = query("SELECT MIN(week_start) AS a, MAX(week_start) AS b FROM cases_weekly")[0]
    if not span["a"]:
        raise OptsError({"_": "No case data is loaded."})

    def d(key):
        try:
            return date.fromisoformat(str(body.get(key)))
        except ValueError:
            errors[key] = "Pick a valid date"
            return None

    te, ve = d("train_end"), d("val_end")
    if te and ve:
        if te < span["a"] + timedelta(days=365):
            errors["train_end"] = "Need at least one year of data before this date"
        if ve < te + timedelta(days=180):
            errors["val_end"] = "Validation must run at least 6 months past the training end"
        elif ve > span["b"] - timedelta(days=56):
            errors["val_end"] = f"Leave at least 8 weeks for testing (latest data is {span['b']})"
    if errors:
        raise OptsError(errors)
    policy = body.get("policy") if body.get("policy") in POLICIES else "guarded"
    return {"train_end": te, "val_end": ve, "quick": bool(body.get("quick")), "policy": policy,
            "note": str(body.get("note") or "").strip()[:200]}


# ---------------- job state ----------------

def _set(**kw):
    with _state_lock:
        for k, v in kw.items():
            if v is not None:
                _JOB[k] = v


def _push(line):
    with _state_lock:
        _JOB["lines"].append(line)
        if len(_JOB["lines"]) > 3000:
            del _JOB["lines"][:500]


def job_state(since=0):
    with _state_lock:
        j = dict(_JOB)
        lines = j.pop("lines")
        new = lines[since:]
    end = j["finished"] or time.time()
    j["elapsed"] = int(end - j["started"]) if j["started"] else None
    j.pop("started"), j.pop("finished")
    return {**j, "lines": new, "next": since + len(new)}


def history(limit=15):
    ensure_table()
    out = []
    for r in query("SELECT id, started_at, finished_at, status, train_end, val_end, quick, note, summary_json "
                   "FROM training_jobs ORDER BY id DESC LIMIT %s", (limit,)):
        try:
            s = json.loads(r["summary_json"]) if r["summary_json"] else None
        except ValueError:
            s = None
        dur = int((r["finished_at"] - r["started_at"]).total_seconds()) if r["finished_at"] else None
        out.append({"id": r["id"], "started": r["started_at"].strftime("%d %b %Y, %H:%M"), "duration": dur,
                    "status": r["status"], "train_end": str(r["train_end"] or ""),
                    "val_end": str(r["val_end"] or ""), "quick": bool(r["quick"]),
                    "note": r["note"] or "", "summary": s})
    return out


def job_log(job_id):
    ensure_table()
    r = query("SELECT log_text FROM training_jobs WHERE id=%s", (job_id,))
    return (r[0]["log_text"] or "") if r else None


# ---------------- running a job ----------------

def start(opts, app):
    ensure_table()
    root = os.path.dirname(app.root_path)
    with _state_lock:
        if _JOB["status"] == "running":
            raise Busy()
        _JOB.update(status="running", pct=0, msg="Starting", lines=[], started=time.time(), finished=None)
    try:
        job_id = execute("INSERT INTO training_jobs (status, train_end, val_end, quick, note) "
                         "VALUES ('running', %s, %s, %s, %s)",
                         (opts["train_end"], opts["val_end"], int(opts["quick"]), opts["note"]))
    except Exception:
        _set(status="failed")
        raise
    _set(id=job_id)
    threading.Thread(target=_run, args=(app, job_id, opts, root), daemon=True).start()
    return job_id


def _child_env():
    env = {k: v for k, v in os.environ.items() if k != "ADMIN_SECRET_TOKEN"}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _stream(cmd, root, timeout):
    proc = subprocess.Popen(cmd, cwd=root, env=_child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", bufsize=1)
    killed = []
    timer = threading.Timer(timeout, lambda: (killed.append(1), proc.kill()))
    timer.start()
    try:
        for raw in proc.stdout:
            line = raw.rstrip()
            if line.startswith("##PROGRESS "):
                parts = line.split(" ", 2)
                try:
                    p = int(parts[1])
                except ValueError:
                    p = None
                msg = parts[2] if len(parts) > 2 else ""
                _set(pct=min(88, int(p * 0.88)) if p is not None else None, msg=msg)
                _push(f"[{p}%] {msg}")
            else:
                _push(line)
        proc.wait()
    finally:
        timer.cancel()
    return -99 if killed else proc.returncode


def _promote(staging, root):
    backup = os.path.join(mp.ART, "backups", datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(backup, exist_ok=True)
    csv_dst = os.path.join(root, "data", "processed", "forecasts_model.csv")
    for f in FILES:
        src = os.path.join(mp.ART, f)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(backup, f))
    if os.path.exists(csv_dst):
        shutil.copy2(csv_dst, os.path.join(backup, "forecasts_model.csv"))
    for f in FILES:
        tmp = os.path.join(mp.ART, f + ".new")
        shutil.copy2(os.path.join(staging, f), tmp)
        os.replace(tmp, os.path.join(mp.ART, f))
    tmp = csv_dst + ".new"
    shutil.copy2(os.path.join(staging, "forecasts_model.csv"), tmp)
    os.replace(tmp, csv_dst)
    root_b = os.path.join(mp.ART, "backups")
    for old in sorted(os.listdir(root_b))[:-KEEP_BACKUPS]:
        shutil.rmtree(os.path.join(root_b, old), ignore_errors=True)
    return backup


def _rollback(backup, root):
    for f in FILES:
        src = os.path.join(backup, f)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(mp.ART, f))
    src = os.path.join(backup, "forecasts_model.csv")
    if os.path.exists(src):
        shutil.copy2(src, os.path.join(root, "data", "processed", "forecasts_model.csv"))
    mp.reload()


def read_comparison(folder):
    try:
        with open(os.path.join(folder, "comparison.json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def verdict(cmp):
    """(ok, reasons). ok means the candidate is not worse than the live model."""
    if not cmp:
        return False, ["No comparison was produced."]
    ok, reasons = True, []
    for d, c in cmp.items():
        st, cand, inc = c.get("status"), c["candidate"], c.get("incumbent")
        if st == "no_incumbent":
            continue
        if st != "scored" or not inc:
            ok = False
            reasons.append(f"{d}: {c.get('note') or 'the live model could not be scored'}")
            continue
        if c.get("leak"):
            ok = False
            reasons.append(f"{d}: the live model saw some of these test weeks, so the comparison is not fair.")
            continue
        if cand["MAE"] > inc["MAE"] * (1 + MAE_TOL):
            ok = False
            reasons.append(f"{d}: MAE {cand['MAE']:.2f} is worse than the live {inc['MAE']:.2f} by more than {MAE_TOL:.0%}.")
        if cand["high_recall"] < inc["high_recall"] - RECALL_TOL:
            ok = False
            reasons.append(f"{d}: High recall {cand['high_recall']:.0%} is below the live {inc['high_recall']:.0%}.")
    return ok, reasons


def decide(policy, cmp):
    """(hold, reasons). hold=True keeps the new model as a candidate instead of installing it."""
    if policy == "auto":
        return False, []
    if policy == "review":
        return True, ["Held for review, as requested."]
    ok, why = verdict(cmp)
    return (not ok), why


def candidate_info():
    p = os.path.join(STAGING, "comparison.json")
    with _state_lock:
        running = _JOB["status"] == "running"
    cmp = {} if running or not os.path.isfile(p) else read_comparison(STAGING)
    if not cmp:
        return {"exists": False}
    ok, why = verdict(cmp)
    return {"exists": True, "comparison": cmp, "verdict": {"ok": ok, "reasons": why},
            "created": datetime.fromtimestamp(os.path.getmtime(p)).strftime("%d %b %Y, %H:%M")}


def discard_candidate():
    shutil.rmtree(STAGING, ignore_errors=True)


def _install(staging, root):
    _set(pct=90, msg="Replacing the model files")
    backup = _promote(staging, root)
    _push(f"Previous files backed up to {backup}")
    _set(pct=94, msg="Loading forecasts into MySQL")
    rc2 = _stream([sys.executable, os.path.join(root, "pipeline", "06_load_model.py")], root, 300)
    if rc2 != 0:
        _rollback(backup, root)
        raise Fail("Loading into MySQL failed, so the previous model files were restored.")
    mp.reload()
    shutil.rmtree(staging, ignore_errors=True)


def _finish(job_id, status, message, summary):
    tag = {"success": "DONE: ", "held": "HELD: "}.get(status, "ERROR: ")
    _push(tag + message)
    try:
        with _state_lock:
            log = "\n".join(_JOB["lines"])
        execute("UPDATE training_jobs SET status=%s, finished_at=NOW(), summary_json=%s, log_text=%s "
                "WHERE id=%s", (status, json.dumps(summary, default=str) if summary else None, log, job_id))
    except Exception as e:  # noqa: BLE001
        _push(f"Could not save the job record: {e}")
    _set(status=status, msg=message, pct=100 if status in ("success", "held") else None, finished=time.time())


def _run(app, job_id, opts, root):
    status, message, summary = "failed", "", None
    with app.app_context():
        try:
            shutil.rmtree(STAGING, ignore_errors=True)
            os.makedirs(STAGING)
            cmd = [sys.executable, "-u", os.path.join(root, "ml", "train.py"), "--out", STAGING,
                   "--baseline", mp.ART,
                   "--train-end", opts["train_end"].isoformat(), "--val-end", opts["val_end"].isoformat()]
            if opts["quick"]:
                cmd.append("--quick")
            rc = _stream(cmd, root, MAX_SECONDS)
            if rc == 3:
                raise Fail("Training libraries are not available on this machine. Use the Colab notebook instead.")
            if rc == 2:
                raise Fail("The data cannot support this training window. See the log.")
            if rc == 4:
                raise Fail("The new model failed the sanity checks, so the deployed model was left unchanged.")
            if rc == -99:
                raise Fail("Training exceeded the time limit and was stopped.")
            if rc != 0:
                raise Fail(f"Training stopped with exit code {rc}. See the log.")

            cmp = read_comparison(STAGING)
            hold, why = decide(opts.get("policy", "auto"), cmp)
            if hold:
                status = "held"
                message = "Not installed: the live model is unchanged. " + " ".join(why)
                summary = {d: {"mae": c["candidate"]["MAE"]} for d, c in cmp.items()}
            else:
                _install(STAGING, root)
                summary, status, message = current_models(), "success", "New models are live."
        except Fail as e:
            message = str(e)
        except Exception as e:  # noqa: BLE001 - surfaced to the UI
            message = f"Unexpected error: {e}"
        _finish(job_id, status, message, summary)


def start_promote(app):
    ensure_table()
    root = os.path.dirname(app.root_path)
    if not candidate_info()["exists"]:
        raise Fail("There is no candidate to promote.")
    with _state_lock:
        if _JOB["status"] == "running":
            raise Busy()
        _JOB.update(status="running", pct=0, msg="Promoting the candidate", lines=[],
                    started=time.time(), finished=None)
    try:
        job_id = execute("INSERT INTO training_jobs (status, note) VALUES ('running', 'promoted a held candidate')", ())
    except Exception:
        _set(status="failed")
        raise
    _set(id=job_id)
    threading.Thread(target=_run_promote, args=(app, job_id, root), daemon=True).start()
    return job_id


def _run_promote(app, job_id, root):
    status, message, summary = "failed", "", None
    with app.app_context():
        try:
            _install(STAGING, root)
            summary, status, message = current_models(), "success", "The candidate is now live."
        except Fail as e:
            message = str(e)
        except Exception as e:  # noqa: BLE001
            message = f"Unexpected error: {e}"
        _finish(job_id, status, message, summary)