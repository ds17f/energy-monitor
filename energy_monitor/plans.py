"""SRP price plans E-23 Basic, E-28 and E-16, used to price a usage profile.

Rates come from the SRP price sheets (
effective Nov 2025 billing cycle, with the Jan 2026 TCA change). They do not
include taxes or the monthly service charge. They are cents-free $/kWh.
Update RATES here when SRP publishes new prices.
"""
from datetime import date, timedelta

WINTER, SUMMER, SUMMER_PEAK = "winter", "summer", "summer_peak"


def season(month: int) -> str:
    if month in (7, 8):
        return SUMMER_PEAK
    if month in (5, 6, 9, 10):
        return SUMMER
    return WINTER


# Hours are local start hours. Super off-peak: 8 a.m.-3 p.m. every day.
# On-peak is on weekdays that are not SRP holidays. E-28: 6-9 p.m. E-16: 5-10 p.m.
SUPER_HOURS = range(8, 15)
ONPEAK = {"E-28": range(18, 21), "E-16": range(17, 22)}
PLAN_IDS = ("E-23", "E-28", "E-16")
NAMES = {"E-23": "Basic", "E-28": "Conserve 6-9 p.m. and Save",
         "E-16": "Manage Demand 5-10 p.m. and Save"}

RATES = {
    "E-23": {
        WINTER: {"all": 0.1097}, SUMMER: {"all": 0.1204}, SUMMER_PEAK: {"all": 0.1398},
    },
    "E-28": {
        WINTER: {"on": 0.1508, "off": 0.1355, "super": 0.0432},
        SUMMER: {"on": 0.1885, "off": 0.1506, "super": 0.0395},
        SUMMER_PEAK: {"on": 0.4020, "off": 0.1276, "super": 0.0661},
    },
    "E-16": {
        WINTER: {"on": 0.1119, "off": 0.0994, "super": 0.0438},
        SUMMER: {"on": 0.1257, "off": 0.0995, "super": 0.0393},
        SUMMER_PEAK: {"on": 0.1654, "off": 0.0996, "super": 0.0622},
    },
}
# Demand charge, $ per kW, by season (E-16 only). See demand_kw in queries.py.
DEMAND = {"E-16": {WINTER: 9.61, SUMMER: 13.56, SUMMER_PEAK: 17.78}}


def period(plan: str, weekday: bool, hour: int) -> str:
    if plan == "E-23":
        return "all"
    if hour in SUPER_HOURS:
        return "super"
    if weekday and hour in ONPEAK[plan]:
        return "on"
    return "off"


def rate(plan: str, month: int, weekday: bool, hour: int) -> float:
    return RATES[plan][season(month)][period(plan, weekday, hour)]


def plan_info(plan: str) -> dict:
    """Plan definition for the page: periods, rates in cents, demand charge."""
    periods = []
    if plan != "E-23":
        periods = [
            {"key": "super", "label": "Super off-peak", "start": SUPER_HOURS.start,
             "end": SUPER_HOURS.stop, "days": "every day"},
            {"key": "on", "label": "On-peak", "start": ONPEAK[plan].start,
             "end": ONPEAK[plan].stop, "days": "weekdays, not SRP holidays"},
            {"key": "off", "label": "Off-peak", "start": None, "end": None,
             "days": "every day"},
        ]
    rates = {s: {k: round(v * 100, 2) for k, v in r.items()} for s, r in RATES[plan].items()}
    return {"id": plan, "name": NAMES[plan], "periods": periods, "rates_cents": rates,
            "demand_per_kw": DEMAND.get(plan)}


def cost(plan: str, groups) -> float:
    """groups: iterable of (month 1-12, weekday bool, hour, kwh)."""
    return sum(kwh * rate(plan, m, wk, h) for m, wk, h, kwh in groups)


def _nth_weekday(year, month, weekday, n):
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))
    return d


def _last_monday(year, month):
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=d.weekday())


def holidays(year: int) -> set[str]:
    """SRP holidays (no on-peak hours): observed on Fri if Sat, Mon if Sun."""
    base = [
        date(year, 1, 1), _last_monday(year, 5), date(year, 7, 4),
        _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 11, 3, 4), date(year, 12, 25),
    ]
    out = set()
    for d in base:
        if d.weekday() == 5:
            d -= timedelta(days=1)
        elif d.weekday() == 6:
            d += timedelta(days=1)
        out.add(d.isoformat())
    return out
