"""Read authenticated venue inventory for this monitor's bound user."""
from decimal import Decimal, InvalidOperation
from pathlib import Path
import json
import re
from dataclasses import dataclass
from urllib.parse import urlencode

from xmu_sports import binding_log
from xmu_sports.session import bootstrap, load_session, save_session
from xmu_sports.service import (
    AuthenticationRequired, DETAIL_ROUTE, ORIGIN, ProbeError, ReadOnlyClient,
    nonnegative_integer, normalize_date, time_range,
)


class LoginRequired(RuntimeError):
    pass


MONITOR_SESSION = Path(__file__).resolve().parent / ".runtime" / "sports-session.dpapi"


@dataclass(frozen=True)
class Venue:
    label: str
    name: str
    stadium_id: int
    venue_id: int
    category_id: int
    hours: frozenset[str]
    areas: frozenset[str]
    state_file: str


def hourly(start, end):
    return frozenset(f"{h:02}:00-{h+1:02}:00" for h in range(start, end))


VENUES = {
    "翔安": {
        "badminton": Venue("羽毛球", "翔安校区羽毛球场", 13, 11, 3, hourly(10, 21),
                           frozenset(f"{n:02}" for n in range(1, 11)), "state.sqlite3"),
        "gym": Venue("健身房", "翔安校区健身房", 16, 14, 8,
                     frozenset(("10:30-12:00", "12:00-13:30", "13:30-15:00", "15:00-16:30",
                                "16:30-18:00", "18:00-19:30", "19:30-21:00")),
                     frozenset(("爱秋体育馆健身房",)), "gym-state.sqlite3"),
    },
    "思明": {
        "badminton": Venue("羽毛球", "思明校区风雨球馆", 9, 8, 3, hourly(15, 21),
                           frozenset(("01", "02", "03", "04")), "siming-badminton-state.sqlite3"),
        "gym": Venue("健身房", "思明校区健身房", 6, 6, 8,
                     frozenset(("14:30-16:10", "16:40-18:20", "18:30-19:20", "19:30-21:00")),
                     frozenset(("A",)), "siming-gym-state.sqlite3"),
    },
}


def load_monitor_session():
    return load_session(MONITOR_SESSION)


def interactive_session(sport="badminton", campus="翔安", *, window=None):
    from xmu_sports.binding import BindingWindow
    venue = VENUES[campus][sport]
    if window is None:
        window = BindingWindow()
    with binding_log.step("小程序导航"):
        entry = window.prepare(venue.label, venue.name, venue.stadium_id)
    with binding_log.step("建立并验证登录会话"):
        return bootstrap(ORIGIN + "/bdlp_h5_fitness_test/view/stadium/home.html?" + urlencode(entry))


def bind_monitor(sports=("badminton",), campus="翔安"):
    with binding_log.attempt(campus, [VENUES[campus][s].label for s in sports]):
        try:
            from xmu_sports.binding import BindingWindow
            with binding_log.step("初始化窗口控制"):
                window = BindingWindow()
            session = interactive_session(sports[0], campus, window=window)
            for sport in sports:
                with binding_log.step("验证场次查询：" + VENUES[campus][sport].name):
                    query_inventory(session, sport, campus)
            session["query_verified"] = True
            with binding_log.step("加密保存会话"):
                save_session(session, MONITOR_SESSION)
        except ModuleNotFoundError as exc:
            raise RuntimeError("绑定需要额外依赖，请使用 README 中的 uv 绑定命令") from exc
        except ProbeError as exc:
            raise RuntimeError(str(exc)) from None
        try:
            with binding_log.step("请求关闭厦大体育窗口"):
                closed = window.close_after_binding()
        except OSError:
            closed = False
        if not closed:
            binding_log.LOG.warning("会话已保存，厦大体育窗口关闭未确认")
        return closed


