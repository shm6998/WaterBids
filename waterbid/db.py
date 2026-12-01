"""SQLite persistence for notices, the watchlist, deadline events, and monitor runs.

The schema is backward compatible with databases created by WaterBid 2.x.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from waterbid import config
from waterbid.validation import parse_date

SCHEMA = """
CREATE TABLE IF NOT EXISTS notices (
    source      TEXT NOT NULL,
    notice_id   TEXT NOT NULL,
    payload     TEXT NOT NULL,
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (source, notice_id)
);

CREATE TABLE IF NOT EXISTS refreshes (
    source        TEXT PRIMARY KEY,
    last_success  TEXT NOT NULL,
    records       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS watchlist (
    source     TEXT NOT NULL,
    notice_id  TEXT NOT NULL,
    payload    TEXT NOT NULL,
    saved_at   TEXT NOT NULL,
    PRIMARY KEY (source, notice_id)
);

CREATE TABLE IF NOT EXISTS deadline_events (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    source             TEXT NOT NULL,
    notice_id          TEXT NOT NULL,
    title              TEXT,
    previous_deadline  TEXT NOT NULL,
    current_deadline   TEXT NOT NULL,
    detected_at        TEXT NOT NULL,
    notified           INTEGER NOT NULL DEFAULT 0,
    UNIQUE (source, notice_id, previous_deadline, current_deadline)
);

CREATE TABLE IF NOT EXISTS monitor_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       TEXT NOT NULL,
    stage        TEXT NOT NULL,
    succeeded    INTEGER NOT NULL,
    summary      TEXT,
    finished_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notices_source_fetched ON notices (source, fetched_at);
CREATE INDEX IF NOT EXISTS idx_events_pending ON deadline_events (notified);
CREATE INDEX IF NOT EXISTS idx_monitor_runs_run ON monitor_runs (run_id);
"""

# Watchlist payload fields the monitor is allowed to rewrite.
METADATA_FIELDS = {"Source deadline", "Source deadline checked"}

_initialized: set[Path] = set()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a connection, create the schema on first use, and commit on success."""
    path = Path(db_path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    try:
        con.execute("PRAGMA busy_timeout = 10000")
        if path not in _initialized:
            # WAL lets the web app read while the scheduled monitor is writing.
            con.execute("PRAGMA journal_mode = WAL")
            con.executescript(SCHEMA)
            _initialized.add(path)
        with con:
            yield con
    finally:
        con.close()


# ---------------------------------------------------------------- notices

@dataclass(frozen=True)
class StoreResult:
    saved: int
    skipped: int


def store_notices(source: str, records: Iterable[dict],
                  key_for: Callable[[dict], str | None]) -> StoreResult:
    """Upsert raw source records. Records without a stable ID are skipped.

    Existing records are never deleted; a refresh only adds or updates.
    """
    now = utc_now()
    saved = skipped = 0
    with connect() as con:
        for record in records:
            key = key_for(record) if isinstance(record, dict) else None
            if not key:
                skipped += 1
                continue
            con.execute(
                """
                INSERT INTO notices (source, notice_id, payload, fetched_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (source, notice_id)
                DO UPDATE SET payload = excluded.payload, fetched_at = excluded.fetched_at
                """,
                (source, key, json.dumps(record, ensure_ascii=False), now),
            )
            saved += 1
        if saved:
            con.execute(
                """
                INSERT INTO refreshes (source, last_success, records) VALUES (?, ?, ?)
                ON CONFLICT (source)
                DO UPDATE SET last_success = excluded.last_success, records = excluded.records
                """,
                (source, now, saved),
            )
    return StoreResult(saved, skipped)


def load_notices(source: str, limit: int | None = None) -> list[dict]:
    with connect() as con:
        rows = con.execute(
            "SELECT payload FROM notices WHERE source = ? ORDER BY fetched_at DESC LIMIT ?",
            (source, -1 if limit is None else limit),
        ).fetchall()
    return [json.loads(payload) for (payload,) in rows]


def load_notice_rows(source: str) -> list[tuple[str, dict, str]]:
    """Return ``(notice_id, payload, fetched_at)`` for every stored notice."""
    with connect() as con:
        rows = con.execute(
            "SELECT notice_id, payload, fetched_at FROM notices WHERE source = ?", (source,)
        ).fetchall()
    return [(notice_id, json.loads(payload), fetched_at) for notice_id, payload, fetched_at in rows]


def data_version(source: str) -> tuple[int, str | None]:
    """Changes whenever a source's stored notices change; used as a cache key."""
    with connect() as con:
        count, newest = con.execute(
            "SELECT COUNT(*), MAX(fetched_at) FROM notices WHERE source = ?", (source,)
        ).fetchone()
    return count, newest


def source_stats() -> dict[str, dict]:
    """Stored record count and last successful refresh for each source."""
    with connect() as con:
        counts = dict(con.execute("SELECT source, COUNT(*) FROM notices GROUP BY source").fetchall())
        refreshes = con.execute("SELECT source, last_success, records FROM refreshes").fetchall()
    stats = {source: {"count": count, "last_success": None, "records": 0} for source, count in counts.items()}
    for source, last_success, records in refreshes:
        entry = stats.setdefault(source, {"count": 0})
        entry.update(last_success=last_success, records=records)
    return stats


# -------------------------------------------------------------- watchlist

def save_to_watchlist(record: dict) -> None:
    source = str(record.get("Source") or "").strip()
    notice_id = str(record.get("Notice ID") or "").strip()
    if not source or not notice_id or notice_id.lower() == "not listed":
        raise ValueError("This opportunity has no stable notice ID, so it cannot be tracked.")
    with connect() as con:
        con.execute(
            """
            INSERT INTO watchlist (source, notice_id, payload, saved_at) VALUES (?, ?, ?, ?)
            ON CONFLICT (source, notice_id) DO UPDATE SET payload = excluded.payload
            """,
            (source, notice_id, json.dumps(record, ensure_ascii=False), utc_now()),
        )


def load_watchlist() -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT payload FROM watchlist ORDER BY saved_at DESC").fetchall()
    return [json.loads(payload) for (payload,) in rows]


def remove_from_watchlist(source: str, notice_id: str) -> bool:
    with connect() as con:
        cursor = con.execute("DELETE FROM watchlist WHERE source = ? AND notice_id = ?", (source, notice_id))
    return cursor.rowcount == 1


def update_watchlist_metadata(source: str, notice_id: str, updates: dict) -> bool:
    unsupported = set(updates) - METADATA_FIELDS
    if unsupported:
        raise ValueError(f"Unsupported metadata field(s): {', '.join(sorted(unsupported))}")
    with connect() as con:
        row = con.execute(
            "SELECT payload FROM watchlist WHERE source = ? AND notice_id = ?", (source, notice_id)
        ).fetchone()
        if row is None:
            return False
        record = json.loads(row[0])
        record.update(updates)
        con.execute(
            "UPDATE watchlist SET payload = ? WHERE source = ? AND notice_id = ?",
            (json.dumps(record, ensure_ascii=False), source, notice_id),
        )
    return True


PIPELINE_STATUSES = ("Reviewing", "Preparing bid", "Submitted", "Won", "Lost", "Not pursuing")
MAX_NOTES_LENGTH = 2000


def update_watchlist_tracking(source: str, notice_id: str, status: str, notes: str) -> bool:
    """Save the user's bid status and notes for a tracked opportunity."""
    if status not in PIPELINE_STATUSES:
        raise ValueError(f"Choose a valid status ({', '.join(PIPELINE_STATUSES)}).")
    notes = str(notes or "").strip()
    if len(notes) > MAX_NOTES_LENGTH:
        raise ValueError(f"Notes are limited to {MAX_NOTES_LENGTH:,} characters.")
    with connect() as con:
        row = con.execute(
            "SELECT payload FROM watchlist WHERE source = ? AND notice_id = ?", (source, notice_id)
        ).fetchone()
        if row is None:
            return False
        record = json.loads(row[0])
        record.update({"Pipeline status": status, "Notes": notes, "Tracking updated": utc_now()})
        con.execute(
            "UPDATE watchlist SET payload = ? WHERE source = ? AND notice_id = ?",
            (json.dumps(record, ensure_ascii=False), source, notice_id),
        )
    return True


# -------------------------------------------------------- deadline events

@dataclass(frozen=True)
class DeadlineChange:
    event_created: bool
    baseline_advanced: bool


def record_deadline_change(source: str, notice_id: str, title: str | None,
                           previous_deadline: str, current_deadline: str) -> DeadlineChange:
    """Log a deadline change and advance the watchlist baseline atomically.

    The baseline only moves if it still equals ``previous_deadline``, so a
    concurrent or repeated run cannot skip over an intermediate change. Both
    writes share one transaction: a crash cannot leave an event without its
    baseline update or the reverse.
    """
    new_due = parse_date(current_deadline)
    if new_due is None:
        raise ValueError(f"Source deadline {current_deadline!r} is not a valid date.")

    with connect() as con:
        cursor = con.execute(
            """
            INSERT OR IGNORE INTO deadline_events
                (source, notice_id, title, previous_deadline, current_deadline, detected_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (source, notice_id, title, previous_deadline, current_deadline, utc_now()),
        )
        event_created = cursor.rowcount == 1

        row = con.execute(
            "SELECT payload FROM watchlist WHERE source = ? AND notice_id = ?", (source, notice_id)
        ).fetchone()
        baseline_advanced = False
        if row is not None:
            record = json.loads(row[0])
            if record.get("Source deadline") == previous_deadline:
                record["Source deadline"] = current_deadline
                record["Source deadline checked"] = utc_now()
                record["Due date"] = new_due.isoformat()
                cursor = con.execute(
                    "UPDATE watchlist SET payload = ? WHERE source = ? AND notice_id = ? AND payload = ?",
                    (json.dumps(record, ensure_ascii=False), source, notice_id, row[0]),
                )
                baseline_advanced = cursor.rowcount == 1

    return DeadlineChange(event_created, baseline_advanced)


def pending_events() -> list[dict]:
    with connect() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT id, source, notice_id, title, previous_deadline, current_deadline, detected_at
            FROM deadline_events WHERE notified = 0 ORDER BY detected_at, id
            """
        ).fetchall()
    return [dict(row) for row in rows]


def recent_events(limit: int = 50) -> list[dict]:
    with connect() as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT id, source, notice_id, title, previous_deadline, current_deadline, detected_at, notified
            FROM deadline_events ORDER BY detected_at DESC, id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_event_notified(event_id: int) -> bool:
    with connect() as con:
        cursor = con.execute("UPDATE deadline_events SET notified = 1 WHERE id = ? AND notified = 0", (event_id,))
    return cursor.rowcount == 1


def event_counts() -> dict[str, int]:
    with connect() as con:
        total, pending = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(notified = 0), 0) FROM deadline_events"
        ).fetchone()
    return {"total": total, "pending": pending}


# ----------------------------------------------------------- monitor runs

def record_monitor_stage(run_id: str, stage: str, succeeded: bool, summary: str) -> None:
    with connect() as con:
        con.execute(
            "INSERT INTO monitor_runs (run_id, stage, succeeded, summary, finished_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, stage, int(succeeded), summary, utc_now()),
        )


def last_monitor_run() -> list[dict]:
    """Stages of the most recent monitor run, in execution order."""
    with connect() as con:
        con.row_factory = sqlite3.Row
        latest = con.execute("SELECT run_id FROM monitor_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest is None:
            return []
        rows = con.execute(
            "SELECT stage, succeeded, summary, finished_at FROM monitor_runs WHERE run_id = ? ORDER BY id",
            (latest["run_id"],),
        ).fetchall()
    return [dict(row) for row in rows]
