import csv
import io
import math
import os
import re
import shutil
import statistics
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime
import time

from app.db import get_conn, query

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RAW = os.path.join(ROOT, "data", "raw")
UP = os.path.join(RAW, "uploads")
DISEASES = ("dengue", "malaria")
REQUIRED = ("district", "disease", "year", "epi_week", "cases")
MAX_CASES, MAX_ROWS, PROBLEM_ROWS = 100000, 200000, 100

COLS = {"district": "district", "districtname": "district", "disease": "disease", "year": "year",
        "epiweek": "epi_week", "week": "epi_week", "cases": "cases", "casecount": "cases",
        "count": "cases", "source": "source"}
EXTRA_ALIASES = {"Kachchh": "Kutch", "Ahmadabad": "Ahmedabad", "Mahesana": "Mehsana", "Dangs": "Dang",
                 "The Dangs": "Dang", "Dwarka": "Devbhumi Dwarka", "Panchmahals": "Panchmahal",
                 "Panch Mahals": "Panchmahal", "Chhotaudepur": "Chhota Udaipur",
                 "Chotaudepur": "Chhota Udaipur", "Baroda": "Vadodara"}


class UploadError(Exception):
    pass


def _norm(s):
    return re.sub(r"[^a-z]", "", (s or "").lower())


def parse_text(text, names, today=None):
    """Validate CSV text. Pure function (no database), so it can be unit tested."""
    today = today or date.today()
    lines = text.lstrip("\ufeff").splitlines()
    head = next((l for l in lines if l.strip()), "")
    if not head:
        raise UploadError("The file is empty.")
    delim = max(",;\t", key=head.count)
    if head.count(delim) == 0:
        raise UploadError("Could not find columns. Use a comma-separated file with a header row.")
    rdr = csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)
    header = next((r for r in rdr if any(c.strip() for c in r)), [])
    idx = {}
    for i, h in enumerate(header):
        c = COLS.get(_norm(h))
        if c and c not in idx:
            idx[c] = i
    missing = [c for c in REQUIRED if c not in idx]
    if missing:
        raise UploadError("Missing column(s): " + ", ".join(missing) +
                          ". Expected: district, disease, year, epi_week, cases, source (optional).")

    alias = {_norm(n): n for n in names}
    for k, v in EXTRA_ALIASES.items():
        if v in names:
            alias[_norm(k)] = v

    seen, dropped, problems, unknown, dups, read = {}, Counter(), [], set(), 0, 0

    def bad(line, reason, val=""):
        dropped[reason] += 1
        if len(problems) < PROBLEM_ROWS:
            problems.append({"line": line, "reason": reason, "value": str(val)[:60]})

    for row in rdr:
        if not any(c.strip() for c in row):
            continue
        read += 1
        if read > MAX_ROWS:
            raise UploadError(f"More than {MAX_ROWS:,} rows. Split the file.")
        ln = rdr.line_num

        def g(k):
            return row[idx[k]].strip() if k in idx and idx[k] < len(row) else ""

        d = alias.get(_norm(g("district")))
        if not d:
            unknown.add(g("district"))
            bad(ln, "unknown district", g("district"))
            continue
        dis = g("disease").lower()
        if dis not in DISEASES:
            bad(ln, "unknown disease", dis)
            continue
        try:
            year, wk = int(float(g("year"))), int(float(g("epi_week")))
        except ValueError:
            bad(ln, "year or week is not a number", f"{g('year')} / {g('epi_week')}")
            continue
        s = g("cases").replace(",", "")
        try:
            f = float(s)
        except ValueError:
            bad(ln, "cases is not a number", s)
            continue
        if not math.isfinite(f):
            bad(ln, "cases is not a number", s)
            continue
        if f != int(f):
            bad(ln, "cases is not a whole number", s)
            continue
        n = int(f)
        if n < 0:
            bad(ln, "negative cases", s)
            continue
        if n > MAX_CASES:
            bad(ln, "cases too large", s)
            continue
        if year < 2000:
            bad(ln, "implausible year", year)
            continue
        try:
            ws = date.fromisocalendar(year, wk, 1)
        except ValueError:
            bad(ln, "invalid year/week", f"{year} W{wk}")
            continue
        if ws > today:
            bad(ln, "week is in the future", f"{year} W{wk}")
            continue
        key = (d, dis, ws)
        if key in seen:
            dups += 1
        seen[key] = (year, wk, n, (g("source") or "upload")[:40])

    by = defaultdict(list)
    for (d, dis, ws), v in seen.items():
        by[(d, dis)].append((ws, v[2]))
    gaps, spikes = 0, []
    for (d, dis), pts in by.items():
        pts.sort()
        gaps += ((pts[-1][0] - pts[0][0]).days // 7 + 1) - len(pts)
        nz = [c for _, c in pts if c > 0]
        med = statistics.median(nz) if nz else 0
        for ws, c in pts:
            if c > max(30, 8 * med):
                spikes.append({"district": d, "disease": dis, "week": ws.isoformat(), "cases": c})
    stats = {}
    for dis in DISEASES:
        ks = [k for k in seen if k[1] == dis]
        stats[dis] = {"rows": len(ks), "districts": len({k[0] for k in ks}),
                      "from": min(k[2] for k in ks).isoformat() if ks else None,
                      "to": max(k[2] for k in ks).isoformat() if ks else None}
    return {"rows_read": read, "accepted": seen, "dropped": dict(dropped), "problems": problems,
            "unknown": sorted(unknown), "duplicates": dups, "gaps": gaps,
            "spikes": spikes[:8], "spike_count": len(spikes), "diseases": stats}


def db_overview():
    rows = query("SELECT disease, COUNT(*) AS n, COUNT(DISTINCT district_id) AS d, MIN(week_start) AS a, "
                 "MAX(week_start) AS b, SUM(source='SYNTHETIC') AS s FROM cases_weekly GROUP BY disease")
    out = {"rows": 0, "synthetic": 0, "diseases": {}}
    for r in rows:
        out["rows"] += int(r["n"])
        out["synthetic"] += int(r["s"] or 0)
        out["diseases"][r["disease"]] = {"rows": int(r["n"]), "districts": int(r["d"]),
                                         "from": str(r["a"]), "to": str(r["b"])}
    w = query("SELECT MIN(week_start) AS a, MAX(week_start) AS b FROM weather_weekly")[0]
    out["weather"] = {"from": str(w["a"]) if w["a"] else None, "to": str(w["b"]) if w["b"] else None}
    return out


def _cleanup_old():
    if not os.path.isdir(UP):
        return
    for f in os.listdir(UP):
        p = os.path.join(UP, f)
        if time.time() - os.path.getmtime(p) > 86400:
            os.remove(p)


def preview(raw, filename):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    names = [r["name"] for r in query("SELECT name FROM districts")]
    res = parse_text(text, names)
    acc = res.pop("accepted")
    ov = db_overview()
    w = ov["weather"]
    outside = 0
    if w["from"]:
        a, b = date.fromisoformat(w["from"]), date.fromisoformat(w["to"])
        outside = sum(1 for (_, _, ws) in acc if not (a <= ws <= b))
    upload_id = None
    if acc:
        os.makedirs(UP, exist_ok=True)
        _cleanup_old()
        upload_id = uuid.uuid4().hex
        with open(os.path.join(UP, upload_id + ".csv"), "w", newline="", encoding="utf-8") as fh:
            wr = csv.writer(fh)
            wr.writerow(["district", "disease", "year", "epi_week", "week_start", "cases", "source"])
            for (d, dis, ws), (y, wk, n, src) in sorted(acc.items()):
                wr.writerow([d, dis, y, wk, ws.isoformat(), n, src])
    sample = [{"district": d, "disease": dis, "year": v[0], "week": v[1], "cases": v[2], "source": v[3]}
              for (d, dis, ws), v in sorted(acc.items())[:10]]
    return {**res, "upload_id": upload_id, "filename": filename[:80], "accepted": len(acc),
            "outside_weather": outside, "weather": w, "existing": ov, "sample": sample}


def _export_raw():
    rows = query("SELECT d.name AS district, c.disease, c.year, c.epi_week, c.cases, c.source "
                 "FROM cases_weekly c JOIN districts d ON d.id=c.district_id "
                 "ORDER BY d.name, c.disease, c.week_start")
    path = os.path.join(RAW, "cases_raw.csv")
    if os.path.exists(path):
        os.makedirs(os.path.join(RAW, "backups"), exist_ok=True)
        shutil.copy2(path, os.path.join(RAW, "backups", datetime.now().strftime("cases_raw_%Y%m%d_%H%M%S.csv")))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["district", "disease", "year", "epi_week", "cases", "source"])
        for r in rows:
            wr.writerow([r["district"], r["disease"], r["year"], r["epi_week"], r["cases"], r["source"]])


