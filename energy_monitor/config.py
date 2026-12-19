"""Settings from environment variables."""
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
BASE_DIR = PACKAGE_DIR.parent  # the monitor/ folder
APP_TZ_NAME = os.environ.get("APP_TZ", "America/Phoenix")


def app_tz() -> tzinfo:
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(APP_TZ_NAME)
    except Exception:  # no tz database: Phoenix has no DST, so UTC-7 is exact
        return timezone(timedelta(hours=-7), "MST")


def now_local() -> datetime:
    return datetime.now(app_tz())


@dataclass(frozen=True)
class Config:
    data_dir: Path
    seed_csv: Path | None
    events_file: Path
    update_at: str
    host: str
    port: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "energy.db"


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else Path.cwd() / p


def load_config() -> Config:
    data_dir = os.environ.get("DATA_DIR")
    seed = os.environ.get("SEED_CSV")
    events = os.environ.get("EVENTS_FILE")
    return Config(
        data_dir=_path(data_dir) if data_dir else BASE_DIR / "data-local",
        seed_csv=_path(seed) if seed else None,
        events_file=_path(events) if events else BASE_DIR / "events.json",
        update_at=os.environ.get("UPDATE_AT", "07:00"),
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8080")),
    )
