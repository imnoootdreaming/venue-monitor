"""桌面多选场次经过保存、重开、后台读取后应保持一致。"""
import gc
import runpy
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import unittest
from pathlib import Path
from unittest.mock import patch

import monitor

gui = runpy.run_path(str(Path(monitor.ROOT) / "desktop.pyw"))


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipUnless(sys.platform == "win32", "Windows desktop")
class DesktopTest(unittest.TestCase):
    def setUp(self):
        # Release destroyed Tk interpreters on the UI thread before worker tests.
        self.addCleanup(gc.collect)

    def test_avatar_click_does_nothing_and_account_menu_still_opens(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "session"
            path.touch()
            root = tk.Tk()
            self.addCleanup(root.destroy)
            root.attributes("-alpha", 0)
            with patch.dict(gui["App"].__init__.__globals__, PREFS=folder/"prefs",
                            MONITOR_SESSION=path, load_session=lambda _: {}):
                app = gui["App"](root)
                root.update()
                with patch("tkinter.messagebox.askokcancel") as prompt:
                    app.account.event_generate("<Button-1>", x=19, y=20)
                    prompt.assert_not_called()
                self.assertIsNone(app.panel)
                app.account.event_generate("<Button-1>", x=app.account.winfo_width()-20, y=20)
                self.assertEqual([w["text"] for w in app.panel.winfo_children()], ["退出账号"])
                panel = app.panel
                app.account.event_generate("<Button-1>", x=19, y=20)
                self.assertIs(app.panel, panel)

    def test_notification_draft_and_saved_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs = Path(directory) / "prefs.json"
            prefs.write_text("{}", encoding="utf-8")
            profile = dict(channel="desktop", desktop=True, credentials={"BARK_DEVICE_KEY": "previous-key"})
            monitor.save_notice_profile(prefs, profile)
            root = tk.Tk()
            root.withdraw()
            self.addCleanup(root.destroy)
            with patch.dict(gui["App"].__init__.__globals__, PREFS=prefs), patch.dict(monitor.os.environ):
                app = gui["App"](root)
                def click(text):
                    next(w for w in descendants(app.panel)
                         if isinstance(w, (tk.Button, tk.Checkbutton)) and w["text"] == text).invoke()
                def open_bark():
                    app.options("bell")
                    click("Bark")
                    return next(w for w in descendants(app.panel) if isinstance(w, ttk.Entry))
                entry = open_bark()
                self.assertEqual(entry.get(), "previous-key")
                self.assertTrue(entry["show"])
                entry.delete(0, "end")
                click("保存")
                self.assertIsNotNone(app.panel)
                entry.insert(0, "draft-key")
                with patch.object(monitor, "send_test_notification", return_value={"bark": False, "desktop": True}) as send, \
                     patch("tkinter.messagebox.showinfo") as popup:
                    click("测试当前配置")
                    self.wait_for(root, lambda: not app.testing_notice)
                    self.assertEqual(send.call_args.args[1], ("desktop", "bark"))
                    self.assertEqual(send.call_args.args[2]["BARK_DEVICE_KEY"], "draft-key")
                    self.assertIn("发送失败", popup.call_args.args[1])
                    self.assertEqual(monitor.desktop_notice_profile(prefs), profile)
                    app.options("bell")
                    app.test_button.invoke()
                    self.wait_for(root, lambda: not app.testing_notice)
                    self.assertEqual(send.call_args.args[1], ("desktop",))
                entry = open_bark()
                self.assertEqual(entry.get(), "previous-key")
                entry.delete(0, "end")
                entry.insert(0, "saved-key")
                click("保存")
                self.assertIsNone(app.panel)
                self.assertEqual(monitor.settings(prefs)[1], ("desktop", "bark"))
                self.assertEqual(monitor.os.environ["BARK_DEVICE_KEY"], "saved-key")
                self.assertNotIn(b"saved-key", prefs.with_name("desktop-notifications.dpapi").read_bytes())
                app.options("bell")
                click("Bark")
                click("保存")
                self.assertEqual(open_bark().get(), "saved-key")
                click("ntfy")
                entries = [w for w in descendants(app.panel) if isinstance(w, ttk.Entry)]
                entries[1].insert(0, "sample-topic")
                click("保存")
                self.assertEqual(monitor.settings(prefs)[1], ("desktop", "bark", "ntfy"))

    def test_start_stop_child(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            session = folder / "session"
            session.touch()
            (folder / "monitor.py").write_text(
                "import time\nprint('监控已启动', flush=True)\ntime.sleep(30)\n", encoding="utf-8")
            with patch.dict(gui["App"].__init__.__globals__, ROOT=folder, PREFS=folder/"prefs.json",
                            MONITOR_SESSION=session):
                root = tk.Tk()
                root.withdraw()
                try:
                    app = gui["App"](root)
                    app.main.invoke()
                    proc = app.proc
                    self.assertIsNotNone(proc)
                    try:
                        self.wait_for(root, lambda: app.status.get() != "正在启动")
                        self.assertEqual(app.main["text"], "停止监控")
                        app.main.invoke()
                        self.wait_for(root, lambda: app.proc is None)
                        self.assertIsNotNone(proc.poll())
                        self.assertEqual(app.main["text"], "开始监控")
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()
                finally:
                    root.destroy()

    def wait_for(self, root, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        self.assertTrue(condition())

    def test_checkbox_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs = Path(directory) / "prefs.json"
            with patch.dict(gui["App"].__init__.__globals__, PREFS=prefs):
                self.root = tk.Tk()
                self.root.withdraw()
                self.addCleanup(self.root.destroy)
                app = gui["App"](self.root)
                app.change_campus("思明")
                app.sports["gym"].set(True)
                app.pick("gym")
                controls = list(descendants(self.root))
                expected = ["14:30-16:10", "19:30-21:00"]
                for check in controls:
                    if isinstance(check, tk.Checkbutton) and "-" in check["text"]:
                        if check["text"] in expected:
                            check.select()
                        else:
                            check.deselect()
                next(w for w in controls if isinstance(w, tk.Button) and w["text"] == "确定").invoke()
                app.change_campus("翔安")
                app.change_campus("思明")
                self.assertEqual(app.slots("gym"), expected)
                gui["save_json"](prefs, app.values())
                self.assertEqual(monitor.settings(prefs)[-1]["gym"],
                                 [("14:30", "16:10"), ("19:30", "21:00")])
                app.body.destroy()
                reopened = gui["App"](self.root)
                self.assertEqual(reopened.slots("gym"), expected)
                self.assertEqual(reopened.campus, "思明")
