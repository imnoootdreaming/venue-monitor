"""Read authenticated venue inventory for this monitor's bound user."""
from decimal import Decimal, InvalidOperation
from pathlib import Path
import json
import re
from urllib.parse import urlencode

from xmu_sports.session import bootstrap, load_session, save_session
from xmu_sports.service import (
    AuthenticationRequired, DETAIL_ROUTE, ORIGIN, ProbeError, ReadOnlyClient,
    nonnegative_integer, normalize_date, time_range,
)


class LoginRequired(RuntimeError):
    pass


MONITOR_SESSION = Path(__file__).resolve().parent / ".runtime" / "sports-session.dpapi"


def load_monitor_session():
    return load_session(MONITOR_SESSION)


def interactive_session():
    from xmu_sports.binding import BindingWindow
    entry = BindingWindow().prepare()
    return bootstrap(ORIGIN + "/bdlp_h5_fitness_test/view/stadium/home.html?" + urlencode(entry))


def bind_monitor():
    try:
        session = interactive_session()
        query_inventory(session)
        session["query_verified"] = True
        save_session(session, MONITOR_SESSION)
    except ModuleNotFoundError as exc:
        raise RuntimeError("绑定需要额外依赖，请使用 README 中的 uv 绑定命令") from exc
    except ProbeError as exc:
        raise RuntimeError(str(exc)) from None


def query_inventory(session):
    client = ReadOnlyClient(session["cookie"])
    detail = client.query(DETAIL_ROUTE, {"id": 13})
    if detail["name"] != "翔安校区羽毛球场" or not any(
        str(v["category_id"]) == "3" and any(str(d["venue_id"]) == "11" for d in v["list"])
        for v in detail["venue"]
    ):
        raise ValueError("无法确认翔安羽毛球场馆")
    area_ids = detail["user_range"]
    if isinstance(area_ids, str):
        area_ids = json.loads(area_ids)
    if not isinstance(area_ids, list) or not area_ids or any(nonnegative_integer(v) < 1 for v in area_ids):
        raise ValueError("无法确认账号的场地范围")
    data, config = client.inspect({"stadium_id": 13, "venue_id": 11, "category_id": 3, "user_range": area_ids})
    return data, config, area_ids


def fetch_inventory():
    try:
        return query_inventory(load_monitor_session())
    except AuthenticationRequired:
        raise LoginRequired("本机缺少可用会话或服务未接受登录，请绑定或刷新本人会话") from None
    except ProbeError as exc:
        raise RuntimeError(str(exc)) from None
    except (TypeError, KeyError, AttributeError):
        raise ValueError("场馆详情响应格式已变化") from None


HOURS = {f"{h:02}:00-{h+1:02}:00" for h in range(10, 21)}
COURTS = {f"{n:02}" for n in range(1, 11)}


def flag(value):
    if type(value) in (str, bool, int) and value in (0, 1, "0", "1"):
        return value in (1, "1")
    raise ValueError("场馆预约规则未知")


def court_number(value):
    match = re.fullmatch(r"0?([1-9]|10)(?:\s*号场)?", str(value).strip())
    if not match:
        raise ValueError("场号无法确认")
    return f"{int(match[1]):02}"


def slots_for_day(data, config, day, area_ids):
    """Map stable slot identities to displayed prices; reject a partial or ambiguous day."""
    try:
        return _parse_day(data, config, day, area_ids)
    except (KeyError, TypeError, AttributeError, InvalidOperation, OverflowError, OSError):
        raise ValueError("场次响应字段缺失或格式已变化") from None


def _parse_day(data, config, day, area_ids):
    if str(data["venue_id"]) != "11":
        raise ValueError("返回的场馆不匹配")
    if sum(normalize_date(d["date_int"]) == day for d in data["date_list"]) != 1:
        raise ValueError("服务端尚未提供该日期的唯一场次表")
    can_choose = flag(data["is_can_choose"])
    can_book = flag(config["info"]["isCanAppoint"])
    capacity = nonnegative_integer(data["personal_num"])
    columns = {str(c["column_id"]): court_number(c["name"]) for c in data["column_list"]}
    if (len(data["column_list"]) != len(COURTS) or set(columns.values()) != COURTS
            or not set(columns).issubset(map(str, area_ids)) or capacity < 1):
        raise ValueError("场号、可查询范围或个人容量与预期不符")
    seen = set()
    openings = {}
    for row in data["time_slot_list"]:
        if normalize_date(row["date"]) != day:
            continue
        period = time_range(row["time_range"])
        if period not in HOURS:
            continue
        start, end = period.split("-")
        for cell in row["slots"]:
            court = columns[str(cell["column_id"])]
            if normalize_date(cell["date"]) != day or court_number(cell["area_name"]) != court:
                raise ValueError("格子的日期或场号与表头不符")
            key = (day.isoformat(), start, end, court)
            if key in seen:
                raise ValueError("场次重复")
            seen.add(key)
            status = cell["status"]
            if status not in ("available", "locked", "full", "booked", "unavailable"):
                raise ValueError("场次状态未知")
            used = nonnegative_integer(cell["selected"])
            limit = min(capacity, nonnegative_integer(cell.get("max_count", capacity)))
            if can_choose and can_book and status == "available" and used < limit:
                price = Decimal(str(cell["price"]))
                if not price.is_finite() or price < 0:
                    raise ValueError("场次价格异常")
                openings[key] = str(price)
    if len(seen) != len(HOURS) * len(COURTS):
        raise ValueError(f"该日期场次表不完整，只确认了 {len(seen)} 个目标格")
    return openings
