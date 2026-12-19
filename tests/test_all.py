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
        self.assertAlmostEqual(s["super_offpeak_share"], 7 / 30, places=3)
        # on-peak: 3 hours on 10 weekdays out of 14 days
        self.assertAlmostEqual(s["onpeak_share"], 30 / 420, places=3)

    def test_status_and_empty(self):
        self.assertEqual(queries.status_info(self.c)["data_through"], "2026-03-15")
        e = db.connect(tmp_db())
        self.assertIsNone(queries.status_info(e)["data_through"])
        self.assertEqual(queries.summary(e, [])["data_end"], None)

    def test_summary_last_year_missing(self):
        s = queries.summary(self.c, [{"id": "x", "date": "2026-03-10", "label": "x", "kind": "o",
                                      "placeholder": False, "note": ""}])
        self.assertEqual(s["last7"]["days"], 7)
        self.assertEqual(s["last7_last_year"]["days"], 0)
        self.assertIsNone(s["last7_last_year"]["avg_kwh_per_day"])
        self.assertEqual(s["event"]["before30"]["days"], 8)


class CompareTests(unittest.TestCase):
    def test_before_after_moves_load(self):
        # Before 2026-03-10: 3 kWh at hours 0-6. After: 3 kWh at hours 8-14.
        fn = lambda d, h: (3.0 if h < 7 else 0.5) if d.isoformat() < "2026-03-10" else (3.0 if 8 <= h < 15 else 0.5)
        c = db.connect(tmp_db())
        db.upsert_readings(c, make_rows("2026-02-01", 60, fn), "csv")
        r = queries.compare(c, "2026-03-10", 7)
        b, a = r["before"], r["after"]
        self.assertEqual((b["start"], b["end"], b["days"]), ("2026-03-03", "2026-03-09", 7))
        self.assertEqual((a["start"], a["end"], a["days"]), ("2026-03-10", "2026-03-16", 7))
        self.assertEqual(b["avg_kwh_by_hour"][2], 3.0)
        self.assertEqual(a["avg_kwh_by_hour"][2], 0.5)
        self.assertEqual(a["avg_kwh_by_hour"][10], 3.0)
        self.assertGreater(a["super_offpeak_share"], b["super_offpeak_share"])
        # Same kWh before and after: usage did not change, but E-28 cost falls.
        self.assertAlmostEqual(r["delta_kwh_per_day"], 0.0)
        self.assertLess(a["plan_cost_per_day"]["E-28"], b["plan_cost_per_day"]["E-28"])
        self.assertAlmostEqual(a["plan_cost_per_day"]["E-23"], b["plan_cost_per_day"]["E-23"], places=3)

    def test_after_truncated_and_future(self):
        c = db.connect(tmp_db())
        db.upsert_readings(c, make_rows("2026-03-01", 12), "csv")
        r = queries.compare(c, "2026-03-10", 30)
        self.assertEqual((r["after"]["end"], r["after"]["days"]), ("2026-03-12", 3))
        f = queries.compare(c, "2026-06-01", 30)
        self.assertEqual(f["after"]["days"], 0)
        self.assertIsNone(f["after"]["avg_kwh_per_day"])
        self.assertIsNone(f["delta_pct"])


class PlanTests(unittest.TestCase):
    def test_rates(self):
        self.assertEqual(plans.rate("E-23", 1, True, 3), 0.1097)
        self.assertEqual(plans.rate("E-28", 7, True, 19), 0.4020)   # July on-peak
        self.assertEqual(plans.rate("E-28", 7, False, 19), 0.1276)  # weekend: off-peak
        self.assertEqual(plans.rate("E-28", 1, False, 9), 0.0432)   # super off-peak every day
        self.assertEqual(plans.rate("E-28", 5, True, 15), 0.1506)   # 3 p.m. is off-peak
        self.assertEqual(plans.rate("E-28", 5, True, 14), 0.0395)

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


class EventTests(unittest.TestCase):
    def test_load_sort_and_defaults(self):
        f = Path(tempfile.mkdtemp()) / "e.json"
        f.write_text(json.dumps({"events": [{"date": "2026-12-05", "label": "B", "kind": "pool"},
                                            {"date": "2026-01-01", "label": "A"}]}))
        ev = events.load_events(f)
        self.assertEqual([e["label"] for e in ev], ["A", "B"])
        self.assertEqual(ev[1]["id"], "2026-12-05-pool")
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
