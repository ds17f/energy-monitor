"""Import the SRP hourly CSV (columns: hour,kwh,cost)."""
import csv
import sys
from pathlib import Path

from . import db
from .config import load_config


def seed_csv(conn, path: Path | str) -> int:
    with open(path, newline="") as fh:
        return db.upsert_readings(conn, csv.DictReader(fh), "csv")


def seed_if_empty(db_path, csv_path) -> int:
    """Seed on first start. Return rows imported (0 if not needed)."""
    if not csv_path or not Path(csv_path).is_file():
        return 0
    db.init_db(db_path)
    conn = db.connect(db_path)
    try:
        if db.count_rows(conn) > 0:
            return 0
        return seed_csv(conn, csv_path)
    finally:
        conn.close()


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("Usage: python -m energy_monitor.seed path/to/srp-hourly-kwh.csv")
        return 2
    cfg = load_config()
    db.init_db(cfg.db_path)
    conn = db.connect(cfg.db_path)
    try:
        n = seed_csv(conn, argv[0])
        print(f"Imported {n} rows into {cfg.db_path}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
