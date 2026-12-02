"""Locate the signed-in mini-program and navigate its visible controls."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import time
import urllib.parse

def find_windows() -> list[dict]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    results = []

    @callback_type
    def visit(hwnd, _):
        size = user32.GetWindowTextLengthW(hwnd)
        if size:
            text = ctypes.create_unicode_buffer(size + 1)
            user32.GetWindowTextW(hwnd, text, size + 1)
            if text.value == "厦大体育":
                rectangle = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rectangle))
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                results.append({
                    "hwnd": int(hwnd), "title": text.value, "pid": pid.value,
                    "visible": bool(user32.IsWindowVisible(hwnd)),
                    "minimized": bool(user32.IsIconic(hwnd)),
                    "rectangle": [rectangle.left, rectangle.top, rectangle.right, rectangle.bottom],
                })
        return True

    user32.EnumWindows(visit, 0)
    return results


def desktop_context(target_pid: int, target_hwnd: int) -> dict:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetProcessWindowStation.restype = wintypes.HANDLE
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    foreground_pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(foreground_pid))
    process = kernel32.OpenProcess(0x1000, False, foreground_pid.value)
    lock_screen_foreground = False
    try:
        executable = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(executable))
        if process and kernel32.QueryFullProcessImageNameW(process, 0, executable, ctypes.byref(size)):
            lock_screen_foreground = Path(executable.value).name.lower() in {"lockapp.exe", "logonui.exe", "credentialuibroker.exe"}
    finally:
        if process:
            kernel32.CloseHandle(process)
    def name(handle):
        value = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        return value.value if user32.GetUserObjectInformationW(handle, 2, value, ctypes.sizeof(value), ctypes.byref(needed)) else None
    sessions = {}
    for key, pid in (("executor", kernel32.GetCurrentProcessId()), ("target", target_pid)):
        value = wintypes.DWORD()
        sessions[key] = value.value if kernel32.ProcessIdToSessionId(pid, ctypes.byref(value)) else None
    input_desktop = user32.OpenInputDesktop(0, False, 1)
    input_error = ctypes.get_last_error() if not input_desktop else None
    try:
        return {"session_ids": sessions,
                "window_station": name(user32.GetProcessWindowStation()),
                "thread_desktop": name(user32.GetThreadDesktop(kernel32.GetCurrentThreadId())),
                "input_desktop": name(input_desktop) if input_desktop else None,
                "input_desktop_error": input_error,
                "lock_screen_foreground": lock_screen_foreground,
                "target_is_foreground": int(user32.GetForegroundWindow() or 0) == target_hwnd}
    finally:
        if input_desktop:
            user32.CloseDesktop(input_desktop)


def foreground_target(hwnd: int, pid: int) -> bool:
    context = desktop_context(pid, hwnd)
    if context["input_desktop"] != "Default" or context["lock_screen_foreground"]:
        raise RuntimeError("The normal interactive desktop is not active")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    current = kernel32.GetCurrentThreadId()
    previous = user32.GetForegroundWindow()
    foreground_thread = user32.GetWindowThreadProcessId(previous, None) if previous else 0
    attached = bool(foreground_thread and foreground_thread != current and user32.AttachThreadInput(current, foreground_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        deadline = time.monotonic() + 0.7
        while int(user32.GetForegroundWindow() or 0) != hwnd and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        if attached:
            user32.AttachThreadInput(current, foreground_thread, False)
    return int(user32.GetForegroundWindow() or 0) == hwnd


def restore_target(window: dict, *, timeout: float = 5.0) -> dict:
    context = desktop_context(window["pid"], window["hwnd"])
    if context["input_desktop"] != "Default" or context["lock_screen_foreground"]:
        raise RuntimeError("The normal interactive desktop is not active")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindowAsync.restype = wintypes.BOOL
    if not user32.ShowWindowAsync(window["hwnd"], 9 if window["minimized"] else 5):
        raise RuntimeError("The requested window restore could not be started")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = find_windows()
        matches = [item for item in current if item["hwnd"] == window["hwnd"] and item["pid"] == window["pid"]]
        if len(matches) != 1:
            raise RuntimeError("The target window changed while being restored")
        restored = matches[0]
        if restored["visible"] and not restored["minimized"]:
            return restored
        time.sleep(0.1)
    raise RuntimeError("The requested window did not restore in time")


def visible_text_controls(root):
    bounds = root.rectangle()
    result = []
    for control in root.descendants():
        if control.element_info.control_type != "Text":
            continue
        rectangle = control.rectangle()
        if rectangle.right > bounds.left and rectangle.left < bounds.right and rectangle.bottom > bounds.top and rectangle.top < bounds.bottom:
            result.append(control)
    return result


def invoke_visible_label(root, label: str) -> None:
    def matching():
        return [control for control in root.descendants() if control.element_info.control_type == "Text" and control.element_info.name == label]
    def in_view(control):
        bounds = root.rectangle()
        if label != "重新进入":
            frames = [item for item in root.descendants(control_type="Document") if item.element_info.name == "Page-Frame"]
            if len(frames) == 1:
                bounds = frames[0].rectangle()
        rectangle = control.rectangle()
        return rectangle.width() > 0 and rectangle.height() > 0 and rectangle.left >= bounds.left and rectangle.right <= bounds.right and rectangle.top >= bounds.top and rectangle.bottom <= bounds.bottom
    matches = matching()
    if len(matches) == 1 and not in_view(matches[0]):
        for item in (matches[0], matches[0].parent()):
            try:
                action = item.iface_scroll_item
            except Exception:
                continue
            action.ScrollIntoView()
            time.sleep(0.15)
            break
        from pywinauto import mouse
        for _ in range(3):
            matches = matching()
            if len(matches) == 1 and in_view(matches[0]):
                break
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.restype = wintypes.HWND
            if int(user32.GetForegroundWindow() or 0) != root.handle:
                raise RuntimeError("The target is not in the foreground; no scroll was sent")
            bounds = root.rectangle()
            mouse.scroll(coords=(int((bounds.left+bounds.right)/2), int((bounds.top+bounds.bottom)/2)), wheel_dist=-4)
            time.sleep(0.15)
    matches = [control for control in matching() if in_view(control)]
    if len(matches) != 1:
        raise RuntimeError("The requested navigation label is not uniquely visible")
    control = matches[0]
    for _ in range(3):
        if control.element_info.control_type in {"Document", "Window"}:
            break
        try:
            action = control.iface_invoke
        except Exception:
            control = control.parent()
            continue
        action.Invoke()
        return
    # Native WXML cards can expose text without an Invoke pattern. Only use a
    # mouse click after verifying the exact label, its viewport, and foreground.
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    if int(user32.GetForegroundWindow() or 0) != root.handle:
        raise RuntimeError("The target is not in the foreground; no click was sent")
    matches[0].click_input()


def open_mini_menu(root, bounds) -> None:
    left, top, right, bottom = bounds
    headers = []
    for control in root.descendants():
        rectangle = control.rectangle()
        if control.element_info.control_type == "Group" and rectangle.top >= top and rectangle.bottom <= top + 60 and rectangle.left > left + (right-left) * 0.7:
            try:
                control.iface_invoke
                headers.append(control)
            except Exception:
                continue
    headers.sort(key=lambda control: control.rectangle().left)
    if len(headers) != 4:
        raise RuntimeError("The known four mini-program header controls are not uniquely identified")
    headers[0].iface_invoke.Invoke()


def stadium_page(root):
    urls = set()
    for control in root.descendants(control_type="Document"):
        try:
            value = control.iface_value.CurrentValue
        except Exception:
            continue
        if isinstance(value, str) and value.startswith("https://xdty.xmu.edu.cn/"):
            urls.add(value)
    if len(urls) != 1:
        return None
    parsed = urllib.parse.urlsplit(urls.pop())
    if parsed.scheme != "https" or parsed.hostname != "xdty.xmu.edu.cn":
        return None
    return {"path": parsed.path, "parameters": dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))}
