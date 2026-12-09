"""Read display artwork from a user-requested, visible Weixin 4 profile card."""
import base64
import ctypes
import io
from pathlib import Path
import subprocess
import time

from PIL import Image, ImageChops, ImageGrab, ImageStat

from .windows_ui import foreground_target


def png_bytes(image):
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def recognize_name(image):
    script = Path(__file__).resolve().parents[1] / "windows" / "profile-ocr.ps1"
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            input=base64.b64encode(png_bytes(image)), capture_output=True, timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode == 0:
            return result.stdout.decode("utf-8-sig").strip()[:64]
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        pass
    return ""


def profile_regions(header, sidebar, scale):
    # Window shadows differ between Windows themes. Locate the enlarged copy of
    # the sidebar portrait before treating the line on its right as a nickname.
    side = round(72 * scale)
    ref = sidebar.convert("RGB").resize((16, 16), Image.Resampling.BILINEAR)
    if max(ImageStat.Stat(ref).stddev) < 4:
        raise ValueError("头像图像不够清晰，无法确认本人资料卡。")
    best = None
    for y in range(0, min(header.height - side + 1, round(68 * scale)), max(1, round(2 * scale))):
        for x in range(0, min(header.width - side + 1, round(68 * scale)), max(1, round(2 * scale))):
            avatar = header.crop((x, y, x + side, y + side)).resize((16, 16), Image.Resampling.BILINEAR)
            error = sum(ImageStat.Stat(ImageChops.difference(ref, avatar.convert("RGB"))).mean) / 3
            if best is None or error < best[0]:
                best = error, x, y
    if best is None or best[0] > 25:
        raise ValueError("未能匹配本人资料卡头像，请打开微信主界面后重试。")
    _, x, y = best
    left = x + side + round(12 * scale)
    if header.width - left < round(40 * scale):
        raise ValueError("资料卡昵称区域不完整。")
    name = header.crop((left, y, header.width, y + round(30 * scale)))
    return header.crop((x, y, x + side, y + side)), name


def capture_profile():
    import win32api
    from ctypes import wintypes
    import win32con
    import win32gui as gui
    import win32process
    from pywinauto import mouse

    def windows():
        handles = []
        gui.EnumWindows(lambda hwnd, _: handles.append(hwnd), None)
        return handles

    def owner(hwnd):
        return win32process.GetWindowThreadProcessId(hwnd)[1]

    # Use physical pixels on the capture worker, including on mixed-DPI desktops.
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    query_path = ctypes.WinDLL("kernel32", use_last_error=True).QueryFullProcessImageNameW
    query_path.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    mains = []
    for hwnd in windows():
        if gui.GetWindowText(hwnd) not in ("微信", "Weixin", "WeChat") or not gui.IsWindowVisible(hwnd):
            continue
        handle = win32api.OpenProcess(0x1000, False, owner(hwnd))
        try:
            path = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(path))
            executable = Path(path.value).name.lower() if query_path(int(handle), 0, path, ctypes.byref(size)) else ""
        finally:
            handle.Close()
        if executable == "weixin.exe":
            mains.append(hwnd)
    if len(mains) != 1:
        raise ValueError("请打开已登录的电脑版微信主窗口，再点同步。")
    hwnd, = mains
    pid = owner(hwnd)
    if gui.IsIconic(hwnd):
        gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    if not foreground_target(hwnd, pid):
        raise ValueError("无法激活微信，请打开微信主窗口后重试。")
    scale = ctypes.windll.user32.GetDpiForWindow(hwnd) / 96 or 1
    left, top = gui.ClientToScreen(hwnd, (0, 0))
    def point(x, y):
        return left + round(x * scale), top + round(y * scale)
    def root_at(pos):
        return gui.GetAncestor(gui.WindowFromPoint(pos), win32con.GA_ROOT)
    center = point(30, 62)
    if root_at(center) != hwnd:
        raise ValueError("微信头像入口被遮挡，请显示微信主窗口后重试。")
    sidebar = ImageGrab.grab(bbox=(*point(11, 43), *point(51, 83)), all_screens=True)
    before = {h for h in windows() if gui.IsWindowVisible(h)}
    mouse.click(coords=center)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        time.sleep(.12)
        for card in windows():
            if card in before or not gui.IsWindowVisible(card) or owner(card) != pid:
                continue
            x, y, right, bottom = gui.GetWindowRect(card)
            if not (230 * scale <= right-x <= 540 * scale and bottom-y >= 160 * scale):
                continue
            if abs(x-center[0]) > 130*scale or abs(y-center[1]) > 110*scale:
                continue
            box = (x, y, right, min(bottom, y + round(150 * scale)))
            if root_at((x + round(65*scale), y + round(65*scale))) != card:
                continue
            header = ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
            avatar, name = profile_regions(header, sidebar, scale)
            return avatar, name, recognize_name(name.resize((name.width*2, name.height*2)))
    raise ValueError("未识别到微信本人资料卡。请收起已打开的名片，从微信主窗口重试。")
