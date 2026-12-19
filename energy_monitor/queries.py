"""Aggregation queries. Heavy work (sums, averages, rolling means) runs in SQL."""
import calendar
from datetime import date, timedelta

from . import db, plans

DAYTYPES = ("all", "weekday", "weekend")
_DT_SQL = {
    "all": "",
    "weekday": " AND strftime('%w', day) BETWEEN '1' AND '5'",
    "weekend": " AND strftime('%w', day) IN ('0', '6')",
}


def _dt(daytype):
    if daytype not in _DT_SQL:
        raise ValueError(f"daytype must be one of {DAYTYPES}")
    return _DT_SQL[daytype]


def shift_year(day: str, years: int = -1) -> str:
    d = date.fromisoformat(day)
    try:
        return d.replace(year=d.year + years).isoformat()
    except ValueError:  # Feb 29
        return d.replace(year=d.year + years, day=28).isoformat()


def add_days(day: str, n: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def status_info(conn) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) n, MIN(day) first_day, MAX(day) last_day, MAX(hour) last_hour FROM readings"
    ).fetchone()
    full = conn.execute("SELECT MAX(day) FROM full_readings").fetchone()[0]
    return {"rows": row["n"], "first_day": row["first_day"], "last_day": row["last_day"],
            "last_hour": row["last_hour"], "data_through": full}


def data_end(conn) -> str | None:
    return conn.execute("SELECT MAX(day) FROM full_readings").fetchone()[0]


def daily(conn, start: str, end: str) -> list[dict]:
    """Daily kWh with a 7-day rolling mean. Only complete days."""
    rows = conn.execute(
        """WITH d AS (
             SELECT day, SUM(kwh) kwh, SUM(cost) cost, COUNT(cost) nc
             FROM full_readings WHERE day BETWEEN date(?, '-6 days') AND ? GROUP BY day),
           r AS (
             SELECT day, kwh, CASE WHEN nc = 24 THEN cost END cost,
                    AVG(kwh) OVER (ORDER BY julianday(day)
                                   RANGE BETWEEN 6 PRECEDING AND CURRENT ROW) roll
             FROM d)
           SELECT day, kwh, cost, roll FROM r WHERE day >= ? ORDER BY day""",
        (start, end, start),
    ).fetchall()
    return [{"day": r["day"], "kwh": round(r["kwh"], 3),
             "cost": None if r["cost"] is None else round(r["cost"], 2),
             "roll7": round(r["roll"], 3)} for r in rows]


