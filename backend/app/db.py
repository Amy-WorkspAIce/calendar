"""SQLite storage: calendars, events, people's settings, reminders sent, and activity.

``calendars.owner`` is the account a calendar belongs to (``@owner`` for the install's owner and
the app key). ``kind`` is 'own' (events kept here) or 'subscription' (read-only, fetched from an
ICS address into ``body``). Sharing with people is in the identity database (``shares``, item
type 'calendar'), as in the other apps. ``free_busy`` says whether the calendar's events count
when someone else asks when its owner is busy. ``feed_token`` is the private address of the
calendar's ICS feed, for a phone or another calendar app (None: no feed).

An event's ``start``/``end`` are wall-clock times in ``tz`` (``YYYY-MM-DDTHH:MM``), or dates for
all-day events (``end`` is the day after the last day, as in ICS). ``rrule`` is an RFC 5545
rule; ``exdates`` lists the occurrences (by their original start) that were removed or moved. A
moved or changed single occurrence is its own event with ``recurrence_of`` (the series) and
``recurrence_start`` (the occurrence it replaces). ``attendees`` are suite accounts invited, each
with their answer.

``activity`` keeps a snapshot of what a change touched before it happened, so it can be undone.
"""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS calendars (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    name TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'own',
    url TEXT NOT NULL DEFAULT '',
    body TEXT,
    fetched_at REAL,
    error TEXT,
    free_busy INTEGER NOT NULL DEFAULT 1,
    feed_token TEXT UNIQUE,
    position INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS calendars_by_owner ON calendars(owner, position);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    calendar_id TEXT NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    uid TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    all_day INTEGER NOT NULL DEFAULT 0,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    tz TEXT NOT NULL DEFAULT 'UTC',
    rrule TEXT NOT NULL DEFAULT '',
    exdates TEXT NOT NULL DEFAULT '[]',
    recurrence_of TEXT,
    recurrence_start TEXT,
    reminders TEXT NOT NULL DEFAULT '[]',
    attendees TEXT NOT NULL DEFAULT '[]',
    busy INTEGER NOT NULL DEFAULT 1,
    first_utc REAL NOT NULL DEFAULT 0,
    last_utc REAL,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_calendar ON events(calendar_id, first_utc);
CREATE INDEX IF NOT EXISTS events_by_uid ON events(calendar_id, uid);
CREATE TABLE IF NOT EXISTS invitations (
    event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    username TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (event_id, username)
);
CREATE INDEX IF NOT EXISTS invitations_by_person ON invitations(username);
CREATE TABLE IF NOT EXISTS person_settings (
    owner TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders_sent (
    event_id TEXT NOT NULL,
    occurrence TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    username TEXT NOT NULL,
    at REAL NOT NULL,
    PRIMARY KEY (event_id, occurrence, minutes, username)
);
CREATE TABLE IF NOT EXISTS activity (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    by TEXT NOT NULL,
    action TEXT NOT NULL,
    summary TEXT NOT NULL,
    calendar_ids TEXT NOT NULL,
    event_ids TEXT NOT NULL,
    before TEXT,
    at REAL NOT NULL,
    undone INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS activity_by_owner ON activity(owner, at);
"""

UNDO_LIMIT = 5000


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def now() -> float:
    return time.time()


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def rows(self, sql: str, params: tuple | list | dict = ()) -> list[dict]:
        with self.connect() as db:
            return [dict(r) for r in db.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list | dict = ()) -> dict | None:
        with self.connect() as db:
            row = db.execute(sql, params).fetchone()
        return dict(row) if row else None

    def run(self, sql: str, params: tuple | list | dict = ()) -> int:
        with self.connect() as db:
            return db.execute(sql, params).rowcount

    def insert(self, table: str, row: dict) -> None:
        with self.connect() as db:
            _insert(db, table, row)

    def update(self, table: str, rid: str, fields: dict) -> None:
        if fields:
            sets = ", ".join(f"{k} = :{k}" for k in fields)
            self.run(f"UPDATE {table} SET {sets} WHERE id = :_id", {**fields, "_id": rid})

    def calendar(self, calendar_id: str) -> dict | None:
        return self.one("SELECT * FROM calendars WHERE id = ?", (calendar_id,))

    def event(self, event_id: str) -> dict | None:
        return self.one("SELECT * FROM events WHERE id = ?", (event_id,))

    def snapshot(self, calendar_ids: list[str], event_ids: list[str]) -> dict | None:
        """These calendars (with all their events) and these events, to put back on undo; None
        when that is too much to keep."""
        cids = list(dict.fromkeys(calendar_ids))
        eids = list(dict.fromkeys(event_ids))
        out: dict = {"calendars": [], "events": [], "invitations": []}
        if cids:
            marks = ",".join("?" * len(cids))
            out["calendars"] = self.rows(f"SELECT * FROM calendars WHERE id IN ({marks})", cids)
            out["events"] += self.rows(f"SELECT * FROM events WHERE calendar_id IN ({marks})", cids)
        for chunk in range(0, len(eids), 500):
            part = eids[chunk : chunk + 500]
            marks = ",".join("?" * len(part))
            out["events"] += self.rows(f"SELECT * FROM events WHERE id IN ({marks})", part)
        seen: set[str] = set()
        out["events"] = [e for e in out["events"] if not (e["id"] in seen or seen.add(e["id"]))]
        if len(out["events"]) > UNDO_LIMIT:
            return None
        ids = [e["id"] for e in out["events"]]
        for chunk in range(0, len(ids), 500):
            part = ids[chunk : chunk + 500]
            marks = ",".join("?" * len(part))
            out["invitations"] += self.rows(
                f"SELECT * FROM invitations WHERE event_id IN ({marks})", part
            )
        return out

    def restore(self, calendar_ids: list[str], event_ids: list[str], before: dict) -> None:
        """Put these calendars and events back as ``before`` had them; ones it doesn't have are
        removed."""
        with self.connect() as db:
            for cid in calendar_ids:
                db.execute("DELETE FROM calendars WHERE id = ?", (cid,))
            for eid in event_ids:
                db.execute("DELETE FROM events WHERE id = ?", (eid,))
            for row in before["calendars"]:
                _insert(db, "calendars", row)
            for row in before["events"]:
                if db.execute(
                    "SELECT 1 FROM calendars WHERE id = ?", (row["calendar_id"],)
                ).fetchone():
                    db.execute("DELETE FROM events WHERE id = ?", (row["id"],))
                    _insert(db, "events", row)
            for row in before["invitations"]:
                if db.execute("SELECT 1 FROM events WHERE id = ?", (row["event_id"],)).fetchone():
                    db.execute(
                        "INSERT OR IGNORE INTO invitations VALUES (?, ?)",
                        (row["event_id"], row["username"]),
                    )

    def log(self, owner: str, by: str, action: str, summary: str, calendar_ids: list[str],
            event_ids: list[str], before: dict | None) -> None:  # fmt: skip
        with self.connect() as db:
            _insert(
                db,
                "activity",
                {
                    "id": new_id(),
                    "owner": owner,
                    "by": by,
                    "action": action,
                    "summary": summary[:300],
                    "calendar_ids": json.dumps(list(dict.fromkeys(calendar_ids))),
                    "event_ids": json.dumps(list(dict.fromkeys(event_ids))),
                    "before": json.dumps(before) if before is not None else None,
                    "at": now(),
                    "undone": 0,
                },
            )
            db.execute(
                "DELETE FROM activity WHERE owner = ? AND id NOT IN "
                "(SELECT id FROM activity WHERE owner = ? ORDER BY at DESC LIMIT 300)",
                (owner, owner),
            )


def _insert(db: sqlite3.Connection, table: str, row: dict) -> None:
    cols = ", ".join(row)
    marks = ", ".join(f":{k}" for k in row)
    db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", row)
