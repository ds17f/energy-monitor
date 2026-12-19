"""Fetch recent hourly data from SRP and upsert it. Run: python -m energy_monitor.update"""
import os
import sys
import threading
from datetime import timedelta

from . import db
from .config import load_config, now_local

REQUIRED_ENV = ("SRP_USERNAME", "SRP_PASSWORD", "SRP_ACCOUNT_ID")
LOOKBACK_DAYS = 3        # SRP corrects recent hours late
EMPTY_DB_DAYS = 30       # first fetch into an empty database
_lock = threading.Lock()


def is_running() -> bool:
    return _lock.locked()


def _stamp() -> str:
    return now_local().isoformat(timespec="seconds")


def run_update(db_path, trigger: str = "cli") -> dict:
    """Run one update. Return {"status", "rows", "message", ...}. Never raises."""
    if not _lock.acquire(blocking=False):
        return {"status": "busy", "rows": 0, "message": "An update is already running."}
    conn = None
    run_id = None
    try:
        db.init_db(db_path)
        conn = db.connect(db_path)
        run_id = db.start_run(conn, _stamp(), trigger)
        status, rows, msg, start, end = "error", 0, "", None, None
        try:
            missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
            if missing:
                status = "no_credentials"
                msg = "Missing environment variables: " + ", ".join(missing)
            else:
                # Lazy import: the app runs without this module or without credentials.
                from energy_monitor.srp_client import SrpAuthError, client_from_env
                yesterday = now_local().date() - timedelta(days=1)
                last = db.latest_day(conn)
                if last:
                    start_d = min(yesterday, _d(last) - timedelta(days=LOOKBACK_DAYS))
                else:
                    start_d = yesterday - timedelta(days=EMPTY_DB_DAYS)
                start, end = start_d.isoformat(), yesterday.isoformat()
                try:
                    client = client_from_env()
                    fetched = client.fetch_hourly(start_d, yesterday)
                except SrpAuthError as e:
                    status, msg = "auth_error", f"SRP login failed: {e}"
                else:
                    rows = db.upsert_readings(conn, fetched, "srp", _stamp())
                    status, msg = "ok", f"Fetched {start} to {end}."
        except Exception as e:  # keep the scheduler alive; log the reason
            status, msg = "error", f"{type(e).__name__}: {e}"
        db.finish_run(conn, run_id, _stamp(), status, rows, msg, start, end)
        return {"status": status, "rows": rows, "message": msg, "start": start, "end": end}
    finally:
        if conn:
            conn.close()
        _lock.release()


def _d(day: str):
    from datetime import date
    return date.fromisoformat(day)


def main(argv=None) -> int:
    cfg = load_config()
    res = run_update(cfg.db_path, "cli")
    print(f"{res['status']}: {res['message']} ({res['rows']} rows)")
    return 0 if res["status"] in ("ok",) else 1


if __name__ == "__main__":
    sys.exit(main())
