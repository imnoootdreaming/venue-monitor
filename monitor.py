"""厦大体育羽毛球与健身房预约余量提醒。"""
import sys

# An existing Conda shell may have an older Python than the project runtime.
if __name__ == "__main__" and sys.version_info[:2] != (3, 12):
    from bootstrap import launch
    sys.exit(launch(sys.argv[1:]))

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing, contextmanager, ExitStack
from functools import partial
from datetime import date, datetime, time, timedelta, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time as clock
import tomllib
import tempfile
import urllib.parse
import urllib.request
import urllib.error
import http_inventory
from http_inventory import LoginRequired
from xmu_sports.session import protect_local_data
from xmu_sports.service import ProbeError

try:
    from dotenv import dotenv_values
except ModuleNotFoundError as exc:
    if __name__ != "__main__" or exc.name != "dotenv" or sys.prefix != sys.base_prefix:
        raise
    from bootstrap import launch
    sys.exit(launch(sys.argv[1:]))

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".runtime"
CST = timezone(timedelta(hours=8))
VENUE = "翔安校区羽毛球场"
LOG = logging.getLogger("monitor")

CREDENTIAL_FIELDS = {"desktop": (), "bark": ("BARK_DEVICE_KEY",), "ntfy": ("NTFY_TOPIC", "NTFY_TOKEN"),
                     "serverchan": ("SERVERCHAN_SENDKEY",), "wecom": ("WECOM_WEBHOOK",)}


def profile_channels(profile):
    channels = profile.get("channels")
    if channels is None:
        channels = notification_channels(profile["channel"], profile["desktop"])
    if not channels or any(name not in CREDENTIAL_FIELDS for name in channels):
        raise ValueError("请至少选择一种有效的通知方式。")
    return tuple(name for name in CREDENTIAL_FIELDS if name in channels)


def desktop_notice_profile(preferences):
    path = Path(preferences).with_name("desktop-notifications.dpapi")
    if path.exists():
        return json.loads(protect_local_data(path.read_bytes(), decrypt=True))


def save_notice_profile(preferences, profile):
    path = Path(preferences).with_name("desktop-notifications.dpapi")
    try:
        encrypted = protect_local_data(json.dumps(profile).encode(), decrypt=False)
    except ProbeError as exc:
        raise OSError("Windows 未能加密通知配置，请重试。") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
    try:
        temp.write_bytes(encrypted)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def now():
    return datetime.now(CST)


def settings(preferences=None):
    local = dotenv_values(ROOT / ".env", encoding="utf-8-sig", interpolate=False)
    for key in ("NOTIFY_CHANNEL", "BARK_DEVICE_KEY", "NTFY_TOPIC", "NTFY_TOKEN",
                "SERVERCHAN_SENDKEY", "WECOM_WEBHOOK"):
        if local.get(key) is not None:
            os.environ[key] = local[key]
    with (ROOT / "config.toml").open("rb") as f:
        cfg = tomllib.load(f)
    desktop_only = False
    if preferences is not None:
        overrides = json.loads(Path(preferences).read_text(encoding="utf-8"))
        for key in ("campus", "sports", "interval_minutes", "monitor_start", "monitor_end", "slot_windows"):
            if key in overrides:
                cfg[key] = overrides[key]
        desktop_only = overrides.get("desktop_only") is True
    n = cfg["interval_minutes"]
    if type(n) is not int or not 1 <= n <= 600:
        raise ValueError("interval_minutes 应为 1–600 的整数")
    channel = "desktop" if desktop_only else os.getenv("NOTIFY_CHANNEL") or cfg["channel"]
    if preferences is not None and (profile := desktop_notice_profile(preferences)):
        channels = profile_channels(profile)
        for name in channels:
            for key in CREDENTIAL_FIELDS[name]:
                os.environ[key] = profile["credentials"].get(key, "")
    else:
        if channel not in CREDENTIAL_FIELDS:
            raise ValueError("未知通知渠道")
        channels = notification_channels(channel, cfg.get("desktop_notifications", True))
    campus = cfg.get("campus", "翔安")
    if not isinstance(campus, str) or campus not in http_inventory.VENUES:
        raise ValueError('campus 应为 "翔安" 或 "思明"')
    sports = cfg.get("sports", ["badminton"])
    if (not isinstance(sports, list) or not sports
            or any(not isinstance(s, str) or s not in http_inventory.VENUES[campus] for s in sports)
            or len(set(sports)) != len(sports)):
        raise ValueError('sports 应为非空列表，可选 "badminton" 和 "gym"，每项只能出现一次')
    hours, windows = time_settings(cfg, campus)
    return n, channels, tuple(sports), campus, hours, windows


