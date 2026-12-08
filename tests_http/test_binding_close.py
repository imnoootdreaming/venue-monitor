from unittest import TestCase
from unittest.mock import patch
import http_inventory as inventory
from pathlib import Path
from tempfile import TemporaryDirectory


class BindingCloseTest(TestCase):
    def test_closes_verified_window_only_after_save(self):
        events = []
        with (TemporaryDirectory() as folder,
              patch.object(inventory.binding_log, "DIRECTORY", Path(folder)),
              patch("xmu_sports.binding.BindingWindow") as factory,
              patch.object(inventory, "interactive_session", return_value={}) as start,
              patch.object(inventory, "query_inventory", side_effect=lambda *args: events.append("verify")),
              patch.object(inventory, "save_session", side_effect=lambda *args: events.append("save")) as save):
            window = factory.return_value
            window.close_after_binding.side_effect = lambda: events.append("close") or True
            self.assertTrue(inventory.bind_monitor())
            start.assert_called_once_with("badminton", "翔安", window=window)
            self.assertEqual(events, ["verify", "save", "close"])
            save.side_effect = OSError("disk full")
            with self.assertRaises(OSError):
                inventory.bind_monitor()
            window.close_after_binding.assert_called_once()
            files = list(Path(folder).glob("binding-*.log"))
            self.assertEqual(len(files), 2)
            output = "".join(f.read_text(encoding="utf-8") for f in files)
            self.assertIn("完成 请求关闭厦大体育窗口", output)
            self.assertIn("失败 加密保存会话", output)
