import csv
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from energy_monitor import db, events, plans, queries, scheduler, seed, update
from tests.helpers import make_rows, tmp_db


class DbTests(unittest.TestCase):
    def test_upsert_corrects_values_and_keeps_cost(self):
        path = tmp_db()
        c = db.connect(path)
        db.upsert_readings(c, [{"hour": "2026-01-01T05:00:00", "kwh": 1.0, "cost": 0.5}], "csv")
        db.upsert_readings(c, [{"hour": "2026-01-01T05:00:00", "kwh": 2.0, "cost": None},
                               {"hour": "2026-01-01T06:00:00", "kwh": 3, "cost": 0.2}], "srp")
        rows = c.execute("SELECT * FROM readings ORDER BY hour").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["kwh"], rows[0]["cost"], rows[0]["source"]), (2.0, 0.5, "srp"))
        self.assertEqual(rows[0]["hr"], 5)
        self.assertEqual(rows[0]["day"], "2026-01-01")

    def test_bad_source_rejected(self):
        c = db.connect(tmp_db())
        with self.assertRaises(Exception):
            db.upsert_readings(c, [{"hour": "2026-01-01T05:00:00", "kwh": 1}], "web")

    def test_partial_day_not_in_full_readings(self):
        c = db.connect(tmp_db())
        db.upsert_readings(c, make_rows("2026-01-01", 1) + make_rows("2026-01-02", 1)[:10], "csv")
        days = [r[0] for r in c.execute("SELECT DISTINCT day FROM full_readings")]
        self.assertEqual(days, ["2026-01-01"])


class SeedTests(unittest.TestCase):
    def _csv(self, rows):
        f = Path(tempfile.mkdtemp()) / "s.csv"
        with open(f, "w", newline="") as fh:
            w = csv.DictWriter(fh, ["hour", "kwh", "cost"])
            w.writeheader()
            w.writerows(rows)
        return f

    def test_seed_if_empty_runs_once(self):
        path = tmp_db()
        f = self._csv(make_rows("2026-01-01", 2))
        self.assertEqual(seed.seed_if_empty(path, f), 48)
        self.assertEqual(seed.seed_if_empty(path, f), 0)
        c = db.connect(path)
        self.assertEqual(db.count_rows(c), 48)
        self.assertEqual(c.execute("SELECT DISTINCT source FROM readings").fetchone()[0], "csv")

    def test_blank_cost_and_no_csv(self):
        path = tmp_db()
        f = self._csv([{"hour": "2026-01-01T00:00:00", "kwh": "1.5", "cost": ""}])
        seed.seed_if_empty(path, f)
        c = db.connect(path)
        self.assertIsNone(c.execute("SELECT cost FROM readings").fetchone()[0])
        self.assertEqual(seed.seed_if_empty(tmp_db(), None), 0)


