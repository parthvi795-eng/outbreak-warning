import json
import math
import os
import re
import subprocess
import sys
import threading
from datetime import datetime

from app.services import trainer, weatherjob
from ml import predict as mp

ID_RE = re.compile(r"^\d{8}_\d{6}$")
DISEASES = ("dengue", "malaria")
NEEDED = trainer.FILES + ("forecasts_model.csv",)
_lock = threading.Lock()


class Bad(Exception):
    pass


class Busy(Exception):
    pass


class Fail(Exception):
    pass


def _root():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def is_busy():
    return _lock.locked()


def _summ(folder):
    out = {}
    for d in DISEASES:
        try:
            with open(os.path.join(folder, f"model_{d}.json")) as fh:
                m = json.load(fh)
        except (OSError, ValueError):
            out[d] = None
            continue
        rep = m.get("metrics") or {}
        nb = (rep.get("regression") or {}).get("NegBinomial") or {}
        lg = (rep.get("classifier") or {}).get("Logistic") or {}
        out[d] = {"trained_through": m.get("trained_through"), "train_end": m.get("train_end"),
                  "cutoff": m.get("high_cutoff"), "mae": nb.get("MAE"),
                  "high_recall": lg.get("high_recall"), "benchmarks": "RandomForest" in (rep.get("regression") or {})}
    return out


def list_versions():
    base = os.path.join(mp.ART, "backups")
    items = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base), reverse=True):
            folder = os.path.join(base, name)
            if not ID_RE.match(name) or not os.path.isdir(folder):
                continue
            try:
                created = datetime.strptime(name, "%Y%m%d_%H%M%S").strftime("%d %b %Y, %H:%M")
            except ValueError:
                continue
            items.append({"id": name, "created": created,
                          "complete": all(os.path.isfile(os.path.join(folder, f)) for f in NEEDED),
                          "models": _summ(folder)})
    cur = trainer.current_models()
    for d in DISEASES:
        if cur.get(d):
            cur[d]["benchmarks"] = _summ(mp.ART)[d]["benchmarks"] if _summ(mp.ART)[d] else False
    return {"current": cur, "versions": items, "busy": is_busy()}


def _problems(folder):
    """Everything that must be true before a folder may replace the live model."""
    missing = [f"{f} is missing" for f in NEEDED if not os.path.isfile(os.path.join(folder, f))]
    if missing:
        return missing
    probs = []
    for d in DISEASES:
        try:
            with open(os.path.join(folder, f"model_{d}.json")) as fh:
                m = json.load(fh)
            vals = (m["mean"] + m["std"] + m["nb"]["coef"] + m["clf"]["intercept"] + [m["nb"]["intercept"]]
                    + [c for row in m["clf"]["coef"] for c in row])
            if not all(math.isfinite(v) for v in vals):
                probs.append(f"{d}: non-finite coefficients")
                continue
            p = m["parity"]
            out = mp.predict_with(m, p["features"])
            if abs(out["cases"] - p["cases"]) > 0.01 or any(
                    abs(a - b) > 1e-4 for a, b in zip(out["probs"].values(), p["probs"])):
                probs.append(f"{d}: pure-Python prediction does not match the saved run")
        except (ValueError, KeyError, TypeError):
            probs.append(f"{d}: the model file is damaged")
    return probs


def _load_mysql(root):
    try:
        r = subprocess.run([sys.executable, os.path.join(root, "pipeline", "06_load_model.py")], cwd=root,
                           env=trainer._child_env(), capture_output=True, text=True, timeout=300,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return False, "the MySQL load timed out"
    tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    return r.returncode == 0, tail[0]


def restore(bid):
    if not ID_RE.match(bid or ""):
        raise Bad("Unknown version.")
    src = os.path.join(mp.ART, "backups", bid)
    if not os.path.isdir(src):
        raise Bad("That backup no longer exists.")
    if trainer.job_state()["status"] == "running" or weatherjob.is_running():
        raise Busy()
    if not _lock.acquire(blocking=False):
        raise Busy()
    try:
        probs = _problems(src)
        if probs:
            raise Bad("This backup cannot be restored: " + "; ".join(probs))
        root = _root()
        prev = trainer._promote(src, root)          # backs up the live model, then installs this one
        ok, tail = _load_mysql(root)
        if not ok:
            trainer._rollback(prev, root)
            _load_mysql(root)                       # best effort: bring MySQL back in line
            raise Fail("Loading into MySQL failed, so the previous model was put back. " + tail)
        mp.reload()
        return {"restored": bid, "previous_backup": os.path.basename(prev)}
    finally:
        _lock.release()