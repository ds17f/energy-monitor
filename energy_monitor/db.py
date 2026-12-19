"""SQLite storage: hourly readings and the update-run log."""
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    hour       TEXT PRIMARY KEY,           -- 'YYYY-MM-DDTHH:00:00', America/Phoenix local
    kwh        REAL NOT NULL,
    cost       REAL,
    source     TEXT NOT NULL CHECK (source IN ('csv', 'srp')),
    updated_at TEXT NOT NULL,
    day        TEXT GENERATED ALWAYS AS (substr(hour, 1, 10)) VIRTUAL,
    hr         INTEGER GENERATED ALWAYS AS (CAST(substr(hour, 12, 2) AS INTEGER)) VIRTUAL
);
CREATE INDEX IF NOT EXISTS readings_day ON readings(day);
-- Only days with all 24 hours. Charts and totals use this, so a day in
-- progress does not look like a low-usage day.
CREATE VIEW IF NOT EXISTS full_readings AS
    SELECT hour, kwh, cost, day, hr FROM readings
    WHERE day IN (SELECT day FROM readings GROUP BY day HAVING COUNT(*) >= 24);
CREATE TABLE IF NOT EXISTS update_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL,             -- running|ok|no_credentials|auth_error|error
    rows        INTEGER NOT NULL DEFAULT 0,
    message     TEXT,
    start_date  TEXT,
    end_date    TEXT,
    trigger     TEXT
);
"""


def connect(path: Path | str, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(path: Path | str) -> None:
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def norm_hour(value: str) -> str:
    """Normalize an ISO timestamp to 'YYYY-MM-DDTHH:00:00'."""
    return datetime.fromisoformat(str(value).strip()).strftime("%Y-%m-%dT%H:00:00")


def upsert_readings(conn: sqlite3.Connection, rows, source: str, now: str | None = None) -> int:
    """Insert or correct hourly rows. A missing new cost keeps the old cost."""
    now = now or datetime.now().isoformat(timespec="seconds")
    data = []
    for r in rows:
        if r.get("kwh") in (None, ""):
            continue
        cost = r.get("cost")
        cost = None if cost in (None, "") else float(cost)
        data.append((norm_hour(r["hour"]), float(r["kwh"]), cost, source, now))
    with conn:
        conn.executemany(
            """INSERT INTO readings (hour, kwh, cost, source, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(hour) DO UPDATE SET
                 kwh = excluded.kwh,
                 cost = COALESCE(excluded.cost, readings.cost),
                 source = excluded.source,
                 updated_at = excluded.updated_at""",
            data,
        )
    return len(data)


def count_rows(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]


def latest_day(conn) -> str | None:
    return conn.execute("SELECT MAX(day) FROM readings").fetchone()[0]


def start_run(conn, started_at: str, trigger: str) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO update_runs (started_at, status, trigger) VALUES (?, 'running', ?)",
            (started_at, trigger),
        )
    return cur.lastrowid


def finish_run(conn, run_id: int, finished_at: str, status: str, rows: int = 0,
               message: str | None = None, start_date=None, end_date=None) -> None:
    with conn:
        conn.execute(
            """UPDATE update_runs SET finished_at=?, status=?, rows=?, message=?,
               start_date=?, end_date=? WHERE id=?""",
            (finished_at, status, rows, message, start_date, end_date, run_id),
        )


def last_run(conn) -> dict | None:
    row = conn.execute("SELECT * FROM update_runs ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None