def query_inventory(session, sport="badminton", campus="翔安"):
    venue = VENUES[campus][sport]
    client = ReadOnlyClient(session["cookie"])
    detail = client.query(DETAIL_ROUTE, {"id": venue.stadium_id})
    if detail["name"] != venue.name or not any(
        str(v["category_id"]) == str(venue.category_id) and any(str(d["venue_id"]) == str(venue.venue_id) for d in v["list"])
        for v in detail["venue"]
    ):
        raise ValueError(f"无法确认{venue.name}")
    area_ids = detail["user_range"]
    if isinstance(area_ids, str):
        area_ids = json.loads(area_ids)
    if not isinstance(area_ids, list) or not area_ids or any(nonnegative_integer(v) < 1 for v in area_ids):
        raise ValueError("无法确认账号的场地范围")
    data, config = client.inspect({"stadium_id": venue.stadium_id, "venue_id": venue.venue_id,
                                   "category_id": venue.category_id, "user_range": area_ids})
    return data, config, area_ids


def fetch_inventory(sport="badminton", campus="翔安"):
    try:
        return query_inventory(load_monitor_session(), sport, campus)
    except AuthenticationRequired:
        raise LoginRequired("本机缺少可用会话或服务未接受登录，请绑定或刷新本人会话") from None
    except ProbeError as exc:
        raise RuntimeError(str(exc)) from None
    except (TypeError, KeyError, AttributeError):
        raise ValueError("场馆详情响应格式已变化") from None


def flag(value):
    if type(value) in (str, bool, int) and value in (0, 1, "0", "1"):
        return value in (1, "1")
    raise ValueError("场馆预约规则未知")


def court_number(value):
    match = re.fullmatch(r"0?([1-9]|10)(?:\s*号场地?)?", str(value).strip())
    if not match:
        raise ValueError("场号无法确认")
    return f"{int(match[1]):02}"


def slots_for_day(data, config, day, area_ids, sport="badminton", campus="翔安"):
    """Map stable slot identities to displayed prices; reject a partial or ambiguous day."""
    try:
        return _parse_day(data, config, day, area_ids, sport, campus)
    except (KeyError, TypeError, AttributeError, InvalidOperation, OverflowError, OSError):
        raise ValueError("场次响应字段缺失或格式已变化") from None


def _parse_day(data, config, day, area_ids, sport, campus):
    venue = VENUES[campus][sport]
    if str(data["venue_id"]) != str(venue.venue_id):
        raise ValueError("返回的场馆不匹配")
    if sum(normalize_date(d["date_int"]) == day for d in data["date_list"]) != 1:
        raise ValueError("服务端尚未提供该日期的唯一场次表")
    can_choose = flag(data["is_can_choose"])
    can_book = flag(config["info"]["isCanAppoint"])
    capacity = nonnegative_integer(data["personal_num"])
    gym = sport == "gym"
    hours = venue.hours
    areas = venue.areas
    area_name = str if gym else court_number
    columns = {str(c["column_id"]): area_name(c["name"]) for c in data["column_list"]}
    if (len(data["column_list"]) != len(areas) or set(columns.values()) != areas
            or not set(columns).issubset(map(str, area_ids)) or capacity < 1):
        raise ValueError("场号、可查询范围或个人容量与预期不符")
    seen = set()
    openings = {}
    for row in data["time_slot_list"]:
        if normalize_date(row["date"]) != day:
            continue
        period = time_range(row["time_range"])
        if period not in hours:
            if gym or campus == "思明":
                raise ValueError(f"{venue.name}开放时段与已核实布局不符")
            continue
        start, end = period.split("-")
        for cell in row["slots"]:
            court = columns[str(cell["column_id"])]
            if normalize_date(cell["date"]) != day or area_name(cell["area_name"]) != court:
                raise ValueError("格子的日期或场号与表头不符")
            key = (day.isoformat(), start, end, court)
            if key in seen:
                raise ValueError("场次重复")
            seen.add(key)
            status = cell["status"]
            if status not in ("available", "locked", "full", "booked", "unavailable"):
                raise ValueError("场次状态未知")
            used = nonnegative_integer(cell["selected"])
            maximum = cell["max_count"] if gym else cell.get("max_count", capacity)
            limit = min(capacity, nonnegative_integer(maximum))
            if can_choose and can_book and status == "available" and used < limit:
                price = Decimal(str(cell["price"]))
                if not price.is_finite() or price < 0:
                    raise ValueError("场次价格异常")
                openings[key] = str(price)
    if len(seen) != len(hours) * len(areas):
        raise ValueError(f"该日期场次表不完整，只确认了 {len(seen)} 个目标格")
    return openings
