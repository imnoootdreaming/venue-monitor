"""Persist a verified session for this Windows user using DPAPI."""
import base64
import io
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

from . import binding_log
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


def log_profile_fields(source, payload):
    # Only known schema labels may reach the log. Dynamic map keys can be user IDs.
    fields = {"nickname", "displayname", "username", "name", "wxname", "wechatname",
              "avatar", "avatarurl", "headimg", "headimgurl", "headimage", "headurl",
              "portrait", "portraiturl", "photo", "photourl", "昵称", "头像"}
    containers = {"data", "userinfo", "user", "profile", "result", "account", "wechat"}
    found = set()
    pending = [(source, payload)]
    while pending:
        path, value = pending.pop()
        if isinstance(value, list):
            pending.extend((path + "[]", item) for item in value if isinstance(item, (dict, list)))
        elif isinstance(value, dict):
            for key, item in value.items():
                label = key.lower().replace("_", "").replace("-", "")
                if label in fields:
                    state = "有值" if isinstance(item, str) and item.strip() else "空或非文本"
                    found.add(f"{path}.{key}={state}")
                if isinstance(item, (dict, list)):
                    pending.append((path + "." + (key if label in containers else "*"), item))
    binding_log.LOG.info("%s 资料候选字段：%s", source, "，".join(sorted(found)) or "未命中")


def wechat_profile(parameters, response):
    """Read optional display fields from the current account's normal login response."""
    profile = {}
    log_profile_fields("entry", parameters)
    log_profile_fields("checkLogin", response)
    data = response.get("data", {})
    candidates = [parameters]
    if isinstance(data, dict) and str(data.get("uid", parameters["uid"])) == str(parameters["uid"]):
        candidates = [data.get("userInfo"), data, *candidates]
    avatar_url = None
    for source in candidates:
        if not isinstance(source, dict) or str(source.get("uid", parameters["uid"])) != str(parameters["uid"]):
            continue
        name = source.get("nickName") or source.get("nickname")
        if isinstance(name, str) and name.strip():
            profile.setdefault("nickname", " ".join(name.split())[:64])
        address = source.get("avatarUrl") or source.get("headimgurl")
        if not avatar_url and isinstance(address, str):
            try:
                url = urllib.parse.urlsplit(address)
                if (url.scheme == "https" and url.hostname in {"wx.qlogo.cn", "thirdwx.qlogo.cn"}
                        and not url.username and not url.password and url.port in (None, 443)):
                    avatar_url = address
            except ValueError:
                pass
    if avatar_url:
        # A separate opener keeps venue cookies out of the avatar request.
        from PIL import Image, ImageOps, UnidentifiedImageError
        try:
            with urllib.request.build_opener(BlockRedirects()).open(avatar_url, timeout=3) as reply:
                raw = reply.read(1024 * 1024 + 1)
            if len(raw) <= 1024 * 1024:
                with Image.open(io.BytesIO(raw)) as image:
                    if max(image.size) <= 2048:
                        thumb = ImageOps.fit(image.convert("RGB"), (80, 80))
                        small = io.BytesIO()
                        thumb.save(small, "PNG")
                        profile["avatar"] = base64.b64encode(small.getvalue()).decode("ascii")
        except (OSError, ValueError, ProbeError, Image.DecompressionBombError, UnidentifiedImageError):
            pass
    binding_log.LOG.info("绑定资料解析：昵称=%s，可用头像地址=%s，头像已读取=%s",
                         bool(profile.get("nickname")), bool(avatar_url), bool(profile.get("avatar")))
    return profile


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
        "wechat_profile": wechat_profile(parameters, payload),
        "created_at": datetime.now(CHINA_TIME).isoformat(),
    }
