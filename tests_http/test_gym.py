import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import http_inventory as inventory
import monitor


class GymTests(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).parent / "fixtures/xiang_an_gym_2026-12-08.json"
        self.data = json.loads(fixture.read_text(encoding="utf-8"))
        self.day = date(2026, 12, 9)
        self.config = {"info": {"isCanAppoint": self.data["isCanAppoint"]}}
        rows = self.data["time_slot_list"]
        self.data["date_list"] = [{"date_int": d} for d in sorted({r["date"] for r in rows})]
        self.data["column_list"] = [{"column_id": "67", "name": "爱秋体育馆健身房"}]
        for row in rows:
            row["slots"][0]["date"] = row["date"]
        self.cell = rows[-1]["slots"][0]

    def parse(self, day=None):
        return inventory.slots_for_day(self.data, self.config, day or self.day, [67], "gym")

    def test_live_sample_and_one_released_place(self):
        self.assertEqual(self.parse(date(2026, 12, 8)), {})
        self.assertEqual(self.parse(), {})
        self.cell["selected"] -= 1
        slots = self.parse()
        self.assertEqual(slots, {("2026-12-09", "19:30", "21:00", "爱秋体育馆健身房"): "0"})
        title, body = monitor.message(slots, slots, "gym")
        self.assertIn("健身房", title)
        self.assertIn("19:30–21:00", body)
        self.assertNotIn("号场", body)
        self.config["info"]["isCanAppoint"] = False
        self.assertEqual(self.parse(), {})

    def test_partial_day_is_unknown(self):
        self.data["time_slot_list"].pop()
        with self.assertRaisesRegex(ValueError, "不完整"):
            self.parse()

    def test_subscriptions(self):
        with TemporaryDirectory() as folder, patch.object(monitor, "ROOT", Path(folder)):
            path = Path(folder) / "config.toml"
            for value, expected in [("", ("badminton",)), ('["badminton"]', ("badminton",)),
                                    ('["gym"]', ("gym",)), ('["gym","badminton"]', ("gym","badminton")),
                                    ("[]", None), ('["other"]', None), ('["gym","gym"]', None)]:
                with self.subTest(value=value):
                    path.write_text('interval_minutes=1\nchannel="desktop"\n' +
                                    (f"sports={value}" if value else ""), encoding="utf-8")
                    if expected is None:
                        with self.assertRaisesRegex(ValueError, "sports"):
                            monitor.settings()
                    else:
                        self.assertEqual(monitor.settings()[2], expected)

    def test_reopening_failure_isolation_and_shared_login_alert(self):
        states = {s: monitor.database(":memory:") for s in ("badminton", "gym")}
        for db in states.values():
            self.addCleanup(db.close)
        at = datetime(2026, 12, 8, 12, tzinfo=monitor.CST)
        calls = []
        def send(channel, title, body):
            calls.append(title)

        def poll_with(error):
            def fetch(sport, campus):
                if sport == "badminton" or isinstance(error, monitor.LoginRequired):
                    raise error
                return self.data, self.config, [67]
            with patch.object(inventory, "fetch_inventory", side_effect=fetch):
                monitor.poll(states["badminton"], "http", "desktop", at, send=send, databases=states)

        self.cell["selected"] = 94
        poll_with(ValueError("badminton unavailable"))
        self.cell["selected"] = 93
        poll_with(ValueError("badminton unavailable"))
        self.assertEqual(len(calls), 1)
        self.cell["selected"] = 95
        poll_with(ValueError("badminton unavailable"))
        self.cell["selected"] = 94
        poll_with(ValueError("badminton unavailable"))
        self.assertEqual(calls, ["翔安健身房 · 新增 1 个可预约时段"] * 2)
        poll_with(monitor.LoginRequired("expired"))
        poll_with(monitor.LoginRequired("expired"))
        self.assertEqual(calls[2:], ["厦大体育 · 需要重新登录"])