def clock_value(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError(f"{field} 应使用 24 小时制 HH:MM")
    return value


def time_settings(cfg, campus):
    hours = []
    for key, default in (("monitor_start", "09:00"), ("monitor_end", "19:00")):
        value = cfg.get(key, "")
        hours.append(time.fromisoformat(clock_value(default if value == "" else value, key)))
    if hours[0] >= hours[1]:
        raise ValueError("monitor_start 应早于同一天的 monitor_end")
    raw = cfg.get("slot_windows", {})
    if not isinstance(raw, dict) or raw.keys() - http_inventory.VENUES[campus].keys():
        raise ValueError("slot_windows 应为配置表，支持 badminton 和 gym")
    windows = {}
    for sport, periods in raw.items():
        field = f"slot_windows.{sport}"
        if not isinstance(periods, list):
            raise ValueError(f'{field} 应为列表，例如 ["18:00-21:00"]')
        windows[sport] = []
        for period in periods:
            if not isinstance(period, str) or period.count("-") != 1:
                raise ValueError(f"{field} 应使用 HH:MM-HH:MM")
            start, end = (clock_value(part, field) for part in period.split("-"))
            if start >= end:
                raise ValueError(f"{field} 的开始时间应早于同一天的结束时间")
            windows[sport].append((start, end))
    return tuple(hours), windows


def matching_slots(slots, periods):
    if not periods:
        return slots
    return [slot for slot in slots if any(start <= slot[1] and slot[2] <= end for start, end in periods)]


def notification_channels(primary, desktop_enabled):
    if type(desktop_enabled) is not bool:
        raise ValueError("desktop_notifications 应为 true 或 false")
    if desktop_enabled and primary != "desktop":
        return (primary, "desktop")
    return (primary,)


def build_reader():
    fw = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    source = ROOT / "windows/VenueReader.cs"
    binary = DATA / "VenueReader.exe"
    if binary.exists() and binary.stat().st_mtime_ns >= source.stat().st_mtime_ns:
        return binary
    temp = DATA / f"VenueReader-{os.getpid()}.exe"
    refs = [fw / "WPF" / name for name in ("WindowsBase.dll", "UIAutomationTypes.dll", "UIAutomationClient.dll")]
    subprocess.run([str(fw / "csc.exe"), "/nologo", "/codepage:65001", f"/out:{temp}",
                    *(f"/r:{p}" for p in refs), "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll",
                    str(source)], check=True, timeout=45)
    temp.replace(binary)
    return binary


def read_day(reader, day):
    result = subprocess.run([str(reader), day.isoformat()], capture_output=True,
                            encoding="utf-8", errors="replace", timeout=35)
    if result.returncode == 2:
        raise LoginRequired("厦大体育需要重新登录")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "读取器退出")
    data = json.loads(result.stdout)
    if data["date"] != day.isoformat() or not isinstance(data["slots"], list):
        raise ValueError("读取器返回日期或格式不符")
    slots = set()
    for item in data["slots"]:
        court, start, end = (item[k] for k in ("court", "start", "end"))
        if (not re.fullmatch(r"0[1-9]|10", court) or not re.fullmatch(r"1\d:00|20:00", start)
                or end != f"{int(start[:2])+1:02}:00"):
            raise ValueError("场次表的场号或时段不符合已核实布局")
        slots.add((day.isoformat(), start, end, court))
    return slots


