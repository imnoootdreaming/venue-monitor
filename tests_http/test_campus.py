from contextlib import closing
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import http_inventory as inventory
import monitor


class CampusTests(unittest.TestCase):
    def test_config_routes_only_to_selected_venues(self):
        expected = {"翔安": {"badminton": (13, 11, 3), "gym": (16, 14, 8)},
                    "思明": {"badminton": (9, 8, 3), "gym": (6, 6, 8)}}
        with TemporaryDirectory() as directory, patch.object(monitor, "ROOT", Path(directory)):
            config = Path(directory) / "config.toml"
            base = 'interval_minutes=1\nchannel="desktop"\n'
            config.write_text(base, encoding="utf-8")
            self.assertEqual(monitor.settings()[3], "翔安")
            config.write_text(base + 'campus="未知"', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "campus"):
                monitor.settings()
            for campus, mapping in expected.items():
                for sports in [["badminton"], ["gym"], ["badminton", "gym"]]:
                    with self.subTest(campus=campus, sports=sports):
                        config.write_text(base + f'campus="{campus}"\nsports={json.dumps(sports)}', encoding="utf-8")
                        _, _, selected, location, _, _ = monitor.settings()
                        with patch.object(inventory, "ReadOnlyClient") as client, patch.object(
                                inventory, "load_monitor_session", return_value={"cookie": "test"}):
                            api = client.return_value
                            api.query.side_effect = [
                                {"name": inventory.VENUES[campus][s].name, "user_range": [1],
                                 "venue": [{"category_id": mapping[s][2], "list": [{"venue_id": mapping[s][1]}]}]}
                                for s in sports]
                            api.inspect.return_value = ({}, {})
                            list(monitor.selected_observations(selected, "http", monitor.now().date(), campus=location))
                            self.assertEqual([c.args[1]["id"] for c in api.query.call_args_list],
                                             [mapping[s][0] for s in sports])
                            self.assertEqual([c.args[0] for c in api.inspect.call_args_list],
                                             [dict(zip(("stadium_id", "venue_id", "category_id"), mapping[s]),
                                                   user_range=[1]) for s in sports])

    def test_switch_back_does_not_repeat_same_opening(self):
        at = monitor.now()
        day = at.date() + timedelta(days=1)
        slot = (day.isoformat(), "19:00", "20:00", "01")
        calls = []
        with TemporaryDirectory() as directory:
            for campus in ("翔安", "思明", "翔安"):
                filename = inventory.VENUES[campus]["badminton"].state_file
                with closing(monitor.database(Path(directory) / filename)) as db, patch.object(
                        monitor, "selected_observations", return_value=[("badminton", day, {slot: "5"}, None)]):
                    monitor.poll(db, "http", "desktop", at, campus=campus,
                                 send=lambda channel, title, body: calls.append(title))
        self.assertEqual(len(calls), 2)
        self.assertIn("翔安", calls[0])
        self.assertIn("思明校区风雨球馆", calls[1])
