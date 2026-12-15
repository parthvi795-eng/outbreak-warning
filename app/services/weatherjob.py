import os
import subprocess
import sys
import threading
import time
from datetime import date, timedelta

from app.db import query

LAG_DAYS = 6          # Open-Meteo's archive trails real time by about 5 days
MAX_SECONDS = 20 * 60

_lock = threading.Lock()
_JOB = {"status": "idle", "pct": 0, "msg": "", "lines": [], "started": None, "finished": None}


class Busy(Exception):
    pass


def target_end(today=None):
    """Last Sunday the archive should have (keep in step with pipeline/07_refresh_weather.py)."""
    a = (today or date.today()) - timedelta(days=LAG_DAYS)
    return a - timedelta(days=(a.weekday() + 1) % 7)


def is_running():
    with _lock:
        return _JOB["status"] == "running"


def overview():
    w = query("SELECT MIN(week_start) AS a, MAX(week_start) AS b, COUNT(*) AS n FROM weather_weekly")[0]
    low = query("SELECT MIN(m) AS m FROM (SELECT MAX(week_start) AS m FROM weather_weekly "
                "GROUP BY district_id) t")[0]["m"]
    cases_to = query("SELECT MAX(week_start) AS b FROM cases_weekly")[0]["b"]
    end = target_end()
    pending = max(0, ((end - (low + timedelta(days=7))).days + 1) // 7) if low else 0
    return {"from": str(w["a"]) if w["a"] else None, "to": str(w["b"]) if w["b"] else None,
            "rows": int(w["n"] or 0), "cases_to": str(cases_to) if cases_to else None,
            "pending_weeks": pending, "target_end": end.isoformat()}


def job_state(since=0):
    with _lock:
        j = dict(_JOB)
        lines = j.pop("lines")
        new = lines[since:]
    end = j["finished"] or time.time()
    j["elapsed"] = int(end - j["started"]) if j["started"] else None
    j.pop("started"), j.pop("finished")
    return {**j, "lines": new, "next": since + len(new)}


def _set(**kw):
    with _lock:
        _JOB.update({k: v for k, v in kw.items() if v is not None})


def _push(line):
    with _lock:
        _JOB["lines"].append(line)


def start(app):
    root = os.path.dirname(app.root_path)
    with _lock:
        if _JOB["status"] == "running":
            raise Busy()
        _JOB.update(status="running", pct=0, msg="Starting", lines=[], started=time.time(), finished=None)
    threading.Thread(target=_run, args=(root,), daemon=True).start()


def _run(root):
    status, message = "failed", ""
    try:
        env = {k: v for k, v in os.environ.items() if k != "ADMIN_SECRET_TOKEN"}
        env["PYTHONIOENCODING"] = "utf-8"
        cmd = [sys.executable, "-u", os.path.join(root, "pipeline", "07_refresh_weather.py"),
               "--lag", str(LAG_DAYS)]
        proc = subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
        killed = []
        timer = threading.Timer(MAX_SECONDS, lambda: (killed.append(1), proc.kill()))
        timer.start()
        try:
            for raw in proc.stdout:
                line = raw.rstrip()
                if line.startswith("##PROGRESS "):
                    parts = line.split(" ", 2)
                    try:
                        pct = int(parts[1])
                    except ValueError:
                        pct = None
                    _set(pct=pct, msg=parts[2] if len(parts) > 2 else "")
                else:
                    _push(line)
            proc.wait()
        finally:
            timer.cancel()
        rc = -99 if killed else proc.returncode
        if rc == 0:
            status, message = "success", "Weather is up to date."
        elif rc == 1:
            message = "Finished with errors. Districts that succeeded were saved. Run again to retry the rest."
        elif rc == -99:
            message = "The refresh took too long and was stopped."
        else:
            message = "The refresh failed. See the log."
    except Exception as e:  # noqa: BLE001
        message = f"Unexpected error: {e}"
    _push(("DONE: " if status == "success" else "ERROR: ") + message)
    _set(status=status, msg=message, pct=100 if status == "success" else None, finished=time.time())