def database(location):
    db = sqlite3.connect(location)
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("""CREATE TABLE IF NOT EXISTS openings(
        day TEXT, start TEXT, end TEXT, court TEXT, pending INTEGER NOT NULL,
        PRIMARY KEY(day,start,end,court))""")
    db.execute("CREATE TABLE IF NOT EXISTS login_alert(channel TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS opening_receipts(
        day TEXT, start TEXT, end TEXT, court TEXT, channel TEXT NOT NULL,
        PRIMARY KEY(day,start,end,court,channel),
        FOREIGN KEY(day,start,end,court) REFERENCES openings(day,start,end,court) ON DELETE CASCADE)""")
    return db


def record(db, day, slots, at):
    """Replace only a successfully observed day. Pending alerts survive a restart."""
    active = {s for s in slots if s[0] == day.isoformat() and
              datetime.combine(day, time.fromisoformat(s[2]), CST) > at}
    with db:
        previous = set(db.execute("SELECT day,start,end,court FROM openings WHERE day=?", (day.isoformat(),)))
        db.executemany("DELETE FROM openings WHERE day=? AND start=? AND end=? AND court=?", previous-active)
        db.executemany("INSERT INTO openings VALUES (?,?,?,?,1)", active-previous)
    return sorted(s for s in db.execute(
        "SELECT day,start,end,court FROM openings WHERE day=? AND pending=1", (day.isoformat(),)))


def message(slots, prices=None, sport="badminton", campus="翔安"):
    grouped = defaultdict(list)
    for day, start, end, court in sorted(slots):
        price = prices.get((day, start, end, court)) if isinstance(prices, dict) else None
        grouped[(day, start, end, price)].append(court)
    lines = []
    for (day, start, end, price), courts in grouped.items():
        weekday = "一二三四五六日"[date.fromisoformat(day).weekday()]
        fee = f"　¥{price}" if price is not None else ""
        location = "" if sport == "gym" else f"　{'、'.join(courts)} 号场"
        lines.append(f"{day} 周{weekday} {start}–{end}{location}{fee}")
    venue = http_inventory.VENUES[campus][sport]
    title = venue.name if campus == "思明" else campus + venue.label
    if sport == "gym":
        return f"{title} · 新增 {len(slots)} 个可预约时段", "\n".join(lines)
    return f"{title} · 新发现 {len(slots)} 个空场时段", "\n".join(lines)


def validate_credentials(channel, credentials):
    rules = {
        "bark": ("BARK_DEVICE_KEY", r"[A-Za-z0-9_-]+", "请填写 Bark 设备密钥，只填密钥部分。"),
        "ntfy": ("NTFY_TOPIC", r"[A-Za-z0-9_-]{1,64}", "主题名须为 1–64 位字母、数字、下划线或短横线。"),
        "serverchan": ("SERVERCHAN_SENDKEY", r"SCT[A-Za-z0-9]+", "请填写以 SCT 开头的 Server 酱 SendKey。"),
        "wecom": ("WECOM_WEBHOOK", r"https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=[A-Za-z0-9-]+",
                  "请填写企业微信群机器人的完整 Webhook URL。")}
    if channel in rules:
        key, pattern, message = rules[channel]
        if not re.fullmatch(pattern, credentials.get(key, "").strip()):
            raise ValueError(message)
    if channel == "ntfy" and re.search(r"[^!-~]", credentials.get("NTFY_TOKEN", "")):
        raise ValueError("令牌包含空格或无效字符，请重新复制。")


def notify(channel, title, body, *, group=VENUE, credentials=None):
    credentials = os.environ if credentials is None else credentials
    validate_credentials(channel, credentials)
    if channel == "desktop":
        env = {**os.environ, "BADMINTON_NOTICE_TITLE": title, "BADMINTON_NOTICE_BODY": body}
        powershell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-File",
                                 str(ROOT / "windows/notify.ps1")], env=env, capture_output=True, timeout=20)
        if result.returncode:
            try:
                detail = result.stderr.decode("utf-8")
            except UnicodeDecodeError:
                detail = result.stderr.decode("oem", errors="replace")
            raise RuntimeError(f"Windows 通知调用失败（退出码 {result.returncode}）：{detail.strip()[:800]}")
        return
    expected_code = 0
    if channel == "ntfy":
        url = "https://ntfy.sh/"
        topic = credentials["NTFY_TOPIC"].strip()
        payload = json.dumps({"topic": topic, "title": title, "message": body},
                             ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
    elif channel == "bark":
        url = "https://api.day.app/push"
        payload = json.dumps({"device_key": credentials["BARK_DEVICE_KEY"].strip(), "title": title, "body": body,
                              "group": group}, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        result_key = "code"
        expected_code = 200
    elif channel == "serverchan":
        key = credentials["SERVERCHAN_SENDKEY"].strip()
        url = f"https://sctapi.ftqq.com/{key}.send"
        payload = urllib.parse.urlencode({"title": title, "desp": body.replace("\n","\n\n")}).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        result_key = "code"
    else:
        url = credentials["WECOM_WEBHOOK"].strip()
        payload = json.dumps({"msgtype":"text", "text":{"content":title+"\n"+body}}, ensure_ascii=False).encode()
        headers = {"Content-Type": "application/json"}
        result_key = "errcode"
    try:
        request = urllib.request.Request(url, payload, headers)
        if channel == "ntfy" and credentials.get("NTFY_TOKEN"):
            request.add_unredirected_header("Authorization", "Bearer " + credentials["NTFY_TOKEN"])
        with urllib.request.urlopen(request, timeout=12) as response:
            reply = json.load(response)
        if channel == "ntfy":
            if not (isinstance(reply, dict) and reply.get("event") == "message"
                    and reply.get("topic") == topic and reply.get("id")):
                raise RuntimeError("ntfy 未返回该主题的消息确认")
            return
        code = reply[result_key]
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"推送服务返回 HTTP {exc.code}") from None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # URLs contain secrets. Only log the exception class.
        raise RuntimeError(f"推送请求失败 ({type(exc).__name__})") from None
    if type(code) is not int or code != expected_code:
        raise RuntimeError("推送服务未受理：" + (str(code) if type(code) is int else "响应码格式异常"))


READ_ERRORS = (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError)


def deliver(notices, send):
    if not notices:
        return
    with ThreadPoolExecutor(max_workers=len(notices)) as pool:
        futures = {pool.submit(send, channel, *notice): channel for channel, notice in notices.items()}
        for future in as_completed(futures):
            channel = futures[future]
            try:
                future.result()
            except READ_ERRORS as exc:
                LOG.error("%s 通知失败：%s", channel, exc)
                yield channel, False
            else:
                LOG.info("%s 已受理通知", channel)
                yield channel, True


def observations(reader, today, read=None, sport="badminton", campus="翔安"):
    days = (today, today + timedelta(days=1))
    if reader == "http":
        try:
            data, config, areas = http_inventory.fetch_inventory(sport, campus)
        except READ_ERRORS as error:
            for day in days:
                yield day, None, error
            return
    for day in days:
        try:
            if reader == "http":
                slots = http_inventory.slots_for_day(data, config, day, areas, sport, campus)
            else:
                slots = (read or read_day)(reader, day)
        except READ_ERRORS as error:
            yield day, None, error
        else:
            yield day, slots, None


def selected_observations(sports, reader, today, read=None, campus="翔安"):
    for sport in sports:
        for day, slots, error in observations(reader, today, read, sport, campus):
            yield sport, day, slots, error


def send_test_notification(names, channels, credentials=None):
    notice = (f"{names} · 通知测试", "正式提醒会列出可预约的日期和时段。")
    return dict(deliver(dict.fromkeys(channels, notice), partial(notify, group=names, credentials=credentials)))


def poll(db, reader, channels, at=None, read=None, send=None, *, databases=None, campus="翔安", slot_windows=None,
         summary=None):
    if isinstance(channels, str):
        channels = (channels,)
    at = at or now()
    login_db = db
    if databases is None:
        databases = {"badminton": db}
    for state in databases.values():
        with state:
            state.execute("DELETE FROM openings WHERE day < ?", (at.date().isoformat(),))
    ok = True
    valid_days = 0
    expired = False
    if summary is not None:
        summary.update(campus=campus, days=[(at.date()+timedelta(days=i)).isoformat() for i in range(2)],
                       sports={sport: {} for sport in databases}, deliveries={})

    def track_delivery(channel, success):
        if summary is not None:
            counts = summary["deliveries"].setdefault(channel, [0, 0])
            counts[0 if success else 1] += 1

    for sport, day, slots, exc in selected_observations(databases, reader, at.date(), read, campus):
        db = databases[sport]
        venue = http_inventory.VENUES[campus][sport].name
        if summary is not None and exc is not None:
            summary["sports"][sport][day.isoformat()] = {
                "error": "需重新登录" if isinstance(exc, LoginRequired) else "查询失败"}
        if isinstance(exc, LoginRequired):
            if expired:
                continue
            expired = True
            ok = False
            LOG.warning("%s，余量未知", exc)
            notice = ("厦大体育 · 需要重新登录",
                      "请在电脑上登录厦大体育，在项目目录运行 uv run --locked --group binding python monitor.py bind。程序将在下一轮继续检查。"
                      if reader == "http" else "请在电脑上登录厦大体育，回到翔安校区羽毛球场详情页。")
            received = {ch for ch, in login_db.execute("SELECT channel FROM login_alert")}
            for channel, success in deliver({ch: notice for ch in channels if ch not in received}, send or partial(notify, group="厦大体育")):
                track_delivery(channel, success)
                if success:
                    with login_db:
                        login_db.execute("INSERT INTO login_alert VALUES (?)", (channel,))
            continue
        if exc is not None:
            LOG.warning("%s %s 余量未知：%s", venue, day, exc)
            ok = False
            continue
        # Reconcile actual availability before applying notification preferences.
        periods = (slot_windows or {}).get(sport)
        fresh = matching_slots(record(db, day, slots, at), periods)
        valid_days += 1
        available = matching_slots(slots, periods)
        LOG.info("%s %s 筛选后可预约 %d，待提醒 %d", venue, day, len(available), len(fresh))
        if summary is not None:
            groups = defaultdict(list)
            for slot_day, start, end, court in sorted(available):
                if slot_day == day.isoformat() and datetime.combine(day, time.fromisoformat(end), CST) > at:
                    groups[f"{start}–{end}"].append(court)
            summary["sports"][sport][day.isoformat()] = {"slots": [
                f"{period} · {'、'.join(courts)} 号场" if sport == "badminton" else f"{period} 可预约"
                for period, courts in groups.items()]}
        if not fresh:
            continue
        LOG.info("%s\n%s", *message(fresh, slots, sport, campus))
        received = defaultdict(set)
        for day_key, start, end, court, channel in db.execute(
                "SELECT day,start,end,court,channel FROM opening_receipts WHERE day=?", (day.isoformat(),)):
            received[channel].add((day_key, start, end, court))
        fresh = set(fresh)
        pending = {ch: fresh - received[ch] for ch in channels}
        notices = {ch: message(batch, slots, sport, campus) for ch, batch in pending.items() if batch}
        retry = set()
        for channel, success in deliver(notices, send or partial(notify, group=venue)):
            track_delivery(channel, success)
            if success:
                with db:
                    db.executemany("INSERT INTO opening_receipts VALUES (?,?,?,?,?)",
                                   [(*s, channel) for s in pending[channel]])
            else:
                retry.update(pending[channel])
                ok = False
        with db:
            db.executemany("UPDATE openings SET pending=0 WHERE day=? AND start=? AND end=? AND court=?", fresh - retry)
    if valid_days == 2 * len(databases):
        with login_db:
            login_db.execute("DELETE FROM login_alert")
    return ok


def window(day, hours):
    return tuple(datetime.combine(day, value, CST) for value in hours)


def next_tick(started, finished, minutes, hours):
    opening, closing = window(finished.date(), hours)
    if finished < opening:
        return opening
    if finished >= closing:
        return opening + timedelta(days=1)
    candidate = started + timedelta(minutes=minutes)
    if candidate <= finished:
        candidate = finished + timedelta(minutes=minutes)
    return min(candidate, closing)


@contextmanager
def single_monitor():
    import msvcrt
    with (DATA / "monitor.lock").open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("已有一个监控进程在运行") from None
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run","once","inspect","test-notify","build","bind"])
    parser.add_argument("--preferences", type=Path, help="使用桌面窗口保存的个人偏好")
    parser.add_argument("--backend", choices=["http", "desktop"], default="http",
                        help="http 后台查询（默认），desktop 前台读取")
    args = parser.parse_args()
    action = args.action
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), RotatingFileHandler(
                            DATA/"monitor.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")])
    minutes, channels, sports, campus, hours, slot_windows = settings(args.preferences)
    names = "、".join(http_inventory.VENUES[campus][s].name for s in sports)
    if action == "bind":
        closed = http_inventory.bind_monitor(sports, campus)
        if not closed:
            LOG.warning("厦大体育窗口仍打开，请手动关闭。")
        LOG.info("已验证场次查询，本人会话已加密保存。")
        return 0
    if action == "test-notify":
        results = send_test_notification(names, channels)
        return 0 if all(results.values()) else 1
    with single_monitor():
        if action == "build":
            LOG.info("Windows 读取器已编译：%s", build_reader())
            return 0
        reader = args.backend
        if reader == "desktop":
            if campus != "翔安" or "gym" in sports:
                raise ValueError("桌面读取器仅支持翔安羽毛球，当前订阅请使用默认 HTTP 后端。")
            reader = build_reader()
            LOG.info("请在 5 秒内切换到厦大体育。其他应用在前台时，监控会跳过该次读取。")
            clock.sleep(5)
        else:
            LOG.info("使用 HTTP 后台查询")
        if action == "inspect":
            today = now().date()
            good = True
            for sport, day, slots, exc in selected_observations(sports, reader, today, campus=campus):
                name = http_inventory.VENUES[campus][sport].name
                if exc is None:
                    selected = matching_slots(slots, slot_windows.get(sport))
                    LOG.info("%s %s 可预约 %d\n%s", name, day, len(selected), message(selected, slots, sport, campus)[1])
                else:
                    good = False
                    LOG.warning("%s %s 读取失败：%s", name, day, exc)
            return 0 if good else 1
        with ExitStack() as stack:
            db = stack.enter_context(closing(database(DATA/"state.sqlite3")))
            databases = {}
            for sport in sports:
                filename = http_inventory.VENUES[campus][sport].state_file
                databases[sport] = db if filename == "state.sqlite3" else stack.enter_context(closing(database(DATA / filename)))
            if action == "once":
                return 0 if poll(db, reader, channels, databases=databases, campus=campus, slot_windows=slot_windows) else 1
            LOG.info("监控已启动，每 %d 分钟检查两天余量，场馆 %s，渠道 %s，Ctrl+C 停止", minutes, names, " + ".join(channels))
            LOG.info("每日检查时间（北京）%s–%s", *(t.strftime("%H:%M") for t in hours))
            for sport in sports:
                periods = slot_windows.get(sport, [])
                LOG.info("%s 提醒时段：%s", http_inventory.VENUES[campus][sport].name,
                         "、".join(f"{start}-{end}" for start, end in periods) or "全部")
            due = now()
            while True:
                current = now()
                opening, closing_time = window(current.date(), hours)
                if current >= due and opening <= current < closing_time + timedelta(minutes=1):
                    summary = {} if args.preferences else None
                    poll(db, reader, channels, current, databases=databases, campus=campus, slot_windows=slot_windows,
                         summary=summary)
                    if summary is not None:
                        summary["updated"] = now().strftime("%H:%M:%S")
                        print("GUI_CHECK " + json.dumps(summary), flush=True)
                    due = next_tick(current, now(), minutes, hours)
                elif current >= due:
                    due = opening if current < opening else opening+timedelta(days=1)
                clock.sleep(max(0.1,min(30,(due-now()).total_seconds())))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        LOG.error("%s", error)
        sys.exit(1)