def monthly(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT substr(day, 1, 7) month, SUM(kwh) kwh, COUNT(DISTINCT day) days,
                  SUM(cost) cost, COUNT(cost) nc, COUNT(*) n
           FROM full_readings GROUP BY month ORDER BY month"""
    ).fetchall()
    out = []
    for r in rows:
        y, m = int(r["month"][:4]), int(r["month"][5:])
        dim = calendar.monthrange(y, m)[1]
        out.append({"month": r["month"], "kwh": round(r["kwh"], 2), "days": r["days"],
                    "days_in_month": dim, "kwh_per_day": round(r["kwh"] / r["days"], 3),
                    "cost": round(r["cost"], 2) if r["nc"] == r["n"] else None})
    return out


def profile(conn, start: str, end: str, daytype: str = "all") -> dict:
    """Average kWh for each hour of the day over a date range."""
    rows = conn.execute(
        f"""SELECT hr, AVG(kwh) avg, COUNT(DISTINCT day) days FROM full_readings
            WHERE day BETWEEN ? AND ?{_dt(daytype)} GROUP BY hr ORDER BY hr""",
        (start, end),
    ).fetchall()
    avg = [None] * 24
    days = 0
    for r in rows:
        avg[r["hr"]] = round(r["avg"], 4)
        days = max(days, r["days"])
    return {"start": start, "end": end, "daytype": daytype, "days": days, "avg_kwh": avg}


def hourly(conn, start: str, end: str) -> dict:
    """Hourly series (column form, small payload). Includes a day in progress."""
    rows = conn.execute(
        "SELECT hour, kwh, cost FROM readings WHERE day BETWEEN ? AND ? ORDER BY hour",
        (start, end),
    ).fetchall()
    return {"start": start, "end": end, "hour": [r["hour"] for r in rows],
            "kwh": [r["kwh"] for r in rows], "cost": [r["cost"] for r in rows]}


def _groups(conn, start, end, daytype="all"):
    """Usage grouped by (month, weekday-not-holiday, hour). Input for plan pricing."""
    years = range(int(start[:4]), int(end[:4]) + 1)
    hol = sorted(set().union(*(plans.holidays(y) for y in years)))
    ph = ",".join("?" * len(hol))
    rows = conn.execute(
        f"""SELECT CAST(substr(day, 6, 2) AS INTEGER) m,
                   CASE WHEN day IN ({ph}) THEN 0
                        WHEN strftime('%w', day) IN ('0', '6') THEN 0 ELSE 1 END wk,
                   hr, SUM(kwh) kwh
            FROM full_readings WHERE day BETWEEN ? AND ?{_dt(daytype)}
            GROUP BY m, wk, hr""",
        (*hol, start, end),
    ).fetchall()
    return [(r["m"], bool(r["wk"]), r["hr"], r["kwh"]) for r in rows]


def _plan_costs(groups):
    return {p: plans.cost(p, groups) for p in plans.RATES}


def shares(groups) -> dict:
    total = sum(g[3] for g in groups)
    if total <= 0:
        return {"super_offpeak": None, "onpeak": None}
    sup = sum(k for m, wk, h, k in groups if h in plans.SUPER_HOURS)
    on = sum(k for m, wk, h, k in groups if wk and h in plans.ONPEAK_HOURS)
    return {"super_offpeak": sup / total, "onpeak": on / total}


def window_stats(conn, start: str, end: str, daytype: str = "all") -> dict:
    """Everything the tiles and the before/after view need for one window."""
    prof = profile(conn, start, end, daytype)
    tot = conn.execute(
        f"""SELECT SUM(kwh) kwh, SUM(cost) cost, COUNT(cost) nc, COUNT(*) n,
                   COUNT(DISTINCT day) days
            FROM full_readings WHERE day BETWEEN ? AND ?{_dt(daytype)}""",
        (start, end),
    ).fetchone()
    days = tot["days"] or 0
    out = {"start": start, "end": end, "days": days, "avg_kwh_per_day": None,
           "avg_kwh_by_hour": prof["avg_kwh"], "super_offpeak_share": None,
           "onpeak_share": None, "actual_cost_per_day": None,
           "plan_cost_per_day": {p: None for p in plans.RATES}}
    if not days:
        return out
    g = _groups(conn, start, end, daytype)
    sh = shares(g)
    out.update(
        avg_kwh_per_day=round(tot["kwh"] / days, 3),
        super_offpeak_share=round(sh["super_offpeak"], 4),
        onpeak_share=round(sh["onpeak"], 4),
        actual_cost_per_day=round(tot["cost"] / days, 3) if tot["nc"] == tot["n"] else None,
        plan_cost_per_day={p: round(c / days, 3) for p, c in _plan_costs(g).items()},
    )
    return out


def compare(conn, event_date: str, days: int = 30, daytype: str = "all") -> dict:
    """Window before an event vs window from the event on, plus same dates last year."""
    end = data_end(conn)
    b_start, b_end = add_days(event_date, -days), add_days(event_date, -1)
    a_start = event_date
    a_end = add_days(event_date, days - 1)
    if end and a_end > end:
        a_end = end
    after = window_stats(conn, a_start, a_end, daytype)
    before = window_stats(conn, b_start, b_end, daytype)
    res = {"event_date": event_date, "window_days": days, "daytype": daytype,
           "before": before, "after": after,
           "before_last_year": window_stats(conn, shift_year(b_start), shift_year(b_end), daytype),
           "after_last_year": window_stats(conn, shift_year(a_start), shift_year(a_end), daytype)}
    bk, ak = before["avg_kwh_per_day"], after["avg_kwh_per_day"]
    res["delta_kwh_per_day"] = None if bk is None or ak is None else round(ak - bk, 3)
    res["delta_pct"] = None if not bk or ak is None else round((ak - bk) / bk * 100, 2)
    return res


def summary(conn, events: list[dict]) -> dict:
    """Header tiles: last 7 days vs last year and vs 30 days before the latest event."""
    end = data_end(conn)
    if not end:
        return {"data_end": None}
    start = add_days(end, -6)
    cur = window_stats(conn, start, end)
    ly = window_stats(conn, shift_year(start), shift_year(end))
    ev = None
    for e in reversed(events):  # latest event on or before the end of the data
        if e["date"] <= end:
            ev = e
            break
    ev_out = None
    if ev:
        ev_out = {"event": ev,
                  "before30": window_stats(conn, add_days(ev["date"], -30), add_days(ev["date"], -1))}
    return {"data_end": end, "last7": cur, "last7_last_year": ly, "event": ev_out}


def cost_monthly(conn) -> list[dict]:
    """Billed cost per month, plus the same usage priced on E-23 and E-28."""
    rows = conn.execute(
        """SELECT substr(day, 1, 7) month, MIN(day) d0, MAX(day) d1 FROM full_readings
           GROUP BY month ORDER BY month"""
    ).fetchall()
    out = []
    mo = {m["month"]: m for m in monthly(conn)}
    for r in rows:
        g = _groups(conn, r["d0"], r["d1"])
        c = _plan_costs(g)
        m = mo[r["month"]]
        out.append({"month": r["month"], "days": m["days"], "kwh": m["kwh"],
                    "actual_cost": m["cost"],
                    "E-23": round(c["E-23"], 2), "E-28": round(c["E-28"], 2)})
    return out
