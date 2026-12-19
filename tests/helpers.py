import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from energy_monitor import db


def tmp_db():
    d = tempfile.mkdtemp()
    path = Path(d) / "energy.db"
    db.init_db(path)
    return path


def make_rows(start: str, ndays: int, fn=lambda d, h: 1.0, cost=0.1):
    out = []
    d0 = date.fromisoformat(start)
    for i in range(ndays):
        d = d0 + timedelta(days=i)
        for h in range(24):
            out.append({"hour": datetime(d.year, d.month, d.day, h).isoformat(),
                        "kwh": fn(d, h), "cost": cost})
    return out
