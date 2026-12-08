"""Interactive first-time binding using the current mini-program window."""
import ctypes
from ctypes import wintypes
import time

from . import binding_log
from .windows_ui import (
    desktop_context, find_windows, foreground_target, invoke_visible_label,
    open_mini_menu, restore_target, stadium_page, visible_text_controls,
)


class BindingWindow:
    def __init__(self):
        from pywinauto import Desktop
        self.desktop = Desktop(backend="uia")
        self.root = None
        self.window = None

    def bind(self, *, activate=True):
        windows = find_windows()
        if len(windows) != 1:
            raise RuntimeError("mini_program_window_not_unique_or_not_open")
        chosen = windows[0]
        context = desktop_context(chosen["pid"], chosen["hwnd"])
        if context["input_desktop"] != "Default" or context["lock_screen_foreground"]:
            raise RuntimeError("interactive_desktop_locked_or_unavailable")
        if activate:
            chosen = restore_target(chosen)
            time.sleep(0.1)
            if not foreground_target(chosen["hwnd"], chosen["pid"]):
                # Restoring an actually minimized window is supported by WMPF.
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.IsIconic.argtypes = [wintypes.HWND]
                user32.ShowWindowAsync(chosen["hwnd"], 6)
                deadline = time.monotonic() + 2
                while not user32.IsIconic(chosen["hwnd"]) and time.monotonic() < deadline:
                    time.sleep(0.05)
                matches = [item for item in find_windows() if item["hwnd"] == chosen["hwnd"]]
                if len(matches) != 1:
                    raise RuntimeError("window_changed_while_restoring")
                chosen = matches[0]
                chosen = restore_target(chosen)
                time.sleep(0.1)
                if not foreground_target(chosen["hwnd"], chosen["pid"]):
                    raise RuntimeError("mini_program_foreground_activation_failed")
        self.window = chosen
        self.root = self.desktop.window(handle=chosen["hwnd"]).wrapper_object()
        return self.root

    def close_after_binding(self):
        """Request a normal close only for the final verified mini-program window."""
        hwnd, pid = self.window["hwnd"], self.window["pid"]
        def still_visible():
            return any(w["hwnd"] == hwnd and w["pid"] == pid and w["visible"]
                       for w in find_windows())

        if not still_visible():
            return True
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        post = user32.PostMessageW
        post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        post.restype = wintypes.BOOL
        if not post(hwnd, 0x0010, 0, 0):  # WM_CLOSE
            return not still_visible()
        deadline = time.monotonic() + 2
        while still_visible():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def page(self):
        self.bind(activate=False)
        return stadium_page(self.root)

    def labels(self):
        return {control.element_info.name for control in visible_text_controls(self.root)}

    def wait(self, predicate, timeout=20):
        from comtypes import COMError
        from pywinauto.findwindows import ElementNotFoundError
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                self.bind(activate=False)
                if predicate():
                    return
            except RuntimeError as error:
                if str(error) == "interactive_desktop_locked_or_unavailable":
                    raise
            except (COMError, ElementNotFoundError):
                # Re-entry/navigation can destroy a window between discovery
                # and UIA binding. Only re-observe; do not repeat an input.
                pass
            time.sleep(0.15)
        raise RuntimeError("page_or_data_did_not_become_ready")

    def invoke(self, label):
        self.bind()
        invoke_visible_label(self.root, label)

    def route(self, label, path, ready_label):
        with binding_log.step("进入" + label):
            self.invoke(label)
            self.wait(lambda: (self.page() or {}).get("path") == path and ready_label in self.labels())

    def prepare(self, label="羽毛球", name="翔安校区羽毛球场", stadium=13):
        with binding_log.step("定位并激活厦大体育窗口"):
            self.bind()
        # Re-entry only navigates away; it never cancels an existing order.
        # This also recovers from yesterday's unfinished confirmation page.
        if "重新进入" not in self.labels():
            open_mini_menu(self.root, self.window["rectangle"])
            self.wait(lambda: "重新进入" in self.labels(), timeout=3)
        try:
            invoke_visible_label(self.root, "重新进入")
        except Exception:
            # The invoked control is destroyed during a successful restart.
            pass
        self.wait(lambda: "场馆预约" in {c.element_info.name for c in self.root.descendants()}, timeout=20)
        self.route("场馆预约", "/bdlp_h5_fitness_test/view/stadium/home.html", label)
        page = self.page()
        if not page or not page["parameters"].get("uid") or not page["parameters"].get("token"):
            raise RuntimeError("normal_entry_identity_not_available")
        entry_parameters = dict(page["parameters"])
        self.route(label, "/bdlp_h5_fitness_test/view/stadium/type-list.html", name)
        self.route(name, "/bdlp_h5_fitness_test/view/stadium/detail.html", name)
        if (self.page() or {}).get("parameters", {}).get("id") != str(stadium):
            raise RuntimeError("wrong_stadium")
        return entry_parameters
