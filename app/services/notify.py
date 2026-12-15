import json
import os
import re
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

from app.db import execute, query
from app.services import alerts as alertsvc

CHANNELS = ("email", "telegram")
MAX_TRIES, MAX_ITEMS = 3, 40
EMAIL_RE = re.compile(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+")

_dlock = threading.Lock()
_ready = False
_last_test = 0.0


class Bad(Exception):
    pass


class Busy(Exception):
    pass


def _env(k):
    return os.getenv(k, "").strip()


def _recipients():
    return [x.strip() for x in _env("NOTIFY_EMAIL_TO").replace(";", ",").split(",") if EMAIL_RE.fullmatch(x.strip())]


def _levels():
    raw = [x.strip().replace("medium", "med") for x in _env("NOTIFY_LEVELS").lower().split(",")]
    return [x for x in raw if x in ("med", "high")] or ["high"]


def ready(ch):
    if ch == "email":
        return bool(_env("SMTP_HOST") and _env("SMTP_FROM") and _recipients())
    return bool(_env("TELEGRAM_BOT_TOKEN") and _env("TELEGRAM_CHAT_ID"))


def _clean(s):
    return re.sub(r"[\r\n]+", " ", s or "").strip()


# ---------------- message ----------------

def compose(items, base_url=""):
    n = len(items)
    all_high = all(i["level"] == "high" for i in items)
    subject = (f"Vector-Borne Disease Watch: {n} district{'s' if n != 1 else ''} at "
               f"{'High' if all_high else 'Medium or High'} risk")
    lines = []
    for i in items[:MAX_ITEMS]:
        chg = "" if i["change"] is None else f", {i['change']:+d}% vs last week"
        lines.append(f"{'HIGH  ' if i['level'] == 'high' else 'MEDIUM'} {i['district']} ({i['disease']}): "
                     f"forecast {round(i['cases'])} cases{chg}, week {i['year']} W{i['week']}")
    if n > MAX_ITEMS:
        lines.append(f"...and {n - MAX_ITEMS} more.")
    body = subject + "\n\n" + "\n".join(lines) + "\n\n"
    if base_url:
        body += f"Review and acknowledge: {base_url.rstrip('/')}/alerts\n"
    body += "Decision support only. Confirm in the field before acting."
    return _clean(subject), body


# ---------------- senders ----------------

def _send_email(subject, body):
    msg = EmailMessage()
    msg["Subject"], msg["From"] = _clean(subject), _clean(_env("SMTP_FROM"))
    msg["To"] = ", ".join(_recipients())
    msg.set_content(body)
    host = _env("SMTP_HOST")
    try:
        port = int(_env("SMTP_PORT") or 587)
    except ValueError:
        raise RuntimeError("SMTP_PORT is not a number.")
    ctx = ssl.create_default_context()
    try:
        s = smtplib.SMTP_SSL(host, port, timeout=20, context=ctx) if port == 465 else smtplib.SMTP(host, port, timeout=20)
        with s:
            if port != 465:
                s.starttls(context=ctx)
            if _env("SMTP_USER"):
                s.login(_env("SMTP_USER"), os.getenv("SMTP_PASSWORD", ""))
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("The mail server rejected the login. Gmail needs an app password.")
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Email failed: {e}"[:250])


def _send_telegram(text):
    tok, chat = _env("TELEGRAM_BOT_TOKEN"), _env("TELEGRAM_CHAT_ID")
    data = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=data)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Telegram refused the message (HTTP {e.code}). Check the bot token and chat id.")
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(("Could not reach Telegram: " + str(e)).replace(tok, "***")[:250])
    if not res.get("ok"):
        raise RuntimeError("Telegram: " + str(res.get("description", "error"))[:150])


def _send(ch, subject, body):
    _send_email(subject, body) if ch == "email" else _send_telegram(body)


# ---------------- queue and dispatch ----------------