class QueryTests(unittest.TestCase):
    def setUp(self):
        # 2026-03-02 is a Monday. 14 days. Night (hour<6) = 2 kWh, else 1.
        self.c = db.connect(tmp_db())
        db.upsert_readings(self.c, make_rows("2026-03-02", 14, lambda d, h: 2.0 if h < 6 else 1.0), "csv")

    def test_daily_and_rolling(self):
        d = queries.daily(self.c, "2026-03-05", "2026-03-10")
        self.assertEqual(len(d), 6)
        self.assertAlmostEqual(d[0]["kwh"], 6 * 2 + 18)
        self.assertAlmostEqual(d[0]["roll7"], 30)
        self.assertAlmostEqual(d[0]["cost"], 2.4)

    def test_monthly(self):
        m = queries.monthly(self.c)
        self.assertEqual(len(m), 1)
        self.assertEqual((m[0]["month"], m[0]["days"], m[0]["days_in_month"]), ("2026-03", 14, 31))
        self.assertAlmostEqual(m[0]["kwh"], 14 * 30)

    def test_profile_and_daytype(self):
        p = queries.profile(self.c, "2026-03-02", "2026-03-15")
        self.assertEqual(p["avg_kwh"][0], 2.0)
        self.assertEqual(p["avg_kwh"][12], 1.0)
        self.assertEqual(p["days"], 14)
        self.assertEqual(queries.profile(self.c, "2026-03-02", "2026-03-15", "weekday")["days"], 10)
        self.assertEqual(queries.profile(self.c, "2026-03-02", "2026-03-15", "weekend")["days"], 4)
        with self.assertRaises(ValueError):
            queries.profile(self.c, "2026-03-02", "2026-03-15", "x")

    def test_hourly(self):
        h = queries.hourly(self.c, "2026-03-02", "2026-03-02")
        self.assertEqual(len(h["hour"]), 24)

    def test_shares(self):
        s = queries.window_stats(self.c, "2026-03-02", "2026-03-15")
        self.assertAlmostEqual(s["avg_kwh_per_day"], 30)
        e28, e16 = s["shares"]["E-28"], s["shares"]["E-16"]
        self.assertAlmostEqual(e28["super_offpeak"], 7 / 30, places=3)
        # E-28 on-peak: 3 hours on 10 weekdays out of 14 days
        self.assertAlmostEqual(e28["onpeak"], 30 / 420, places=3)
        # E-16 on-peak: 5 hours on 10 weekdays
        self.assertAlmostEqual(e16["onpeak"], 50 / 420, places=3)

    def test_status_and_empty(self):
        self.assertEqual(queries.status_info(self.c)["data_through"], "2026-03-15")
        e = db.connect(tmp_db())
        self.assertIsNone(queries.status_info(e)["data_through"])
        self.assertEqual(queries.summary(e)["data_end"], None)

    def test_summary_last_year_missing(self):
        s = queries.summary(self.c)
        self.assertEqual(s["last7"]["days"], 7)
        self.assertEqual(s["last7_last_year"]["days"], 0)
        self.assertIsNone(s["last7_last_year"]["avg_kwh_per_day"])
        self.assertEqual(s["last30"]["days"], 14)
        self.assertNotIn("event", s)


class PlanTests(unittest.TestCase):
    def test_rates(self):
        self.assertEqual(plans.rate("E-23", 1, True, 3), 0.1097)
        self.assertEqual(plans.rate("E-28", 7, True, 19), 0.4020)   # July on-peak
        self.assertEqual(plans.rate("E-28", 7, False, 19), 0.1276)  # weekend: off-peak
        self.assertEqual(plans.rate("E-28", 1, False, 9), 0.0432)   # super off-peak every day
        self.assertEqual(plans.rate("E-28", 5, True, 15), 0.1506)   # 3 p.m. is off-peak
        self.assertEqual(plans.rate("E-28", 5, True, 14), 0.0395)

    def test_e16_rates_and_periods(self):
        self.assertEqual(plans.rate("E-16", 1, True, 17), 0.1119)   # 5 p.m. on-peak
        self.assertEqual(plans.rate("E-16", 8, True, 21), 0.1654)   # 9 p.m. still on-peak
        self.assertEqual(plans.rate("E-16", 8, True, 22), 0.0996)   # 10 p.m. off-peak
        self.assertEqual(plans.rate("E-16", 5, True, 10), 0.0393)
        self.assertEqual(plans.DEMAND["E-16"]["summer_peak"], 17.78)

    def test_period_classification(self):
        self.assertEqual(plans.period("E-23", True, 19), "all")
        self.assertEqual(plans.period("E-28", True, 18), "on")
        self.assertEqual(plans.period("E-28", True, 17), "off")
        self.assertEqual(plans.period("E-28", True, 21), "off")
        self.assertEqual(plans.period("E-28", False, 19), "off")     # weekend or holiday
        self.assertEqual(plans.period("E-28", False, 9), "super")    # every day
        self.assertEqual(plans.period("E-16", True, 17), "on")
        self.assertEqual(plans.period("E-16", False, 17), "off")
        self.assertEqual(plans.period("E-16", True, 14), "super")
        self.assertEqual(plans.period("E-16", True, 15), "off")
        # 2026-07-03 is an SRP holiday on a Friday, 2026-07-06 a normal Monday.
        self.assertIn("2026-07-03", plans.holidays(2026))
        self.assertNotIn("2026-07-06", plans.holidays(2026))

    def test_plan_info(self):
        self.assertEqual(plans.plan_info("E-23")["periods"], [])
        i = plans.plan_info("E-16")
        self.assertEqual([p["key"] for p in i["periods"]], ["super", "on", "off"])
        self.assertEqual(i["rates_cents"]["winter"]["super"], 4.38)
        self.assertEqual(i["demand_per_kw"]["winter"], 9.61)
        self.assertIsNone(plans.plan_info("E-28")["demand_per_kw"])

    def test_cost(self):
        g = [(8, True, 19, 2.0), (8, True, 9, 10.0)]
        self.assertAlmostEqual(plans.cost("E-28", g), 2 * .4020 + 10 * .0661)
        self.assertAlmostEqual(plans.cost("E-23", g), 12 * .1398)

    def test_holidays(self):
        h = plans.holidays(2026)
        self.assertEqual(h, {"2026-01-01", "2026-05-25", "2026-07-03", "2026-09-07",
                             "2026-11-26", "2026-12-25"})
        self.assertIn("2025-11-27", plans.holidays(2025))

    def test_holiday_is_not_onpeak_in_sql(self):
        c = db.connect(tmp_db())
        # 2026-07-03 Friday holiday, 2026-07-02 Thursday. 1 kWh at hour 19 only.
        rows = [r for r in make_rows("2026-07-02", 2, lambda d, h: 1.0 if h == 19 else 0.0)]
        db.upsert_readings(c, rows, "csv")
        g = {(m, wk, h): k for m, wk, h, k in queries._groups(c, "2026-07-02", "2026-07-03")}
        self.assertEqual(g[(7, True, 19)], 1.0)
        self.assertEqual(g[(7, False, 19)], 1.0)


