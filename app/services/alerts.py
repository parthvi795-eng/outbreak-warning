import threading
import time
from datetime import timedelta

from app.db import execute, get_conn, query

DISEASES = ("dengue", "malaria")
STATUSES = ("open", "acknowledged", "assigned", "resolved", "closed")
ACTIVE = ("open", "acknowledged", "assigned")
# action -> (new status, statuses it may be applied to)
MAP = {"acknowledge": ("acknowledged", ("open",)),
       "assign": ("assigned", ACTIVE),
       "resolve": ("resolved", ACTIVE),
       "dismiss": ("closed", ACTIVE),
       "reopen": ("open", ("resolved", "closed"))}

_ready = False
_lock = threading.Lock()
_last_sync = 0.0


class Bad(Exception):
    pass


def ensure_tables():
    global _ready
    if _ready:
        return
    with _lock:
        if _ready:
            return
        execute("ALTER TABLE alerts MODIFY status "
                "ENUM('open','acknowledged','assigned','resolved','closed') NOT NULL DEFAULT 'open'")
        cols = {r["c"] for r in query("SELECT COLUMN_NAME AS c FROM information_schema.COLUMNS "
                                      "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'alerts'")}
        if "assigned_to" not in cols:
            execute("ALTER TABLE alerts ADD COLUMN assigned_to VARCHAR(80) NULL")
        if "updated_at" not in cols:
            execute("ALTER TABLE alerts ADD COLUMN updated_at TIMESTAMP NOT NULL "
                    "DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP")
        execute("""CREATE TABLE IF NOT EXISTS alert_events (
            id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
            alert_id INT UNSIGNED NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            actor VARCHAR(60) NOT NULL,
            action VARCHAR(20) NOT NULL,
            from_status VARCHAR(16) NULL,
            to_status VARCHAR(16) NULL,
            note VARCHAR(500) NULL,
            KEY ix_ev_alert (alert_id, id),
            CONSTRAINT fk_ev_alert FOREIGN KEY (alert_id) REFERENCES alerts(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
        _ready = True


def sync():
    """Create alerts for next week's Medium/High forecasts. Safe to run repeatedly."""
    ensure_tables()
    made = 0
    conn = get_conn()
    try:
        cur = conn.cursor()
        for dis in DISEASES:
            cur.execute("SELECT MAX(week_start) AS w FROM cases_weekly WHERE disease=%s", (dis,))
            last = cur.fetchone()["w"]
            if not last:
                continue
            nxt = last + timedelta(days=7)
            cur.execute("SELECT id FROM model_runs WHERE disease=%s AND purpose='forecast' AND is_active=1 "
                        "ORDER BY id DESC LIMIT 1", (dis,))
            run = cur.fetchone()
            if not run:
                continue
            cur.execute(
                "SELECT f.district_id, f.year, f.epi_week, f.predicted_cases, f.risk_level, "
                "COALESCE(c.cases, 0) AS last_cases FROM forecasts f "
                "LEFT JOIN cases_weekly c ON c.district_id=f.district_id AND c.disease=f.disease AND c.week_start=%s "
                "WHERE f.disease=%s AND f.week_start=%s AND f.model_run_id=%s",
                (last, dis, nxt, run["id"]))
            rows = cur.fetchall()
            if not rows:
                continue
            flagged = set()
            for r in rows:
                if r["risk_level"] not in ("med", "high"):
                    continue
                flagged.add(r["district_id"])
                pred, base = float(r["predicted_cases"]), int(r["last_cases"])
                pct = round((pred - base) / max(base, 1) * 100, 2)
                msg = f"Forecast {round(pred)} cases next week (last week {base})."
                cur.execute(
                    "INSERT INTO alerts (district_id, disease, year, epi_week, level, forecast_cases, change_pct, message) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE level=VALUES(level), "
                    "forecast_cases=VALUES(forecast_cases), change_pct=VALUES(change_pct), message=VALUES(message)",
                    (r["district_id"], dis, r["year"], r["epi_week"], r["risk_level"], pred, pct, msg))
                if cur.rowcount == 1:                      # a brand-new alert
                    made += 1
                    cur.execute("INSERT INTO alert_events (alert_id, actor, action, to_status, note) "
                                "VALUES (%s,'System','created','open',%s)", (cur.lastrowid, msg))
            y, w = rows[0]["year"], rows[0]["epi_week"]
            cur.execute("SELECT id, district_id FROM alerts WHERE disease=%s AND year=%s AND epi_week=%s "
                        "AND status='open'", (dis, y, w))
            for a in cur.fetchall():                       # nobody touched it and it is no longer flagged
                if a["district_id"] not in flagged:
                    cur.execute("UPDATE alerts SET status='resolved' WHERE id=%s", (a["id"],))
                    cur.execute("INSERT INTO alert_events (alert_id, actor, action, from_status, to_status, note) "
                                "VALUES (%s,'System','auto','open','resolved',%s)",
                                (a["id"], "Forecast fell back to Low after the model or data changed."))
    finally:
        conn.close()
    return made


def _maybe_sync():
    global _last_sync
    with _lock:
        if time.time() - _last_sync < 30:
            return None
        _last_sync = time.time()
    sync()


def _when(d):
    return d.strftime("%d %b %Y, %H:%M") if d else ""


def listing(args):
    ensure_tables()
    sync_error = None
    try:
        _maybe_sync()
    except Exception as e:  # noqa: BLE001 - the list should still load
        sync_error = str(e)
    where, params = [], []
    st = args.get("status", "active")
    if st == "active":
        where.append("a.status IN ('open','acknowledged','assigned')")
    elif st in STATUSES:
        where.append("a.status=%s")
        params.append(st)
    if args.get("disease") in DISEASES:
        where.append("a.disease=%s")
        params.append(args["disease"])
    if args.get("level") in ("med", "high"):
        where.append("a.level=%s")
        params.append(args["level"])
    w = (" WHERE " + " AND ".join(where)) if where else ""
    rows = query(
        "SELECT a.id, d.name AS district, a.disease, a.year, a.epi_week, a.level, a.forecast_cases, a.change_pct, "
        "a.status, a.assigned_to, a.updated_at FROM alerts a JOIN districts d ON d.id=a.district_id" + w +
        " ORDER BY FIELD(a.level,'high','med'), a.year DESC, a.epi_week DESC, a.forecast_cases DESC LIMIT 300",
        params)
    counts = {s: 0 for s in STATUSES}
    for r in query("SELECT status, COUNT(*) AS n FROM alerts GROUP BY status"):
        counts[r["status"]] = int(r["n"])
    items = [{"id": r["id"], "district": r["district"], "disease": r["disease"], "year": r["year"],
              "week": r["epi_week"], "level": r["level"], "cases": round(float(r["forecast_cases"]), 1),
              "change": None if r["change_pct"] is None else round(float(r["change_pct"])),
              "status": r["status"], "assigned_to": r["assigned_to"] or "", "updated": _when(r["updated_at"])}
             for r in rows]
    return {"items": items, "counts": counts, "sync_error": sync_error}


def detail(aid):
    ensure_tables()
    r = query("SELECT a.*, d.name AS district FROM alerts a JOIN districts d ON d.id=a.district_id "
              "WHERE a.id=%s", (aid,))
    if not r:
        return None
    a = r[0]
    ev = query("SELECT created_at, actor, action, from_status, to_status, note FROM alert_events "
               "WHERE alert_id=%s ORDER BY id DESC", (aid,))
    return {"alert": {"id": a["id"], "district_id": a["district_id"], "district": a["district"],
                      "disease": a["disease"], "year": a["year"], "week": a["epi_week"], "level": a["level"],
                      "cases": round(float(a["forecast_cases"]), 1),
                      "change": None if a["change_pct"] is None else round(float(a["change_pct"])),
                      "message": a["message"], "status": a["status"], "assigned_to": a["assigned_to"] or "",
                      "created": _when(a["created_at"]), "updated": _when(a["updated_at"])},
            "events": [{"when": _when(e["created_at"]), "actor": e["actor"], "action": e["action"],
                        "from_status": e["from_status"], "to_status": e["to_status"], "note": e["note"] or ""}
                       for e in ev]}


def act(aid, action, actor, note, assignee):
    """Validation comes first, so bad requests never touch the database."""
    actor, note, assignee = (actor or "").strip(), (note or "").strip(), (assignee or "").strip()
    if action != "note" and action not in MAP:
        raise Bad("Unknown action.")
    if not 2 <= len(actor) <= 60:
        raise Bad("Enter your name (2 to 60 characters).")
    if len(note) > 500:
        raise Bad("The note is longer than 500 characters.")
    if action == "note" and len(note) < 2:
        raise Bad("Write a note first.")
    if action in ("resolve", "dismiss") and len(note) < 3:
        raise Bad("Add a short note saying why.")
    if action == "assign" and not 2 <= len(assignee) <= 80:
        raise Bad("Enter who it is assigned to.")
    ensure_tables()
    conn = get_conn()
    try:
        conn.autocommit(False)
        cur = conn.cursor()
        cur.execute("SELECT status FROM alerts WHERE id=%s FOR UPDATE", (aid,))
        r = cur.fetchone()
        if not r:
            raise Bad("Alert not found.")
        old = new = r["status"]
        if action == "note":
            cur.execute("UPDATE alerts SET updated_at=NOW() WHERE id=%s", (aid,))
        else:
            new, allowed = MAP[action]
            if old not in allowed:
                raise Bad(f"You cannot {action} an alert that is {old}.")
            if action == "assign":
                cur.execute("UPDATE alerts SET status=%s, assigned_to=%s WHERE id=%s", (new, assignee, aid))
            elif action == "reopen":
                cur.execute("UPDATE alerts SET status=%s, assigned_to=NULL WHERE id=%s", (new, aid))
            else:
                cur.execute("UPDATE alerts SET status=%s WHERE id=%s", (new, aid))
        text = note if action != "assign" else (f"Assigned to {assignee}. " + note).strip()
        cur.execute("INSERT INTO alert_events (alert_id, actor, action, from_status, to_status, note) "
                    "VALUES (%s,%s,%s,%s,%s,%s)", (aid, actor, action, old, new, text or None))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()