def commit(upload_id, mode):
    if not re.fullmatch(r"[0-9a-f]{32}", upload_id or ""):
        raise UploadError("Unknown upload.")
    if mode not in ("replace", "merge"):
        raise UploadError("Choose replace or merge.")
    path = os.path.join(UP, upload_id + ".csv")
    if not os.path.exists(path):
        raise UploadError("This upload has expired. Upload the file again.")
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    ids = {r["name"]: r["id"] for r in query("SELECT id, name FROM districts")}
    data = [(ids[r["district"]], r["disease"], int(r["year"]), int(r["epi_week"]),
             r["week_start"], int(r["cases"]), r["source"]) for r in rows]
    present = sorted({r["disease"] for r in rows})
    removed = 0
    conn = get_conn()
    try:
        conn.autocommit(False)
        cur = conn.cursor()
        if mode == "replace":
            for dis in present:
                cur.execute("DELETE FROM cases_weekly WHERE disease=%s", (dis,))
                removed += cur.rowcount
        for i in range(0, len(data), 2000):
            cur.executemany(
                "INSERT INTO cases_weekly (district_id, disease, year, epi_week, week_start, cases, source) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
                "week_start=VALUES(week_start), cases=VALUES(cases), source=VALUES(source)", data[i:i + 2000])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _export_raw()
    os.remove(path)
    return {"inserted": len(data), "removed": removed, "mode": mode, "diseases": present}