class DemandAndComparisonTests(unittest.TestCase):
    def _db(self):
        # July 2026. Fri 3 is a holiday, Sat 4 and Sun 5 are weekend days.
        # On-peak hours 17-21 use 1 kWh, with a peak of 4 kWh at 19:00 on Mon 6 and
        # 2 kWh at 18:00 on Tue 7. The holiday and weekend peak at 9 kWh (ignored).
        def fn(d, h):
            if d.isoformat() in ("2026-07-03", "2026-07-04", "2026-07-05"):
                return 9.0 if h == 19 else 0.5
            if h == 19 and d.day == 6:
                return 4.0
            if h == 18 and d.day == 7:
                return 2.0
            return 1.0 if 17 <= h <= 21 else 0.5
        c = db.connect(tmp_db())
        db.upsert_readings(c, make_rows("2026-07-01", 10, fn), "csv")
        return c

    def test_demand_daily_max_mean(self):
        c = self._db()
        d = queries.demand_kw(c, "2026-07-01", "2026-07-10")
        kw, n = d["2026-07"]
        # Weekdays: Wed 1, Thu 2, Mon 6, Tue 7, Wed 8, Thu 9, Fri 10 (Fri 3 is a holiday).
        self.assertEqual(n, 7)
        self.assertAlmostEqual(kw, (1 + 1 + 4 + 2 + 1 + 1 + 1) / 7)

    def test_demand_ignores_hours_outside_window(self):
        c = db.connect(tmp_db())
        # Big load at 16:00 and 22:00 only. On-peak (17-21) stays at 1 kWh.
        db.upsert_readings(c, make_rows("2026-01-05", 5, lambda d, h: 8.0 if h in (16, 22) else 1.0), "csv")
        kw, n = queries.demand_kw(c, "2026-01-05", "2026-01-09")["2026-01"]
        self.assertEqual((kw, n), (1.0, 5))

    def test_comparison_prices_and_demand(self):
        c = self._db()
        r = queries.plan_comparison(c, "all")
        self.assertEqual((r["start"], r["end"]), ("2026-07-01", "2026-07-10"))
        m = r["months"][0]
        self.assertEqual(m["days"], 10)
        kwh = m["kwh"]
        self.assertAlmostEqual(m["cost"]["E-23"], kwh * 0.1398, places=1)
        want_kw = (1 + 1 + 4 + 2 + 1 + 1 + 1) / 7
        self.assertAlmostEqual(m["demand_kw"], want_kw, places=3)
        self.assertAlmostEqual(m["demand_charge"], want_kw * 17.78, places=1)
        self.assertNotIn("demand_charge", dict(m["cost"]))
        self.assertGreater(m["cost"]["E-16"], m["demand_charge"])
        t = r["totals"]
        self.assertEqual(t["E-23"]["vs_e23"], 0)
        self.assertAlmostEqual(t["E-16"]["vs_e23"], t["E-16"]["total"] - t["E-23"]["total"], places=2)
        low = min(v["total"] for v in t.values())
        self.assertEqual(t[r["cheapest"]]["vs_cheapest"], 0)
        self.assertAlmostEqual(t["E-28"]["vs_cheapest"], t["E-28"]["total"] - low, places=2)
        self.assertAlmostEqual(r["billed_total"], 240 * 0.1, places=2)

    def test_ranges(self):
        c = db.connect(tmp_db())
        db.upsert_readings(c, make_rows("2025-01-01", 500), "csv")  # to 2026-05-15
        self.assertEqual(queries.comparison_range(c, "12m"), ("2025-05-01", "2026-04-30"))
        self.assertEqual(queries.comparison_range(c, "3m"), ("2026-02-01", "2026-04-30"))
        self.assertEqual(queries.comparison_range(c, "ytd"), ("2026-01-01", "2026-05-15"))
        self.assertEqual(queries.comparison_range(c, "2025"), ("2025-01-01", "2025-12-31"))
        self.assertEqual(queries.comparison_range(c, "all"), ("2025-01-01", "2026-05-15"))
        r = queries.plan_comparison(c, "12m")
        self.assertEqual(len(r["months"]), 12)
        with self.assertRaises(ValueError):
            queries.comparison_range(c, "bad")
        self.assertEqual(queries.plan_comparison(db.connect(tmp_db()))["months"], [])


