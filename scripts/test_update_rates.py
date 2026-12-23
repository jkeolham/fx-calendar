#!/usr/bin/env python3
"""scripts/update_rates.py 단위 테스트 (네트워크 없이 실행).

    python3 scripts/test_update_rates.py
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update_rates as ur  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_frankfurter_ok(self):
        payload = {"amount": 1.0, "base": "USD", "date": "2026-12-22", "rates": {"KRW": 1338.88}}
        self.assertEqual(ur.parse_frankfurter(payload), ("2026-12-22", 1338.9))

    def test_frankfurter_missing_krw(self):
        with self.assertRaises(ur.FetchError):
            ur.parse_frankfurter({"date": "2026-12-22", "rates": {"JPY": 150.0}})

    def test_frankfurter_out_of_range(self):
        with self.assertRaises(ur.FetchError):
            ur.parse_frankfurter({"date": "2026-12-22", "rates": {"KRW": 5.0}})

    def test_erapi_ok(self):
        payload = {
            "result": "success",
            "time_last_update_unix": 1797984151,  # 2026-12-23 00:02:31 UTC = 09:02 KST
            "rates": {"KRW": 1337.544435},
        }
        self.assertEqual(ur.parse_erapi(payload), ("2026-12-23", 1337.5))

    def test_erapi_failure_result(self):
        with self.assertRaises(ur.FetchError):
            ur.parse_erapi({"result": "error", "rates": {"KRW": 1337.5}})

    def test_fetch_falls_back_to_erapi(self):
        def fake_get(url, timeout=20.0):
            if "frankfurter" in url:
                raise ur.FetchError("blocked")
            return {"result": "success", "time_last_update_unix": 1797984151, "rates": {"KRW": 1337.5}}
        with mock.patch.object(ur, "http_get_json", side_effect=fake_get):
            self.assertEqual(ur.fetch_rate(), ("2026-12-23", 1337.5, "open.er-api"))

    def test_fetch_both_fail(self):
        with mock.patch.object(ur, "http_get_json", side_effect=ur.FetchError("down")):
            with self.assertRaises(ur.FetchError):
                ur.fetch_rate()


class ApplyTests(unittest.TestCase):
    DATA = {
        "updated": "2026-12-23",
        "source": "fx-calendar-public",
        "events": [{"title": "x", "start": "2027-01-20", "end": "2027-01-31", "direction": "conditional"}],
        "rates": [["2026-12-21", 1342.4], ["2026-12-22", 1331.5], ["2026-12-23", 1337.6]],
    }

    def test_new_date_appended(self):
        new, changed = ur.apply_rate(self.DATA, "2026-12-24", 1330.04)
        self.assertTrue(changed)
        self.assertEqual(new["rates"][-1], ["2026-12-24", 1330.0])
        self.assertEqual(new["updated"], "2026-12-24")
        self.assertEqual(len(new["rates"]), 4)

    def test_duplicate_date_overwritten(self):
        new, changed = ur.apply_rate(self.DATA, "2026-12-22", 1338.88)
        self.assertTrue(changed)
        self.assertEqual(new["rates"], [["2026-12-21", 1342.4], ["2026-12-22", 1338.9], ["2026-12-23", 1337.6]])
        self.assertEqual(new["updated"], "2026-12-23")

    def test_out_of_order_input_sorted(self):
        data = dict(self.DATA)
        data["rates"] = [["2026-12-23", 1337.6], ["2026-12-21", 1342.4]]
        new, _ = ur.apply_rate(data, "2026-12-22", 1331.5)
        self.assertEqual([p[0] for p in new["rates"]], ["2026-12-21", "2026-12-22", "2026-12-23"])

    def test_trims_to_365_days(self):
        data = dict(self.DATA)
        data["rates"] = [["2025-12-22", 1400.0], ["2025-12-23", 1401.0], ["2026-12-23", 1337.6]]
        new, _ = ur.apply_rate(data, "2026-12-23", 1337.6)
        dates = [p[0] for p in new["rates"]]
        self.assertEqual(dates, ["2025-12-23", "2026-12-23"])  # 2025-12-22 제거, 365일 경계 유지

    def test_same_rate_no_change(self):
        new, changed = ur.apply_rate(self.DATA, "2026-12-23", 1337.6)
        self.assertFalse(changed)
        self.assertEqual(new["rates"], self.DATA["rates"])

    def test_bad_date_rejected(self):
        with self.assertRaises(ValueError):
            ur.apply_rate(self.DATA, "2026-13-40", 1330.0)

    def test_bad_rate_rejected(self):
        with self.assertRaises(ur.FetchError):
            ur.apply_rate(self.DATA, "2026-12-24", 50.0)

    def test_invalid_existing_rates_ignored(self):
        data = dict(self.DATA)
        data["rates"] = [["bad", 1300], ["2026-12-23", 1337.6], ["2026-12-22", "x"]]
        new, _ = ur.apply_rate(data, "2026-12-24", 1330.0)
        self.assertEqual(new["rates"], [["2026-12-23", 1337.6], ["2026-12-24", 1330.0]])

    def test_validate_and_roundtrip(self):
        new, _ = ur.apply_rate(self.DATA, "2026-12-24", 1330.04)
        ur.validate_data(new)
        text = ur.format_data_json(new)
        parsed = json.loads(text)
        self.assertEqual(parsed, new)
        self.assertEqual(parsed["events"], self.DATA["events"])

    def test_validate_detects_mismatch(self):
        bad = dict(self.DATA)
        bad["updated"] = "2026-12-24"
        with self.assertRaises(ValueError):
            ur.validate_data(bad)


class MainTests(unittest.TestCase):
    def _write(self, tmp, data):
        path = os.path.join(tmp, "data.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(ur.format_data_json(data))
        return path

    def test_main_writes_on_change(self):
        data = ApplyTests.DATA
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, data)
            with mock.patch.object(ur, "fetch_rate", return_value=("2026-12-24", 1330.0, "frankfurter")):
                self.assertEqual(ur.main([path]), 0)
            with open(path, encoding="utf-8") as fh:
                out = json.load(fh)
            self.assertEqual(out["updated"], "2026-12-24")
            self.assertEqual(out["rates"][-1], ["2026-12-24", 1330.0])

    def test_main_noop_when_unchanged(self):
        data = ApplyTests.DATA
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, data)
            before = open(path, encoding="utf-8").read()
            with mock.patch.object(ur, "fetch_rate", return_value=("2026-12-23", 1337.6, "frankfurter")):
                self.assertEqual(ur.main([path]), 0)
            self.assertEqual(open(path, encoding="utf-8").read(), before)

    def test_main_dry_run(self):
        data = ApplyTests.DATA
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, data)
            before = open(path, encoding="utf-8").read()
            with mock.patch.object(ur, "fetch_rate", return_value=("2026-12-24", 1330.0, "frankfurter")):
                self.assertEqual(ur.main([path, "--dry-run"]), 0)
            self.assertEqual(open(path, encoding="utf-8").read(), before)

    def test_main_fetch_failure_exit_1(self):
        data = ApplyTests.DATA
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, data)
            with mock.patch.object(ur, "fetch_rate", side_effect=ur.FetchError("down")):
                self.assertEqual(ur.main([path]), 1)

    def test_main_bad_file_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(ur.main([os.path.join(tmp, "nope.json")]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
