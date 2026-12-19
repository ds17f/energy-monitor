import datetime as dt
import unittest
from unittest import mock

from energy_monitor import srp_client as s

# Shape from srpenergy 1.3.8 source (usage/hourlydetail -> hourlyUsageList).
FIXTURE = {"hourlyUsageList": [
    {"date": "2026-12-01T01:00:00-7:00", "totalKwh": 0.7, "totalCost": 0.09,
     "onPeakKwh": 0, "offPeakKwh": 0.7, "shoulderKwh": 0, "superOffPeakKwh": 0,
     "onPeakCost": 0, "offPeakCost": 0.09, "shoulderCost": 0, "superOffPeakCost": 0},
    {"date": "2026-12-01T00:00:00-7:00", "totalKwh": 0.5, "totalCost": 0.06,
     "onPeakKwh": 0, "offPeakKwh": 0.5, "shoulderKwh": 0, "superOffPeakKwh": 0,
     "onPeakCost": 0, "offPeakCost": 0.06, "shoulderCost": 0, "superOffPeakCost": 0},
    # TOU row: totals zero, components populated
    {"date": "2026-12-01T06:00:00", "totalKwh": 0, "totalCost": 0,
     "onPeakKwh": 1.0, "offPeakKwh": 0, "shoulderKwh": 0.25, "superOffPeakKwh": 0,
     "onPeakCost": 0.2, "offPeakCost": 0, "shoulderCost": 0.03, "superOffPeakCost": 0},
]}


class ParseTests(unittest.TestCase):
    def test_parse(self):
        rows = s.parse_hourly_rows(FIXTURE)
        self.assertEqual([r["hour"] for r in rows],
                         ["2026-12-01T00:00:00", "2026-12-01T01:00:00",
                          "2026-12-01T06:00:00"])
        self.assertEqual(rows[0], {"hour": "2026-12-01T00:00:00", "kwh": 0.5, "cost": 0.06})
        self.assertAlmostEqual(rows[2]["kwh"], 1.25)
        self.assertAlmostEqual(rows[2]["cost"], 0.23)

    def test_bad_payload(self):
        with self.assertRaises(s.SrpError):
            s.parse_hourly_rows({"oops": 1})

    def test_trim(self):
        rows = [{"hour": "a", "kwh": 1, "cost": 1}, {"hour": "b", "kwh": 0, "cost": 0}]
        self.assertEqual(len(s._trim_trailing_zeros(rows)), 1)


class ChunkTests(unittest.TestCase):
    def test_chunking_and_clip(self):
        c = s.SrpClient("u", "p", "123456789")
        calls = []

        def fake(start, end):
            calls.append((start, end))
            return [{"hour": f"{start.isoformat()}T00:00:00", "kwh": 1.0, "cost": 0.1}]
        with mock.patch.object(c, "_get_chunk", side_effect=fake):
            rows = c.fetch_hourly(dt.date(2026, 1, 1), dt.date(2026, 3, 15))
        self.assertEqual(calls[0], (dt.date(2026, 1, 1), dt.date(2026, 1, 30)))
        self.assertEqual(calls[-1][1], dt.date(2026, 3, 15))
        self.assertEqual(len(calls), 3)
        self.assertEqual(rows, sorted(rows, key=lambda r: r["hour"]))

    def test_env_missing(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(RuntimeError):
                s.client_from_env()


if __name__ == "__main__":
    unittest.main()
