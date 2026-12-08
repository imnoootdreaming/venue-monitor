from contextlib import closing
from datetime import datetime, time, timedelta
import unittest
from unittest.mock import patch

import monitor


class TimeWindowTests(unittest.TestCase):
    def test_card_preserves_availability_after_notification(self):
        at = datetime(2026, 12, 8, 12, tzinfo=monitor.CST)
        day = at.date()
        slots = {(str(day), start, end, court): "0" for start, end, court in [
            ("10:00", "11:00", "01"), ("18:00", "19:00", "05"), ("18:00", "19:00", "02")]}
        rows = [("badminton", day, slots, None),
                ("badminton", day+timedelta(days=1), None, ValueError("offline"))]
        with closing(monitor.database(":memory:")) as db, patch.object(monitor, "selected_observations", return_value=rows):
            for expected in ({"desktop": [1, 0]}, {}):
                snapshot = {}
                monitor.poll(db, "http", "desktop", at, send=lambda *args: None, summary=snapshot)
                self.assertEqual(snapshot["deliveries"], expected)
                days = snapshot["sports"]["badminton"]
                self.assertEqual(days[str(day)]["slots"], ["18:00–19:00 · 02、05 号场"])
                self.assertEqual(days[str(day+timedelta(days=1))]["error"], "查询失败")

    def test_empty_and_invalid_configuration(self):
        self.assertEqual(monitor.time_settings({}, "思明"), ((time(9), time(19)), {}))
        cfg = dict(monitor_start="", monitor_end="", slot_windows={"gym": [], "badminton": []})
        self.assertEqual(monitor.time_settings(cfg, "翔安")[0], (time(9), time(19)))
        for invalid in [dict(monitor_start="9:30"), dict(monitor_end="08:00"),
                        dict(slot_windows={"gym": "19:00-21:00"}),
                        dict(slot_windows={"gym": ["24:00-26:00"]}),
                        dict(slot_windows={"gym": ["21:00-18:00"]})]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                monitor.time_settings(invalid, "翔安")

    def test_schedule_and_slot_boundaries(self):
        hours, windows = monitor.time_settings(dict(monitor_start="08:15", monitor_end="22:10",
            slot_windows={"gym": ["14:30-16:10", "19:00-21:00"], "badminton": ["18:00-19:00"]}), "思明")
        day = datetime(2026, 12, 8, tzinfo=monitor.CST)
        opening, closing_time = monitor.window(day.date(), hours)
        self.assertEqual(opening, day.replace(hour=8, minute=15))
        self.assertEqual(closing_time, day.replace(hour=22, minute=10))
        for at, expected in [(day, opening), (opening, opening + timedelta(minutes=3)),
                             (closing_time - timedelta(minutes=1), closing_time),
                             (closing_time, opening + timedelta(days=1))]:
            self.assertEqual(monitor.next_tick(at, at, 3, hours), expected)
        slots = [(day, a, b, "A") for a, b in [("14:30", "16:10"), ("18:30", "19:20"), ("19:30", "21:00")]]
        self.assertEqual(monitor.matching_slots(slots, windows["gym"]), [slots[0], slots[2]])
        self.assertEqual(monitor.matching_slots(slots, windows["badminton"]), [])

    def test_filter_change_preserves_delivery_history(self):
        at = datetime(2026, 12, 8, 9, tzinfo=monitor.CST)
        day = at.date()
        slot = (day.isoformat(), "19:30", "21:00", "A")
        calls = []
        with closing(monitor.database(":memory:")) as db:
            def check(periods, available=True):
                slots = {slot: "0"} if available else {}
                with patch.object(monitor, "selected_observations", return_value=[("gym", day, slots, None)]):
                    monitor.poll(db, "http", "desktop", at, databases={"gym": db}, campus="思明",
                                 slot_windows={"gym": periods}, send=lambda *args: calls.append(args))
            excluded = [("14:30", "16:10")]
            check(excluded)
            self.assertEqual(len(calls), 0)
            check([])
            check(excluded)
            check([])
            self.assertEqual(len(calls), 1)
            check(excluded, available=False)
            check([])
            self.assertEqual(len(calls), 2)
