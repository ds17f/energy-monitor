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


def shares(groups) -> dict:
    """Share of kWh in each plan's super off-peak and on-peak windows."""
    total = sum(g[3] for g in groups)
    out = {}
    for p in plans.PLAN_IDS[1:]:
        if total <= 0:
            out[p] = {"super_offpeak": None, "onpeak": None}
            continue
        sup = sum(k for m, wk, h, k in groups if plans.period(p, wk, h) == "super")
        on = sum(k for m, wk, h, k in groups if plans.period(p, wk, h) == "on")
        out[p] = {"super_offpeak": round(sup / total, 4), "onpeak": round(on / total, 4)}
    return out


def window_stats(conn, start: str, end: str) -> dict:
    """Average kWh per day and plan-window shares for one window of days."""
    tot = conn.execute(
        "SELECT SUM(kwh) kwh, COUNT(DISTINCT day) days FROM full_readings WHERE day BETWEEN ? AND ?",
        (start, end),
    ).fetchone()
    days = tot["days"] or 0
    out = {"start": start, "end": end, "days": days, "avg_kwh_per_day": None,
           "shares": shares([]) if not days else None}
    if days:
        out["avg_kwh_per_day"] = round(tot["kwh"] / days, 3)
        out["shares"] = shares(_groups(conn, start, end))
    return out


def summary(conn) -> dict:
    """Header tiles: last 7 days vs last year, plus plan-window shares for 7 and 30 days."""
    end = data_end(conn)
    if not end:
        return {"data_end": None}
    start = add_days(end, -6)
    return {"data_end": end, "last7": window_stats(conn, start, end),
            "last7_last_year": window_stats(conn, shift_year(start), shift_year(end)),
            "last30": window_stats(conn, add_days(end, -29), end)}


def plans_info(conn) -> dict:
    """Plan definitions and SRP holidays (for the plan overlays)."""
    row = conn.execute("SELECT MIN(day) a, MAX(day) b FROM readings").fetchone()
    y0 = int(row["a"][:4]) if row["a"] else date.today().year
    y1 = max(int(row["b"][:4]) if row["b"] else 0, date.today().year) + 1
    hol = sorted(set().union(*(plans.holidays(y) for y in range(y0, y1 + 1))))
    return {"plans": [plans.plan_info(p) for p in plans.PLAN_IDS], "holidays": hol}


def _month_bounds(month: str):
    y, m = int(month[:4]), int(month[5:])
    return f"{month}-01", f"{month}-{calendar.monthrange(y, m)[1]:02d}"


def demand_kw(conn, start: str, end: str) -> dict:
    """E-16 demand for each calendar month: the mean, over weekdays that are not SRP
    holidays, of the highest hourly kWh (= average kW over 60 minutes) in the on-peak
    hours. Returns {month: (kw, number of days)}."""
    years = range(int(start[:4]), int(end[:4]) + 1)
    hol = sorted(set().union(*(plans.holidays(y) for y in years)))
    on = plans.ONPEAK["E-16"]
    rows = conn.execute(
        f"""SELECT substr(day, 1, 7) month, AVG(mx) kw, COUNT(*) n FROM (
              SELECT day, MAX(kwh) mx FROM full_readings
              WHERE day BETWEEN ? AND ? AND hr >= ? AND hr < ?
                AND strftime('%w', day) BETWEEN '1' AND '5'
                AND day NOT IN ({",".join("?" * len(hol))})
              GROUP BY day)
            GROUP BY month""",
        (start, end, on.start, on.stop, *hol),
    ).fetchall()
    return {r["month"]: (r["kw"], r["n"]) for r in rows}


def _month_groups(conn, start: str, end: str) -> dict:
    """{month: [(month number, weekday-not-holiday, hour, kwh)]} for plan pricing."""
    years = range(int(start[:4]), int(end[:4]) + 1)
    hol = sorted(set().union(*(plans.holidays(y) for y in years)))
    rows = conn.execute(
        f"""SELECT substr(day, 1, 7) month,
                   CASE WHEN day IN ({",".join("?" * len(hol))}) THEN 0
                        WHEN strftime('%w', day) IN ('0', '6') THEN 0 ELSE 1 END wk,
                   hr, SUM(kwh) kwh
            FROM full_readings WHERE day BETWEEN ? AND ?
            GROUP BY month, wk, hr""",
        (*hol, start, end),
    ).fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["month"], []).append((int(r["month"][5:]), bool(r["wk"]), r["hr"], r["kwh"]))
    return out


