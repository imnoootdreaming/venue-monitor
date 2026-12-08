import logging
from datetime import datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import monitor


class StartupTest(unittest.TestCase):
    def test_run_and_once_open_both_databases_and_poll(self):
        settings = (1, ("desktop",), ("badminton", "gym"), "翔安", (time(9), time(19)), {})
        at = datetime(2026, 12, 8, 10, tzinfo=monitor.CST)
        with (TemporaryDirectory() as directory,
              patch.object(monitor, "DATA", Path(directory)),
              patch.object(monitor, "settings", return_value=settings),
              patch.object(monitor, "now", return_value=at),
              patch.object(monitor, "RotatingFileHandler", return_value=logging.NullHandler()),
              patch.object(monitor, "selected_observations", return_value=[]) as observe):
            with patch("sys.argv", ["monitor.py", "run"]), patch.object(monitor.clock, "sleep", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    monitor.main()
            with patch("sys.argv", ["monitor.py", "once"]):
                self.assertEqual(monitor.main(), 0)
            self.assertEqual(observe.call_count, 2)
            for filename in ("state.sqlite3", "gym-state.sqlite3"):
                self.assertTrue((Path(directory) / filename).is_file())
