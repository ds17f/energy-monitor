"""SRP price plans E-23 Basic and E-28, used to price a usage profile.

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
# On-peak: 6-9 p.m. on weekdays that are not SRP holidays.
SUPER_HOURS = range(8, 15)
ONPEAK_HOURS = range(18, 21)

RATES = {
    "E-23": {
        "name": "Basic",
        WINTER: {"all": 0.1097}, SUMMER: {"all": 0.1204}, SUMMER_PEAK: {"all": 0.1398},
    },
    "E-28": {
        "name": "Conserve 6-9 p.m. and Save",
        WINTER: {"on": 0.1508, "off": 0.1355, "super": 0.0432},
        SUMMER: {"on": 0.1885, "off": 0.1506, "super": 0.0395},
        SUMMER_PEAK: {"on": 0.4020, "off": 0.1276, "super": 0.0661},
    },
}


def period(plan: str, weekday: bool, hour: int) -> str:
    if plan == "E-23":
        return "all"
    if hour in SUPER_HOURS:
        return "super"
    if weekday and hour in ONPEAK_HOURS:
        return "on"
    return "off"


def rate(plan: str, month: int, weekday: bool, hour: int) -> float:
    return RATES[plan][season(month)][period(plan, weekday, hour)]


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