def comparison_range(conn, spec: str) -> tuple[str, str] | None:
    """Turn a range name into (start, end) days. 12m and 3m use complete calendar
    months. ytd is January to the last full day. A year such as 2025 is that year.
    all is every day with data."""
    st = status_info(conn)
    first, end = st["first_day"], data_end(conn)
    if not end:
        return None
    ey, em = int(end[:4]), int(end[5:7])
    dim = calendar.monthrange(ey, em)[1]
    last_full = (ey, em) if int(end[8:]) == dim else (ey, em - 1) if em > 1 else (ey - 1, 12)
    if spec in ("12m", "3m"):
        n = 12 if spec == "12m" else 3
        idx = last_full[0] * 12 + last_full[1] - 1 - (n - 1)
        start = f"{idx // 12:04d}-{idx % 12 + 1:02d}-01"
        stop = _month_bounds(f"{last_full[0]:04d}-{last_full[1]:02d}")[1]
        return max(start, first), min(stop, end)
    if spec == "ytd":
        return max(f"{ey}-01-01", first), end
    if spec == "all":
        return first, end
    if spec.isdigit() and len(spec) == 4:
        return max(f"{spec}-01-01", first), min(f"{spec}-12-31", end)
    raise ValueError("range must be 12m, 3m, ytd, all or a year")


def plan_comparison(conn, spec: str = "12m") -> dict:
    """Real usage priced on each plan, per calendar month, with the SRP billed cost."""
    rng = comparison_range(conn, spec)
    empty = {"range": spec, "start": None, "end": None, "months": [], "totals": {},
             "plans": list(plans.PLAN_IDS), "cheapest": None, "billed_total": None}
    if rng is None or rng[0] > rng[1]:
        return empty
    start, end = rng
    groups = _month_groups(conn, start, end)
    dem = demand_kw(conn, start, end)
    billed = {r["month"]: r for r in conn.execute(
        """SELECT substr(day, 1, 7) month, SUM(cost) cost, COUNT(cost) nc, COUNT(*) n,
                  SUM(kwh) kwh, COUNT(DISTINCT day) days
           FROM full_readings WHERE day BETWEEN ? AND ? GROUP BY month""", (start, end))}
    months, totals = [], {p: 0.0 for p in plans.PLAN_IDS}
    demand_total, billed_total, billed_ok = 0.0, 0.0, True
    for mo in sorted(groups):
        b = billed[mo]
        y, m = int(mo[:4]), int(mo[5:])
        row = {"month": mo, "days": b["days"], "days_in_month": calendar.monthrange(y, m)[1],
               "kwh": round(b["kwh"], 2),
               "billed": round(b["cost"], 2) if b["nc"] == b["n"] else None, "cost": {}}
        for p in plans.PLAN_IDS:
            c = plans.cost(p, groups[mo])
            if p in plans.DEMAND and mo in dem:
                kw, n = dem[mo]
                d = kw * plans.DEMAND[p][plans.season(m)]
                row["demand_kw"], row["demand_days"], row["demand_charge"] = round(kw, 3), n, round(d, 2)
                c += d
                demand_total += d
            row["cost"][p] = round(c, 2)
            totals[p] += c
        if row["billed"] is None:
            billed_ok = False
        else:
            billed_total += row["billed"]
        months.append(row)
    low = min(totals.values())
    base = totals["E-23"]
    out_t = {p: {"total": round(t, 2), "vs_cheapest": round(t - low, 2),
                 "vs_e23": round(t - base, 2)} for p, t in totals.items()}
    out_t["E-16"]["demand_charge"] = round(demand_total, 2)
    return {"range": spec, "start": start, "end": end, "months": months, "totals": out_t,
            "plans": list(plans.PLAN_IDS), "cheapest": min(totals, key=totals.get),
            "billed_total": round(billed_total, 2) if billed_ok and months else None,
            "kwh": round(sum(r["kwh"] for r in months), 1)}
