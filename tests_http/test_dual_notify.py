from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

import monitor as m


class DualNotifyTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "state.sqlite3"
        self.db = m.database(self.path)
        self.addCleanup(lambda: self.db.close())
        self.at = m.now()
        self.day = self.at.date() + timedelta(days=1)
        self.slot = (self.day.isoformat(), "19:00", "20:00", "01")
        self.slots = {self.slot}
        self.fail = set()
        self.calls = []

    def send(self, channel, title, body):
        self.calls.append(channel)
        if channel in self.fail:
            raise RuntimeError("offline")

    def read(self, reader, day):
        return self.slots if day == self.day else set()

    def poll(self, read=None):
        return m.poll(self.db, None, ("bark", "desktop"), self.at, read or self.read, self.send)

    def test_each_channel_attempted_and_only_failed_channel_retried_after_restart(self):
        self.fail.add("desktop")
        self.assertFalse(self.poll())
        self.assertCountEqual(self.calls, ["desktop", "bark"])
        self.calls.clear()
        self.fail.clear()
        self.db.close()
        self.db = m.database(self.path)
        self.assertTrue(self.poll())
        self.assertTrue(self.poll())
        self.assertEqual(self.calls, ["desktop"])
        self.slots.clear()
        self.poll()
        self.slots.add(self.slot)
        self.calls.clear()
        self.poll()
        self.assertCountEqual(self.calls, ["desktop", "bark"])

    def test_closed_slot_is_not_retried_and_old_delivered_slots_do_not_repeat(self):
        with self.db:
            self.db.execute("INSERT INTO openings VALUES (?,?,?,?,0)", self.slot)
        self.poll()
        self.assertEqual(self.calls, [])
        with self.db:
            self.db.execute("UPDATE openings SET pending=1")
        self.fail.add("bark")
        self.assertFalse(self.poll())
        self.assertCountEqual(self.calls, ["desktop", "bark"])
        self.slots.clear()
        self.calls.clear()
        self.assertTrue(self.poll())
        self.assertEqual(self.calls, [])

    def test_login_alert_independent_and_rearmed_after_recovery(self):
        def expired(reader, day):
            raise m.LoginRequired("expired")
        self.fail.add("bark")
        self.poll(expired)
        self.fail.clear()
        self.poll(expired)
        self.poll(expired)
        self.assertCountEqual(self.calls, ["bark", "desktop", "bark"])
        self.slots.clear()
        self.poll()
        self.calls.clear()
        self.poll(expired)
        self.assertCountEqual(self.calls, ["desktop", "bark"])

    def test_parallel_dispatch_and_channel_settings(self):
        self.assertEqual(m.notification_channels("desktop", True), ("desktop",))
        self.assertEqual(m.notification_channels("ntfy", False), ("ntfy",))
        channels = m.notification_channels("bark", True)
        barrier = Barrier(2)
        def simultaneous(channel, title, body):
            barrier.wait(timeout=3)
        results = dict(m.deliver({ch: ("test", "body") for ch in channels}, simultaneous))
        self.assertEqual(results, {"desktop": True, "bark": True})
