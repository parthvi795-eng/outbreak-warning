import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime

from app.services import trainer, versions, weatherjob
from ml import predict as mp

DISEASES = ("dengue", "malaria")
CURVE = os.path.join(mp.ART, "tradeoff.json")
LO, HI = 0.05, 0.80
_lock = threading.Lock()


class Bad(Exception):
    pass


class Busy(Exception):
    pass


class Fail(Exception):
    pass


def is_busy():
    return _lock.locked()


def _root():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _model(d):
    try:
        with open(os.path.join(mp.ART, f"model_{d}.json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _curve():
    try:
        with open(CURVE) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _write(path, obj):
    tmp = path + ".new"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1)
    os.replace(tmp, path)


def _jobs_running():
    return trainer.job_state()["status"] == "running" or weatherjob.is_running() or versions.is_busy()


def state():
    curve = _curve()
    out = {}
    for d in DISEASES:
        m = _model(d)
        if not m:
            out[d] = None
            continue
        c = curve.get(d)
        err = c.get("error") if c else None
        ok = bool(c) and not err and c.get("stamp") == mp.stamp(m)
        out[d] = {"cutoff": m.get("high_cutoff"), "manual": bool(m.get("cutoff_manual")),
                  "curve": c if ok else None, "stale": bool(c) and not err and not ok, "error": err}
    return {"models": out}


def compute():
    if _jobs_running():
        raise Busy()
    if not _lock.acquire(blocking=False):
        raise Busy()
    try:
        root, tmp = _root(), CURVE + ".new"
        try:
            r = subprocess.run([sys.executable, os.path.join(root, "ml", "curve.py"), "--out", tmp], cwd=root,
                               env=trainer._child_env(), capture_output=True, text=True, timeout=300,
                               encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            raise Fail("The calculation timed out.")
        lines = (r.stdout + r.stderr).strip().splitlines()
        if r.returncode == 3:
            raise Fail("Training libraries are not available on this machine.")
        if r.returncode != 0:
            raise Fail(lines[-1] if lines else "The calculation failed.")
        os.replace(tmp, CURVE)
    finally:
        _lock.release()


def apply(disease, cut):
    if disease not in DISEASES:
        raise Bad("Unknown disease.")
    try:
        cut = round(float(cut), 3)
    except (TypeError, ValueError):
        raise Bad("The cut-off must be a number.")
    if not LO <= cut <= HI:
        raise Bad(f"The cut-off must be between {LO} and {HI}.")
    if _jobs_running():
        raise Busy()
    if not _lock.acquire(blocking=False):
        raise Busy()
    if not versions._lock.acquire(blocking=False):
        _lock.release()
        raise Busy()
    try:
        m = _model(disease)
        c = _curve().get(disease)
        if not m or not c or "points" not in c or c.get("stamp") != mp.stamp(m):
            raise Bad("The curve is missing or belongs to an older model. Compute it again first.")
        pt = next((p for p in c["points"] if abs(p["cut"] - cut) < 1e-9), None)
        if pt is None:
            raise Bad("Pick a value on the slider (steps of 2.5%).")
        previous = m.get("high_cutoff")
        if previous is not None and abs(previous - cut) < 1e-9:
            raise Bad("That is already the live cut-off.")

        root = _root()
        backup = os.path.join(mp.ART, "backups", datetime.now().strftime("%Y%m%d_%H%M%S"))
        os.makedirs(backup, exist_ok=True)
        for f in trainer.FILES:
            shutil.copy2(os.path.join(mp.ART, f), os.path.join(backup, f))
        csv_src = os.path.join(root, "data", "processed", "forecasts_model.csv")
        if os.path.exists(csv_src):
            shutil.copy2(csv_src, os.path.join(backup, "forecasts_model.csv"))

        rep = m.setdefault("metrics", {})
        rep["high_cutoff"] = cut
        rep.setdefault("classifier", {})["Logistic"] = {
            k: pt[k] for k in ("accuracy", "macro_F1", "confusion")} | {"high_recall": pt["recall"]}
        m["high_cutoff"], m["cutoff_manual"] = cut, True
        _write(os.path.join(mp.ART, f"model_{disease}.json"), m)
        try:
            with open(os.path.join(mp.ART, "metrics.json")) as fh:
                report = json.load(fh)
        except (OSError, ValueError):
            report = {}
        report[disease] = rep
        _write(os.path.join(mp.ART, "metrics.json"), report)

        ok, tail = versions._load_mysql(root)
        if not ok:
            trainer._rollback(backup, root)
            versions._load_mysql(root)
            raise Fail("Loading into MySQL failed, so the previous model was put back. " + tail)
        mp.reload()
        base = os.path.join(mp.ART, "backups")
        for old in sorted(os.listdir(base))[:-trainer.KEEP_BACKUPS]:
            shutil.rmtree(os.path.join(base, old), ignore_errors=True)
        return {"disease": disease, "cutoff": cut, "previous": previous, "backup": os.path.basename(backup)}
    finally:
        versions._lock.release()
        _lock.release()