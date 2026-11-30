import csv
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import config

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS vendors (
  id TEXT PRIMARY KEY, company_name TEXT, country TEXT, tax_id TEXT, tax_key TEXT, bank_key TEXT,
  status TEXT NOT NULL, source TEXT NOT NULL, payload TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, vendor_id TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL,
  outcome TEXT, payload TEXT, reasons TEXT, summary TEXT, started_at TEXT, finished_at TEXT, duration_ms INTEGER
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, ts TEXT NOT NULL, type TEXT NOT NULL,
  stage TEXT, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, vendor_id TEXT, run_id TEXT, to_email TEXT, subject TEXT,
  body TEXT, generated_by TEXT, created_at TEXT
);
"""

# Vendors that already exist in the "procurement system" (used for duplicate detection).
SEED_VENDORS = [
    {"id": "V-SEED01", "company_name": "Globex Supplies Pvt Ltd", "country": "IN", "tax_id": "29AAACS5678K1ZP",
     "routing": "HDFC0001234", "account": "50100123456789"},
    {"id": "V-SEED02", "company_name": "Pioneer Office Supply Inc", "country": "US", "tax_id": "04-2103594",
     "routing": "021000021", "account": "123456789012"},
    {"id": "V-SEED03", "company_name": "Brightwell Hosting Ltd", "country": "GB", "tax_id": "GB980780684",
     "iban": "GB29NWBK60161331926819"},
    {"id": "V-SEED04", "company_name": "Rheinwerk Maschinenbau GmbH", "country": "DE", "tax_id": "DE811569869",
     "iban": "DE02120300000000202051"},
]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def conn():
    c = sqlite3.connect(config.DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init(seed: bool = True) -> None:
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with _lock, conn() as c:
        c.executescript(SCHEMA)
        if seed and not c.execute("SELECT 1 FROM vendors LIMIT 1").fetchone():
            _seed(c)


def _seed(c) -> None:
    from app.checks.risk import bank_key, tax_key
    from app.schemas import Submission

    for v in SEED_VENDORS:
        sub = Submission.model_validate({
            "company_name": v["company_name"], "country": v["country"], "tax_id": v["tax_id"],
            "bank": {"routing_code": v.get("routing"), "account_number": v.get("account"), "iban": v.get("iban")},
        })
        c.execute(
            "INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (v["id"], v["company_name"], v["country"], v["tax_id"], tax_key(sub), bank_key(sub),
             "APPROVED", "seed", None, now(), now()),
        )


def reset() -> None:
    from app import uploads

    uploads.clear()
    with _lock, conn() as c:
        for t in ("events", "runs", "outbox", "vendors"):
            c.execute(f"DELETE FROM {t}")
        _seed(c)


def load_watchlist() -> list[str]:
    if not config.WATCHLIST_PATH.exists():
        return []
    with open(config.WATCHLIST_PATH, newline="") as f:
        return [r["name"] for r in csv.DictReader(f) if r.get("name")]


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


def _rows(c, sql, args=()):
    return [dict(r) for r in c.execute(sql, args).fetchall()]


# ---- vendors -------------------------------------------------------------------------------
def create_vendor(payload: dict) -> str:
    vid = new_id("V")
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO vendors VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (vid, payload.get("company_name"), payload.get("country"), payload.get("tax_id"), None, None,
             "PROCESSING", "submission", json.dumps(payload), now(), now()),
        )
    return vid


def get_vendor(vid: str) -> dict | None:
    with conn() as c:
        rows = _rows(c, "SELECT * FROM vendors WHERE id=?", (vid,))
    return rows[0] if rows else None


def update_vendor(vid: str, **fields) -> None:
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)
    with _lock, conn() as c:
        c.execute(f"UPDATE vendors SET {cols} WHERE id=?", (*fields.values(), vid))


def approved_vendors_except(vid: str | None) -> list[dict]:
    with conn() as c:
        return _rows(c, "SELECT * FROM vendors WHERE status='APPROVED' AND id != ?", (vid or "",))


def list_vendors() -> list[dict]:
    with conn() as c:
        return _rows(c, "SELECT id, company_name, country, status, source, updated_at FROM vendors ORDER BY created_at DESC")


# ---- runs ----------------------------------------------------------------------------------
def create_run(vendor_id: str, payload: dict) -> tuple[str, int]:
    rid = new_id("R")
    with _lock, conn() as c:
        attempt = c.execute("SELECT COUNT(*) FROM runs WHERE vendor_id=?", (vendor_id,)).fetchone()[0] + 1
        c.execute(
            "INSERT INTO runs (id, vendor_id, attempt, status, payload, started_at) VALUES (?,?,?,?,?,?)",
            (rid, vendor_id, attempt, "RUNNING", json.dumps(payload), now()),
        )
    return rid, attempt


def finish_run(rid: str, status: str, outcome: str | None, reasons: list, summary: str, duration_ms: int) -> None:
    with _lock, conn() as c:
        c.execute(
            "UPDATE runs SET status=?, outcome=?, reasons=?, summary=?, finished_at=?, duration_ms=? WHERE id=?",
            (status, outcome, json.dumps(reasons), summary, now(), duration_ms, rid),
        )


def _run_row(r: dict) -> dict:
    r["payload"] = json.loads(r["payload"]) if r.get("payload") else None
    r["reasons"] = json.loads(r["reasons"]) if r.get("reasons") else []
    return r


def get_run(rid: str) -> dict | None:
    with conn() as c:
        rows = _rows(
            c,
            "SELECT r.*, v.company_name, v.country, v.status AS vendor_status FROM runs r "
            "JOIN vendors v ON v.id = r.vendor_id WHERE r.id=?",
            (rid,),
        )
    return _run_row(rows[0]) if rows else None


def list_runs(outcome: str | None = None, vendor_id: str | None = None, limit: int = 200) -> list[dict]:
    sql = ("SELECT r.id, r.vendor_id, r.attempt, r.status, r.outcome, r.reasons, r.summary, r.started_at, "
           "r.duration_ms, v.company_name, v.country FROM runs r JOIN vendors v ON v.id = r.vendor_id")
    where, args = [], []
    if outcome:
        where.append("r.outcome=?")
        args.append(outcome)
    if vendor_id:
        where.append("r.vendor_id=?")
        args.append(vendor_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY r.started_at DESC LIMIT ?"
    args.append(limit)
    with conn() as c:
        rows = _rows(c, sql, args)
    for r in rows:
        r["reasons"] = json.loads(r["reasons"]) if r.get("reasons") else []
    return rows


# ---- events / outbox -----------------------------------------------------------------------
def add_event(run_id: str, type_: str, stage: str | None, data: dict) -> None:
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO events (run_id, ts, type, stage, data) VALUES (?,?,?,?,?)",
            (run_id, now(), type_, stage, json.dumps(data)),
        )


def events_after(run_id: str, last_id: int) -> list[dict]:
    with conn() as c:
        rows = _rows(c, "SELECT * FROM events WHERE run_id=? AND id>? ORDER BY id", (run_id, last_id))
    for r in rows:
        r["data"] = json.loads(r["data"])
    return rows


def add_outbox(vendor_id: str, run_id: str, to: str, subject: str, body: str, generated_by: str) -> None:
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO outbox (vendor_id, run_id, to_email, subject, body, generated_by, created_at) VALUES (?,?,?,?,?,?,?)",
            (vendor_id, run_id, to, subject, body, generated_by, now()),
        )


def vendor_outbox(vendor_id: str) -> list[dict]:
    with conn() as c:
        return _rows(c, "SELECT * FROM outbox WHERE vendor_id=? ORDER BY id DESC", (vendor_id,))


# ---- stats ---------------------------------------------------------------------------------
def stats() -> dict:
    with conn() as c:
        by = {r["outcome"]: r["n"] for r in _rows(c, "SELECT outcome, COUNT(*) n FROM runs WHERE status='DONE' GROUP BY outcome")}
        total = c.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        avg = c.execute("SELECT AVG(duration_ms) FROM runs WHERE status='DONE'").fetchone()[0]
        since = (datetime.now(timezone.utc) - timedelta(days=13)).date().isoformat()
        daily = _rows(c, "SELECT substr(started_at,1,10) d, COUNT(*) n FROM runs WHERE substr(started_at,1,10) >= ? GROUP BY d", (since,))
    return {
        "total": total,
        "approved": by.get("APPROVED", 0),
        "pending": by.get("PENDING", 0),
        "rejected": by.get("REJECTED", 0),
        "avg_ms": int(avg) if avg else 0,
        "daily": daily,
    }