def ensure_table():
    global _ready
    if _ready:
        return
    alertsvc.ensure_tables()
    execute("""CREATE TABLE IF NOT EXISTS notifications (
        id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        alert_id INT UNSIGNED NOT NULL,
        channel VARCHAR(10) NOT NULL,
        level VARCHAR(4) NOT NULL,
        status ENUM('pending','sent','failed') NOT NULL DEFAULT 'pending',
        tries TINYINT UNSIGNED NOT NULL DEFAULT 0,
        error VARCHAR(300) NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        sent_at DATETIME NULL,
        UNIQUE KEY uq_notify (alert_id, channel, level),
        KEY ix_notify_status (channel, status),
        CONSTRAINT fk_notify_alert FOREIGN KEY (alert_id) REFERENCES alerts(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
    _ready = True


def queue(chans):
    lv = _levels()
    ph = ",".join(["%s"] * len(lv))
    for ch in chans:
        execute("INSERT IGNORE INTO notifications (alert_id, channel, level) SELECT a.id, %s, a.level "
                f"FROM alerts a WHERE a.status='open' AND a.level IN ({ph})", (ch, *lv))


def dispatch():
    """Send everything pending. Returns {channel: number sent}. Does nothing if no channel is configured."""
    chans = [c for c in CHANNELS if ready(c)]
    if not chans or not _dlock.acquire(blocking=False):
        return {}
    try:
        ensure_table()
        queue(chans)
        out = {}
        for ch in chans:
            rows = query(
                "SELECT n.id, d.name AS district, a.disease, a.level, a.year, a.epi_week, a.forecast_cases, a.change_pct "
                "FROM notifications n JOIN alerts a ON a.id=n.alert_id JOIN districts d ON d.id=a.district_id "
                "WHERE n.channel=%s AND a.status='open' AND (n.status='pending' OR (n.status='failed' AND n.tries<%s)) "
                "ORDER BY FIELD(n.level,'high','med'), a.forecast_cases DESC LIMIT 200", (ch, MAX_TRIES))
            if not rows:
                continue
            items = [{"district": r["district"], "disease": r["disease"], "level": r["level"], "year": r["year"],
                      "week": r["epi_week"], "cases": float(r["forecast_cases"]),
                      "change": None if r["change_pct"] is None else int(round(float(r["change_pct"])))} for r in rows]
            ids = ",".join(str(int(r["id"])) for r in rows)
            subject, body = compose(items, _env("NOTIFY_BASE_URL"))
            try:
                _send(ch, subject, body)
                execute(f"UPDATE notifications SET status='sent', tries=tries+1, error=NULL, sent_at=NOW() "
                        f"WHERE id IN ({ids})")
                out[ch] = len(rows)
            except Exception as e:  # noqa: BLE001
                execute(f"UPDATE notifications SET status='failed', tries=tries+1, error=%s WHERE id IN ({ids})",
                        (str(e)[:300],))
                print(f"[notify] {ch} failed: {e}", flush=True)
        return out
    finally:
        _dlock.release()


def start_worker(app):
    """Poll in the background. Started from run.py, never during tests."""
    if not any(ready(c) for c in CHANNELS):
        return
    try:
        poll = max(30, int(_env("NOTIFY_POLL_SECONDS") or 300))
    except ValueError:
        poll = 300

    def loop():
        time.sleep(15)
        while True:
            try:
                with app.app_context():
                    alertsvc.sync()
                    dispatch()
            except Exception as e:  # noqa: BLE001
                print(f"[notify] worker error: {e}", flush=True)
            time.sleep(poll)

    threading.Thread(target=loop, daemon=True, name="notify").start()


# ---------------- status and test ----------------

def _mask_email(a):
    u, _, d = a.partition("@")
    return u[:1] + "***@" + d


def channels():
    return {"email": ready("email"), "telegram": ready("telegram")}


def status():
    ensure_table()
    recent = query("SELECT n.channel, n.level, n.status, n.tries, n.error, n.created_at, n.sent_at, d.name AS district, "
                   "a.disease FROM notifications n JOIN alerts a ON a.id=n.alert_id "
                   "JOIN districts d ON d.id=a.district_id ORDER BY n.id DESC LIMIT 15")
    chat = _env("TELEGRAM_CHAT_ID")
    return {"channels": channels(), "levels": _levels(),
            "to": [_mask_email(x) for x in _recipients()],
            "chat": ("..." + chat[-4:]) if chat else "", "link": bool(_env("NOTIFY_BASE_URL")),
            "recent": [{"when": (r["sent_at"] or r["created_at"]).strftime("%d %b, %H:%M"), "channel": r["channel"],
                        "level": r["level"], "status": r["status"], "tries": r["tries"], "error": r["error"] or "",
                        "district": r["district"], "disease": r["disease"]} for r in recent]}


def test_send(ch):
    global _last_test
    if ch not in CHANNELS:
        raise Bad("Unknown channel.")
    if not ready(ch):
        raise Bad("That channel is not configured in .env.")
    if time.time() - _last_test < 30:
        raise Busy()
    _last_test = time.time()
    subject = "Vector-Borne Disease Watch: test message"
    try:
        _send(ch, subject, subject + "\n\nIf you can read this, notifications are working.")
    except RuntimeError as e:
        raise Bad(str(e))