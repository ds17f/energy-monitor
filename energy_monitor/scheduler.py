"""Daily update thread."""
import logging
import threading
from datetime import datetime, timedelta

from . import update
from .config import app_tz, now_local

log = logging.getLogger("energy_monitor")


def parse_hhmm(text: str) -> tuple[int, int]:
    h, m = text.strip().split(":")
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(f"bad UPDATE_AT: {text!r}")
    return h, m


def next_run(now: datetime, at: str) -> datetime:
    """Next local time of day HH:MM strictly after now."""
    h, m = parse_hhmm(at)
    cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if cand <= now:
        cand = (cand + timedelta(days=1)).replace(hour=h, minute=m)
    return cand


class Scheduler:
    def __init__(self, db_path, at: str):
        parse_hhmm(at)
        self.db_path, self.at = db_path, at
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="updater", daemon=True)
        self.next_at: datetime | None = None

    def start(self):
        self.thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            self.next_at = next_run(now_local(), self.at)
            wait = (self.next_at - now_local()).total_seconds()
            if self._stop.wait(max(wait, 1)):
                return
            log.info("Scheduled update starts")
            res = update.run_update(self.db_path, "scheduler")
            log.info("Scheduled update: %s %s", res["status"], res["message"])
