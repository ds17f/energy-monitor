"""Unattended client for SRP (Salt River Project) hourly usage.

Calls the same JSON endpoints that myaccount.srpnet.com and the
`srpenergy` PyPI package (v1.3.8) use. Flow (verified in srpenergy source):

1. POST {BASE}login/authorize          form: username, password
   -> JSON {"message": "Log in successful.", ...}, session cookies set
2. GET  {BASE}login/antiforgerytoken   -> sets cookie "xsrf-token"
3. GET  {BASE}usage/hourlydetail?billaccount=<9 digits>&beginDate=MM-DD-YYYY
        &endDate=MM-DD-YYYY          header: x-xsrf-token: <unquoted cookie>
   -> JSON {"hourlyUsageList": [{"date": "2018-09-19T00:00:00-7:00",
        "totalKwh": ..., "totalCost": ..., "onPeakKwh": ..., ...}, ...]}

The password and tokens are never logged.
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import sys
import time
from urllib.parse import unquote

import requests

log = logging.getLogger(__name__)

BASE_URL = "https://myaccount.srpnet.com/myaccountapi/api/"
# The max span SRP accepts is not documented; Home Assistant asks for 30 days
# in one call, so we stay at 30 days per request.
CHUNK_DAYS = 30
LOGIN_OK = "Log in successful."
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": BASE_URL,
}
_COMPONENTS = ("onPeak", "offPeak", "shoulder", "superOffPeak")


class SrpAuthError(Exception):
    """Login rejected, or access blocked (bad credentials, MFA, captcha, 403)."""


class SrpError(Exception):
    """Unexpected response or repeated transient failure."""


def _num(row: dict, key: str) -> float:
    v = row.get(key)
    return float(v) if v is not None else 0.0


def parse_hourly_rows(payload: dict) -> list[dict]:
    """Convert an hourlydetail JSON payload to [{"hour","kwh","cost"}].

    Pure function. `date` is already Arizona local time; any trailing UTC
    offset is dropped. On TOU plans (E-27/E-28/EZ-3) totalKwh/totalCost may
    be 0, so we fall back to summing the on/off-peak/shoulder/super-off-peak
    components (same fallback srpenergy uses).
    """
    if not isinstance(payload, dict) or "hourlyUsageList" not in payload:
        raise SrpError("Unexpected response: no hourlyUsageList")
    out = []
    for row in payload["hourlyUsageList"] or []:
        kwh = _num(row, "totalKwh")
        if kwh == 0:
            kwh = sum(_num(row, c + "Kwh") for c in _COMPONENTS)
        cost = _num(row, "totalCost")
        if cost == 0:
            cost = sum(_num(row, c + "Cost") for c in _COMPONENTS)
        raw = str(row["date"])
        hour = dt.datetime.fromisoformat(raw[:19]).strftime("%Y-%m-%dT%H:00:00")
        out.append({"hour": hour, "kwh": round(kwh, 4), "cost": round(cost, 4)})
    out.sort(key=lambda r: r["hour"])
    return out


def _trim_trailing_zeros(rows: list[dict]) -> list[dict]:
    """Drop trailing hours with no kWh and no cost (not yet reported)."""
    n = len(rows)
    while n and rows[n - 1]["kwh"] == 0 and not rows[n - 1]["cost"]:
        n -= 1
    return rows[:n]


class SrpClient:
    def __init__(self, username: str, password: str, account_id: str,
                 timeout: float = 30.0, retries: int = 3):
        if not (username and password and account_id):
            raise ValueError("username, password and account_id are required")
        self._username = username
        self._password = password
        self.account_id = str(account_id).strip()
        self.timeout = timeout
        self.retries = retries
        self._session: requests.Session | None = None
        self._xsrf: str | None = None

    # -- transport ---------------------------------------------------------
    def _request(self, method: str, path: str, **kw) -> requests.Response:
        delay = 2.0
        for attempt in range(self.retries + 1):
            try:
                r = self._session.request(method, BASE_URL + path,
                                          timeout=self.timeout, **kw)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {r.status_code}")
                return r
            except requests.RequestException as e:
                if attempt >= self.retries:
                    raise SrpError(f"{path}: failed after retries: "
                                   f"{type(e).__name__}") from None
                log.warning("%s: transient error (%s), retrying in %.0fs",
                            path, type(e).__name__, delay)
                time.sleep(delay)
                delay *= 2

    def _login(self) -> None:
        self._session = requests.Session()
        self._session.headers.update(HEADERS)
        r = self._request("POST", "login/authorize",
                          data={"username": self._username,
                                "password": self._password})
        if r.status_code in (401, 403):
            raise SrpAuthError(
                f"Login refused (HTTP {r.status_code}). Wrong credentials, "
                "or SRP is blocking automated logins (captcha/MFA/WAF).")
        if r.status_code != 200:
            raise SrpError(f"login/authorize: HTTP {r.status_code}")
        try:
            msg = r.json().get("message")
        except ValueError:
            raise SrpAuthError("Login returned non-JSON (possible bot "
                               "challenge page)") from None
        if msg != LOGIN_OK:
            raise SrpAuthError(f"Login failed: {msg!r}")
        r = self._request("GET", "login/antiforgerytoken")
        tok = r.cookies.get("xsrf-token") or self._session.cookies.get("xsrf-token")
        if not tok:
            raise SrpError("No xsrf-token cookie after antiforgerytoken")
        self._xsrf = unquote(tok)

    def _get_chunk(self, start: dt.date, end: dt.date) -> list[dict]:
        params = {"billaccount": self.account_id,
                  "beginDate": start.strftime("%m-%d-%Y"),
                  "endDate": end.strftime("%m-%d-%Y")}
        for attempt in range(2):
            if self._session is None:
                self._login()
            r = self._request("GET", "usage/hourlydetail", params=params,
                              headers={"x-xsrf-token": self._xsrf})
            if r.status_code in (401, 403) and attempt == 0:
                self._session = None  # session expired: log in once more
                continue
            break
        if r.status_code in (401, 403):
            raise SrpAuthError(f"Usage request refused (HTTP {r.status_code})")
        if r.status_code != 200:
            raise SrpError(f"usage/hourlydetail: HTTP {r.status_code}")
        try:
            return parse_hourly_rows(r.json())
        except ValueError:
            raise SrpError("usage/hourlydetail returned non-JSON") from None

    # -- public ------------------------------------------------------------
    def fetch_hourly(self, start: dt.date, end: dt.date) -> list[dict]:
        """Inclusive date range -> [{"hour","kwh","cost"}] sorted by hour."""
        if start > end:
            raise ValueError("start must be <= end")
        rows: dict[str, dict] = {}
        d = start
        while d <= end:
            e = min(d + dt.timedelta(days=CHUNK_DAYS - 1), end)
            for row in self._get_chunk(d, e):
                # API may return a wider window than asked; clip to range.
                if start.isoformat() <= row["hour"][:10] <= end.isoformat():
                    rows[row["hour"]] = row
            d = e + dt.timedelta(days=1)
        return _trim_trailing_zeros([rows[k] for k in sorted(rows)])


def client_from_env() -> SrpClient:
    names = ("SRP_USERNAME", "SRP_PASSWORD", "SRP_ACCOUNT_ID")
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise RuntimeError("Missing environment variable(s): " + ", ".join(missing))
    return SrpClient(os.environ["SRP_USERNAME"], os.environ["SRP_PASSWORD"],
                     os.environ["SRP_ACCOUNT_ID"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Fetch SRP hourly usage as CSV")
    p.add_argument("--start", required=True, type=dt.date.fromisoformat)
    p.add_argument("--end", required=True, type=dt.date.fromisoformat)
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    try:
        rows = client_from_env().fetch_hourly(a.start, a.end)
    except (RuntimeError, SrpAuthError, SrpError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print("hour,kwh,cost")
    for r in rows:
        cost = "" if r["cost"] is None else f"{r['cost']:.2f}"
        print(f"{r['hour']},{r['kwh']:g},{cost}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
