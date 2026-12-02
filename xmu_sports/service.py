"""Allowlisted venue queries for the current user's session."""
from datetime import date, datetime, timedelta, timezone
import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request

ORIGIN = "https://xdty.xmu.edu.cn"
API_BASE = ORIGIN + "/bdlp_h5_fitness_test/public/index.php"
INTERVAL_ROUTE = "/stadium/interval/getInterval"
CONFIG_ROUTE = "/index/Stadium/getVenueConfig"
DETAIL_ROUTE = "/index/Stadium/getStadiumDetails"
READ_ONLY_ROUTES = frozenset({INTERVAL_ROUTE, CONFIG_ROUTE, DETAIL_ROUTE})
CHINA_TIME = timezone(timedelta(hours=8), "Asia/Shanghai")


class ProbeError(Exception):
    """A safe-to-display diagnostic error with no credentials attached."""


class AuthenticationRequired(ProbeError):
    pass


class BlockRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not forward a manually supplied Cookie header to a redirect target.
        raise ProbeError("接口返回重定向；需要重新核实正常登录流程。")


def checked_payload(payload: object, *, list_data: bool = False) -> dict | list:
    if not isinstance(payload, dict):
        raise ProbeError("接口响应不是预期的 JSON 对象。")
    status = payload.get("status")
    info = str(payload.get("info", ""))
    if status == -1 or (status != 1 and ("登录" in info or "login" in info.lower())):
        raise AuthenticationRequired("当前会话未通过登录校验，需要有效的本人登录会话。")
    if type(status) is not int or status != 1:
        raise ProbeError("接口返回业务失败；没有继续查询或创建预约。")
    data = payload.get("data")
    if not isinstance(data, list if list_data else dict):
        raise ProbeError("接口 data 字段不是预期对象，需要核实真实响应结构。")
    return data


def safe_service_message(value: object) -> str:
    text = " ".join(str(value).split())[:250]
    if re.search(r"\b(token|password|student_num|card_id|uid|sign|nonce)\b", text, re.IGNORECASE):
        return "服务端提示包含身份字段，已隐藏"
    text = re.sub(r"[A-Za-z0-9_+/=-]{24,}", "[已隐藏]", text)
    return re.sub(r"\d{6,}", "[已隐藏]", text)


class ReadOnlyClient:
    def __init__(self, cookie: str, *, timeout: float = 15.0, opener=None):
        cookie = cookie.strip()
        if not cookie:
            raise AuthenticationRequired("尚未接入有效登录会话；本次未发送网络请求。")
        if "\r" in cookie or "\n" in cookie or len(cookie) > 16384:
            raise ProbeError("Cookie 输入格式不正确。")
        self._cookie = cookie
        self.timeout = timeout
        self._opener = opener or urllib.request.build_opener(
            BlockRedirects(),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )

    def query(self, route: str, parameters: dict) -> dict:
        if route not in READ_ONLY_ROUTES:
            raise ProbeError("只读工具不允许调用这个接口。")
        request = urllib.request.Request(
            API_BASE + route,
            data=urllib.parse.urlencode(parameters).encode("utf-8"),
            headers={
                "Cookie": self._cookie,
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": ORIGIN,
                "Referer": ORIGIN + "/bdlp_h5_fitness_test/view/stadium/choose.html",
            },
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise ProbeError("接口响应超过预期大小。")
            payload = json.loads(raw.decode("utf-8"))
            try:
                return checked_payload(payload)
            except AuthenticationRequired:
                raise
            except ProbeError:
                if isinstance(payload, dict) and payload.get("status") != 1:
                    status = payload.get("status")
                    status = status if type(status) is int else "非整数"
                    message = safe_service_message(payload.get("info", "未提供提示"))
                    raise ProbeError(f"只读接口 {route} 返回业务失败（status={status}）：{message}") from None
                raise
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthenticationRequired("接口拒绝了当前会话，需要重新核实登录状态。") from None
            raise ProbeError(f"接口返回 HTTP {exc.code}，查询已停止。") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise ProbeError("网络请求失败或超时，查询已停止。") from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProbeError("响应不是预期 JSON；不能据此判断库存。") from None

    def inspect(self, settings: dict) -> tuple[dict, dict]:
        parameters = {
            "stadium_id": settings["stadium_id"],
            "venue_id": settings["venue_id"],
            "category_id": settings["category_id"],
        }
        interval = self.query(INTERVAL_ROUTE, {
            **parameters,
            "user_range": json.dumps(settings["user_range"], separators=(",", ":")),
        })
        config = self.query(CONFIG_ROUTE, parameters)
        return interval, config


def nonnegative_integer(value: object) -> int:
    if isinstance(value, bool) or not re.fullmatch(r"\d+", str(value)):
        raise ValueError("invalid integer")
    return int(str(value))


def time_range(value: object) -> str:
    text = str(value).strip().replace("：", ":").replace("–", "-")
    match = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", text)
    if not match:
        raise ValueError("invalid time range")
    h1, m1, h2, m2 = map(int, match.groups())
    if not (0 <= h1 <= 23 and 0 <= h2 <= 23 and 0 <= m1 <= 59 and 0 <= m2 <= 59):
        raise ValueError("invalid clock time")
    if h1 * 60 + m1 >= h2 * 60 + m2:
        raise ValueError("invalid interval")
    return f"{h1:02d}:{m1:02d}-{h2:02d}:{m2:02d}"


def normalize_date(value) -> date:
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T].*)?", text):
        return date.fromisoformat(text[:10])
    if re.fullmatch(r"\d{8}", text):
        return datetime.strptime(text, "%Y%m%d").date()
    if re.fullmatch(r"\d{10}|\d{13}", text):
        seconds = int(text) / (1000 if len(text) == 13 else 1)
        return datetime.fromtimestamp(seconds, CHINA_TIME).date()
    raise ValueError("无法识别服务端日期")
