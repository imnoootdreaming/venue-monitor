"""Persist a verified session for this Windows user using DPAPI."""
import ctypes
from ctypes import wintypes
from datetime import datetime
import http.cookiejar
import json
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

from .service import API_BASE, ORIGIN, CHINA_TIME, AuthenticationRequired, BlockRedirects, ProbeError

MAGIC = b"XMU-SPORTS-DPAPI-1\x00"


class DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def protect_local_data(data: bytes, *, decrypt: bool) -> bytes:
    if os.name != "nt":
        raise ProbeError("本机会话保存功能需要 Windows。")
    if not data:
        raise ProbeError("会话数据为空。")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    input_blob = DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output_blob = DataBlob()
    function = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    function.argtypes = [
        ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob),
    ]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    ok = function(ctypes.byref(input_blob), None, None, None, None, 1, ctypes.byref(output_blob))
    try:
        if not ok:
            raise ProbeError("Windows 会话加解密失败，需要在原 Windows 用户下重新接入。")
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        ctypes.memset(buffer, 0, len(data))
        if output_blob.pbData:
            ctypes.memset(output_blob.pbData, 0, output_blob.cbData)
            kernel32.LocalFree(ctypes.cast(output_blob.pbData, ctypes.c_void_p))


def save_session(payload: dict, path: Path) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    encrypted = MAGIC + protect_local_data(raw, decrypt=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(encrypted)
    temporary.replace(path)


def load_session(path: Path) -> dict:
    try:
        data = path.read_bytes()
        if not data.startswith(MAGIC):
            raise ProbeError("会话文件格式不正确。")
        result = json.loads(protect_local_data(data[len(MAGIC):], decrypt=True).decode("utf-8"))
        if not isinstance(result, dict) or result.get("origin") != ORIGIN:
            raise ProbeError("会话文件不属于当前体育预约服务。")
        if not isinstance(result.get("cookie"), str) or not result["cookie"]:
            raise ProbeError("会话文件缺少有效 Cookie。")
        return result
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise AuthenticationRequired("本机没有可用的已保存会话，需要重新接入。") from None


def entry_parameters(entry_url: str) -> dict:
    try:
        url = urllib.parse.urlsplit(entry_url.strip())
        if (url.scheme != "https" or url.hostname != "xdty.xmu.edu.cn"
                or url.port not in (None, 443) or url.username or url.password
                or not url.path.startswith("/bdlp_h5_fitness_test/view/")):
            raise ProbeError("只接受当前厦大体育官方页面的正常入口地址。")
        parameters = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
        if not parameters.get("token") or not parameters.get("uid"):
            raise AuthenticationRequired("该页面不是带登录参数的原始预约入口。")
        parameters.update({"term_id": "", "id": ""})
        return parameters
    except ValueError:
        raise ProbeError("入口地址格式不正确。") from None


def bootstrap(entry_url: str) -> dict:
    parameters = entry_parameters(entry_url)
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(BlockRedirects(), urllib.request.HTTPCookieProcessor(jar))
    request = urllib.request.Request(
        API_BASE + "/index/Index/checkLogin",
        data=urllib.parse.urlencode(parameters).encode("utf-8"),
        headers={
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Referer": ORIGIN + "/bdlp_h5_fitness_test/view/stadium/home.html",
        },
        method="POST",
    )
    try:
        with opener.open(request, timeout=15) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ProbeError("登录校验响应超过预期大小。")
        payload = json.loads(raw.decode("utf-8"))
    except (urllib.error.URLError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ProbeError("正常登录校验请求失败，未保存会话。") from None
    if not isinstance(payload, dict) or type(payload.get("status")) is not int or payload["status"] != 1:
        raise AuthenticationRequired("原始入口未通过服务器登录校验，可能需要重新从小程序首页进入预约模块。")
    # The official home page also submits its original entry parameters here.
    # Preserve that normal initialization step before querying the stadium module.
    home_parameters = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(entry_url).query, keep_blank_values=True))
    home_request = urllib.request.Request(
        API_BASE + "/index/Stadium/getStadiumList",
        data=urllib.parse.urlencode(home_parameters).encode("utf-8"),
        headers={"X-Requested-With": "XMLHttpRequest", "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8", "Referer": ORIGIN + "/bdlp_h5_fitness_test/view/stadium/home.html"},
        method="POST",
    )
    try:
        with opener.open(home_request, timeout=15) as response:
            home_payload = json.loads(response.read(1024 * 1024).decode("utf-8"))
    except (urllib.error.URLError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ProbeError("预约首页的正常初始化请求失败。") from None
    if not isinstance(home_payload, dict) or type(home_payload.get("status")) is not int or home_payload["status"] != 1:
        raise AuthenticationRequired("预约首页未通过正常初始化校验。")
    cookie_request = urllib.request.Request(API_BASE + "/stadium/interval/getInterval")
    jar.add_cookie_header(cookie_request)
    cookie = cookie_request.get_header("Cookie", "")
    if not cookie or not any(part.strip().startswith("PHPSESSID=") for part in cookie.split(";")):
        raise AuthenticationRequired("登录校验未建立预期会话，需要核实当前客户端登录方式。")
    return {
        "origin": ORIGIN,
        "cookie": cookie,
        "uid": parameters["uid"],
        "created_at": datetime.now(CHINA_TIME).isoformat(),
    }