class ApiTests(unittest.TestCase):
    def test_endpoints(self):
        import threading, urllib.request, urllib.error
        from http.server import ThreadingHTTPServer
        from energy_monitor import server
        path = tmp_db()
        c = db.connect(path)
        db.upsert_readings(c, make_rows("2026-01-01", 60), "csv")
        c.close()
        cfg = types.SimpleNamespace(db_path=path, events_file=Path(tempfile.mkdtemp()) / "e.json",
                                    update_at="07:00")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(cfg, {}))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            def get(u):
                return json.load(urllib.request.urlopen(base + u))
            r = get("/api/plan-comparison?range=all")
            self.assertEqual(r["plans"], ["E-23", "E-28", "E-16"])
            self.assertEqual(len(r["months"]), 3)
            self.assertIn("E-16", r["totals"])
            self.assertEqual(get("/api/plan-comparison")["range"], "12m")
            p = get("/api/plans")
            self.assertEqual([x["id"] for x in p["plans"]], ["E-23", "E-28", "E-16"])
            self.assertIn("2026-07-03", p["holidays"])
            self.assertEqual(get("/api/summary")["last7"]["days"], 7)
            with self.assertRaises(urllib.error.HTTPError) as e:
                get("/api/plan-comparison?range=nope")
            self.assertEqual(e.exception.code, 400)
            for gone in ("/api/compare?date=2026-02-01", "/api/costs"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    get(gone)
                self.assertEqual(e.exception.code, 404)
        finally:
            httpd.shutdown()
            httpd.server_close()


class EventTests(unittest.TestCase):
    def test_load_sort_and_defaults(self):
        f = Path(tempfile.mkdtemp()) / "e.json"
        f.write_text(json.dumps({"events": [{"date": "2026-12-05", "label": "B", "kind": "hvac"},
                                            {"date": "2026-01-01", "label": "A"}]}))
        ev = events.load_events(f)
        self.assertEqual([e["label"] for e in ev], ["A", "B"])
        self.assertEqual(ev[1]["id"], "2026-12-05-hvac")
        self.assertEqual(events.most_recent(ev, "2026-06-01")["label"], "A")
        self.assertIsNone(events.most_recent(ev, "2025-01-01"))

    def test_bad_date_and_repo_file(self):
        f = Path(tempfile.mkdtemp()) / "e.json"
        f.write_text('[{"date": "2026-13-45"}]')
        with self.assertRaises(ValueError):
            events.load_events(f)
        repo = Path(__file__).resolve().parent.parent / "events.example.json"
        ev = events.load_events(repo)
        self.assertEqual(ev, [])  # the public example has no household events


class SchedulerTests(unittest.TestCase):
    def test_next_run(self):
        n = datetime(2026, 12, 19, 6, 0)
        self.assertEqual(scheduler.next_run(n, "07:00"), datetime(2026, 12, 19, 7, 0))
        n = datetime(2026, 12, 19, 7, 0)
        self.assertEqual(scheduler.next_run(n, "07:00"), datetime(2026, 12, 20, 7, 0))
        with self.assertRaises(ValueError):
            scheduler.parse_hhmm("25:00")


class FakeAuthError(Exception):
    pass


def install_fake_client(fetch):
    mod = types.ModuleType("energy_monitor.srp_client")
    calls = []

    class Client:
        def fetch_hourly(self, s, e):
            calls.append((s, e))
            return fetch(s, e)

    mod.client_from_env = lambda: Client()
    mod.SrpAuthError = FakeAuthError
    return mock.patch.dict(sys.modules, {"energy_monitor.srp_client": mod}), calls


CREDS = {"SRP_USERNAME": "u", "SRP_PASSWORD": "p", "SRP_ACCOUNT_ID": "1"}


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.path = tmp_db()
        c = db.connect(self.path)
        db.upsert_readings(c, make_rows("2026-12-01", 10), "csv")  # through 12-10
        c.close()
        self.now = mock.patch("energy_monitor.update.now_local",
                              lambda: datetime(2026, 12, 15, 7, 0))
        self.now.start()
        self.addCleanup(self.now.stop)

    def test_no_credentials(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            r = update.run_update(self.path)
        self.assertEqual(r["status"], "no_credentials")
        self.assertIn("SRP_USERNAME", r["message"])
        c = db.connect(self.path)
        self.assertEqual(db.last_run(c)["status"], "no_credentials")
        self.assertEqual(db.count_rows(c), 240)

    def test_ok_window_and_upsert(self):
        # Corrects 12-08 hour 0, adds 12-11..12-14 (yesterday = 12-14).
        def fetch(s, e):
            return make_rows("2026-12-07", 8, lambda d, h: 9.0, cost=None)
        patch, calls = install_fake_client(fetch)
        with patch, mock.patch.dict(os.environ, CREDS, clear=True):
            r = update.run_update(self.path, "test")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(str(calls[0][0]), "2026-12-07")  # latest day 12-10 minus 3
        self.assertEqual(str(calls[0][1]), "2026-12-14")
        c = db.connect(self.path)
        self.assertEqual(db.count_rows(c), 14 * 24)
        row = c.execute("SELECT * FROM readings WHERE hour='2026-12-08T00:00:00'").fetchone()
        self.assertEqual((row["kwh"], row["source"], row["cost"]), (9.0, "srp", 0.1))
        run = db.last_run(c)
        self.assertEqual((run["status"], run["rows"], run["trigger"]), ("ok", 192, "test"))

    def test_auth_error_and_exception(self):
        def bad(s, e):
            raise FakeAuthError("bad password")
        patch, _ = install_fake_client(bad)
        with patch, mock.patch.dict(os.environ, CREDS, clear=True):
            r = update.run_update(self.path)
        self.assertEqual(r["status"], "auth_error")

        def boom(s, e):
            raise RuntimeError("network down")
        patch, _ = install_fake_client(boom)
        with patch, mock.patch.dict(os.environ, CREDS, clear=True):
            r = update.run_update(self.path)
        self.assertEqual(r["status"], "error")
        self.assertIn("network down", r["message"])

    def test_missing_client_module(self):
        with mock.patch.dict(sys.modules, {"energy_monitor.srp_client": None}), \
                mock.patch.dict(os.environ, CREDS, clear=True):
            r = update.run_update(self.path)
        self.assertEqual(r["status"], "error")

    def test_concurrent_run_refused(self):
        self.assertTrue(update._lock.acquire(blocking=False))
        try:
            self.assertEqual(update.run_update(self.path)["status"], "busy")
            self.assertTrue(update.is_running())
        finally:
            update._lock.release()

    def test_empty_db_fetches_30_days(self):
        path = tmp_db()
        patch, calls = install_fake_client(lambda s, e: [])
        with patch, mock.patch.dict(os.environ, CREDS, clear=True):
            update.run_update(path)
        self.assertEqual(str(calls[0][0]), "2026-11-14")


if __name__ == "__main__":
    unittest.main()
