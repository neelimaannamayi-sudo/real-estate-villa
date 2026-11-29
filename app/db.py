"""Tiny SQLite CRM: leads, interactions, opt-outs."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import settings

STATUSES = [
    "new",            # just captured, consent recorded
    "contacted",      # first call/message made
    "interested",     # wants details / brochure
    "visit_booked",   # site visit scheduled
    "visited",        # came to site
    "negotiation",    # price/unit discussion with sales team
    "won",            # booked a villa
    "lost",           # not interested / bought elsewhere
    "do_not_contact", # opted out or on DND without consent
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, phone TEXT UNIQUE, email TEXT,
  source TEXT, budget TEXT, preferred_config TEXT, language TEXT DEFAULT 'English',
  consent_text TEXT, consent_at TEXT, consent_source TEXT,
  status TEXT DEFAULT 'new', notes TEXT DEFAULT '',
  site_visit_at TEXT, attempts INTEGER DEFAULT 0,
  next_followup_at TEXT, last_contact_at TEXT,
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS interactions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id INTEGER, channel TEXT, direction TEXT, content TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS optouts (phone TEXT PRIMARY KEY, reason TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS call_sessions (
  call_sid TEXT PRIMARY KEY, lead_id INTEGER, transcript TEXT DEFAULT '[]', direction TEXT DEFAULT 'outbound', created_at TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conn():
    c = sqlite3.connect(settings.DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.executescript(SCHEMA)


def normalize_phone(phone: str) -> str:
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    if digits.startswith("0") and len(digits) == 11:
        digits = "91" + digits[1:]
    return "+" + digits


def upsert_lead(*, name, phone, source, consent_text, consent_source, email="", budget="",
                preferred_config="", language="English", notes="") -> int:
    phone = normalize_phone(phone)
    ts = now()
    # Instant callback happens in followup.contact_now; the scheduler is a backup 5 minutes later.
    backup_ts = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(timespec="seconds")
    with conn() as c:
        row = c.execute("SELECT id FROM leads WHERE phone=?", (phone,)).fetchone()
        if row:
            c.execute("UPDATE leads SET updated_at=?, notes=notes || ? WHERE id=?",
                      (ts, f"\n[{ts}] re-enquired via {source}", row["id"]))
            return row["id"]
        cur = c.execute(
            """INSERT INTO leads (name, phone, email, source, budget, preferred_config, language,
               consent_text, consent_at, consent_source, notes, next_followup_at, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (name, phone, email, source, budget, preferred_config, language, consent_text, ts,
             consent_source, notes, backup_ts, ts, ts))
        return cur.lastrowid


def get_lead(lead_id: int):
    with conn() as c:
        return c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()


def list_leads(status: str | None = None):
    with conn() as c:
        if status:
            return c.execute("SELECT * FROM leads WHERE status=? ORDER BY updated_at DESC", (status,)).fetchall()
        return c.execute("SELECT * FROM leads ORDER BY updated_at DESC").fetchall()


def update_lead(lead_id: int, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE leads SET {cols} WHERE id=?", (*fields.values(), lead_id))


def log(lead_id: int, channel: str, direction: str, content: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO interactions (lead_id, channel, direction, content, created_at) VALUES (?,?,?,?,?)",
                  (lead_id, channel, direction, content, now()))


def interactions(lead_id: int):
    with conn() as c:
        return c.execute("SELECT * FROM interactions WHERE lead_id=? ORDER BY id", (lead_id,)).fetchall()


def add_optout(phone: str, reason: str) -> None:
    phone = normalize_phone(phone)
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO optouts VALUES (?,?,?)", (phone, reason, now()))
        c.execute("UPDATE leads SET status='do_not_contact', next_followup_at=NULL, updated_at=? WHERE phone=?",
                  (now(), phone))


def is_opted_out(phone: str) -> bool:
    with conn() as c:
        return c.execute("SELECT 1 FROM optouts WHERE phone=?", (normalize_phone(phone),)).fetchone() is not None


def due_followups(at_iso: str):
    with conn() as c:
        return c.execute(
            """SELECT * FROM leads WHERE next_followup_at IS NOT NULL AND next_followup_at <= ?
               AND status NOT IN ('won','lost','do_not_contact') ORDER BY next_followup_at""",
            (at_iso,)).fetchall()
