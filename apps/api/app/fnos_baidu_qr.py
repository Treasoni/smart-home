"""Owner-initiated Baidu Netdisk web QR session on the administrator's server.

Protocol reference: kaixin88/kuaiying (nas/baidu_auth.py and nas/baidu_share.py).
Only a phone-confirmed session from this challenge can be used. No passwords,
browser imports, third-party QR relays, script execution or test writes.
"""
import asyncio
import json
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx2
from fastapi import HTTPException

from . import cloud_oauth, fnos_drive, fnos_skill_open, transfer_baidu as pan, webdav
from .fnos_skill_types import Entry, SkillError
from .transfer_types import name_key, root_names

BINDING = "baidu-local-web-v1"
_PASSPORT = "https://passport.baidu.com"
_MAIN = pan._ORIGIN + "/disk/main"
_MOBILE_AUTH = "https://wappass.baidu.com/v3/login/api/auth"
_AUTH_PARAMS = {"return_type": "5", "tpl": "netdisk", "u": _MAIN}
_MOBILE_PARAMS = {"notjump": "1", **_AUTH_PARAMS}
_MOBILE_HOP = object()
_LOGIN = "请在百度网盘 App 确认账号，重新扫码连接。"
_LIMITED = "百度需要进一步验证或暂时限制访问，请先在百度网盘 App 核对后再试。"
_INVALID = "百度未返回可用的登录二维码，请稍后重新获取。"
_CHANNEL = "未能读取百度扫码确认结果，请在百度网盘 App 核对后重新扫码。"
_EXCHANGE = "已收到手机确认，但百度账号登录接口未正常应答。请重新获取二维码。"
_AUTH = "百度账号已确认，但网盘授权接口未返回预期的登录结果。请重新扫码。"
_MOBILE = "手机确认后的百度移动授权未完成。请检查百度网盘 App 中的验证提示。"
_LANDING = "已收到百度授权回跳，但未能打开网盘主页。请检查主机网络后重试。"
_SESSION = "百度未建立有效的网盘会话，请在百度网盘 App 核对登录状态后重试。"
_PROBE = "已收到百度扫码确认，但无法核对网盘目录。请在百度网盘 App 检查登录状态后重试。"
_EXPIRED = "百度网盘二维码已失效，请重新获取。"
_READ = "暂时无法核对百度网盘目录，请检查权限和目录内容。"
_CREATE = "无法确认新目录，请先在百度网盘内核对。"
_COPY = "无法确认复制结果，请在百度网盘内核对，勿重复提交。"
_CONFLICT = "目标位置已有同名内容，请选择新的空目录。"
_ERRORS = (ValueError, TypeError, KeyError, RecursionError, OverflowError, httpx2.CookieConflict, httpx2.InvalidURL)


@dataclass(repr=False)
class _Challenge(cloud_oauth.Challenge):
    cookies: httpx2.Cookies = field(default_factory=httpx2.Cookies)
    deadline: float = 0


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _quote(match):
    # Preserve double-quoted JSON as is. In a single-quoted string only
    # change the delimiters and the escapes that depend on those delimiters.
    if match[1] is None:
        return match[0]

    def escape(part):
        return {r"\'": "'", '"': r'\"', "\r": r"\r", "\n": r"\n"}.get(part[0], part[0])

    return '"' + re.sub(r'\\.|["\r\n]', escape, match[1]) + '"'


def _object(raw):
    """Parse JSON and Baidu's quoted JSONP objects strictly as data."""
    if not isinstance(raw, str) or len(raw) > 65536:
        raise ValueError
    body = raw.strip()
    callback = re.fullmatch(r"[\w.$]{1,128}\(\s*(\{.*\})\s*\);?", body, re.S | re.ASCII)
    if callback:
        body = callback[1]
    try:
        result = json.loads(body, object_pairs_hook=_unique)
    except json.JSONDecodeError:
        # Some responses quote keys and the nested channel JSON with single quotes.
        body = re.sub(r'''"(?:[^"\\]|\\.)*"|'((?:[^'\\]|\\.)*)' ''', _quote, body, flags=re.VERBOSE)
        result = json.loads(body, object_pairs_hook=_unique)
    if not isinstance(result, dict):
        raise ValueError
    return result


@asynccontextmanager
async def _login(invalid=_INVALID):
    private = fnos_drive._private.set(True)
    try:
        async with asyncio.timeout(58), fnos_drive._client() as client:
            client.headers.update({"Referer": pan._ORIGIN + "/", "Accept-Encoding": "identity"})
            yield client
    except pan._Refused as exc:
        raise HTTPException(422, _LIMITED if exc.reason == "blocked" else _LOGIN) from None
    except _ERRORS:
        raise HTTPException(502, invalid) from None
    except (OSError, httpx2.HTTPError):
        raise HTTPException(502, "无法连接百度网盘，请检查家庭主机网络。") from None
    finally:
        fnos_drive._private.reset(private)


def _redirect(raw, *, mobile):
    # Only the Passport auth endpoint can request this one mobile handoff.
    # Recreate the request locally, with no ticket or arbitrary return URL.
    if not raw or len(raw) > 8500 or not re.fullmatch(r"[!-~]+", raw):
        raise ValueError
    location = urlsplit(raw)
    if location.scheme != "https":
        raise ValueError
    if mobile and location.netloc == "wappass.baidu.com" and location.path == "/v3/login/api/auth":
        params = parse_qs(location.query, strict_parsing=True, keep_blank_values=True,
                          max_num_fields=len(_MOBILE_PARAMS))
        if location.fragment or params != {k: [v] for k, v in _MOBILE_PARAMS.items()}:
            raise ValueError
        return _MOBILE_HOP
    if (location.netloc != "pan.baidu.com" or location.path not in {"/disk/main", "/disk/main/"}
            or len(location.query) > 8192):
        raise ValueError
    return location.query


async def _get(client, url, params=None, *, timeout=10, page=False, mobile=False):
    async with client.stream("GET", url, params=params, timeout=timeout, follow_redirects=False) as response:
        if response.status_code in (401, 403, 429):
            raise HTTPException(429 if response.status_code == 429 else 422, _LIMITED)
        if page and response.status_code in (302, 303):
            return _redirect(response.headers.get("location", ""), mobile=mobile)
        if response.status_code != 200:
            raise ValueError
        if page and "json" not in response.headers.get("content-type", "").lower():
            # Only first-party cookies matter. Never decompress or execute HTML.
            return
        if response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError
        data = bytearray()
        async for part in response.aiter_bytes():
            data.extend(part)
            if len(data) > 65536:
                raise ValueError
    payload = _object(data.decode("utf-8-sig"))
    if payload.get("vcode_str") or payload.get("vcode_img") or payload.get("captcha"):
        raise HTTPException(422, _LIMITED)
    if page:
        info = payload.get("errInfo")
        codes = {str(payload.get("errno", 0)), str(payload.get("code", 0)),
                 str(info.get("no", 0)) if isinstance(info, dict) else "0"}
        if codes.intersection({"310004", "310005"}):
            raise HTTPException(410, _EXPIRED)
        if codes != {"0"}:
            raise HTTPException(422, _LIMITED)
    return payload


def _params(gid):
    stamp = int(time.time() * 1000)
    return {"tpl": "netdisk", "apiver": "v3", "gid": gid, "tt": stamp, "_": stamp}


async def start() -> cloud_oauth.Challenge:
    gid = str(uuid4()).upper()
    async with _login() as client:
        data = await _get(client, _PASSPORT + "/v2/api/getqrcode", dict(_params(gid), lp="pc"))
        if str(data.get("errno")) != "0":
            raise HTTPException(422, _LIMITED)
        sign = data.get("sign")
        if not isinstance(sign, str) or not re.fullmatch(r"[a-zA-Z0-9_~.+/=-]{1,512}", sign):
            raise ValueError
        payload = "https://wappass.baidu.com/wp/?qrlogin&" + urlencode({
            "error": 0, "sign": sign, "cmd": "login", "lp": "pc", "tpl": "netdisk",
            "adapter": 3, "qrloginfrom": "pc",
        })
        return _Challenge("baidu", cloud_oauth._image(payload), 3, 240, sign, verifier=BINDING,
                          sign=gid, cookies=client.cookies, deadline=time.monotonic() + 240)


def _session_cookie(client):
    # Let the cookie jar enforce domain, path and expiry. Never persist Passport-only cookies.
    endpoint = pan._ORIGIN + "/api/list"
    cookies = httpx2.Cookies(client.cookies)
    # Passport may also set a generic STOKEN. Prefer the drive-specific one
    # only when the jar would send it to the actual directory endpoint.
    scoped = httpx2.Cookies()
    for cookie in cookies.jar:
        if cookie.name == "STOKEN" and cookie.domain.lstrip(".") == "pan.baidu.com" and cookie.value:
            scoped.jar.set_cookie(cookie)
    if httpx2.Request("GET", endpoint, cookies=scoped).headers.get("cookie"):
        for cookie in list(cookies.jar):
            if cookie.name == "STOKEN" and cookie.domain.lstrip(".") == "baidu.com":
                cookies.jar.clear(cookie.domain, cookie.path, cookie.name)
    request = httpx2.Request("GET", endpoint, cookies=cookies)
    pairs = {}
    for field in request.headers.get("cookie", "").split(";"):
        name, _, value = field.strip().partition("=")
        if name not in {"BDUSS", "BDUSS_BFESS", "BAIDUID", "BAIDUID_BFESS", "STOKEN", "PANPSC",
                        "csrfToken", "ndut_fmt", "XFI", "XFCS", "XFT"}:
            continue
        if not value and name != "BDUSS":
            continue
        if (name in pairs and pairs[name] != value) or not re.fullmatch(r"[!-:<-~]{1,8192}", value):
            raise ValueError
        pairs[name] = value
    cookie = "; ".join(f"{key}={value}" for key, value in pairs.items())
    if not pairs.get("BDUSS") or len(cookie) > 16384:
        raise HTTPException(422, _SESSION)
    return cookie


async def _exchange(client, ticket):
    stamp = int(time.time() * 1000)
    stage = _EXCHANGE
    try:
        await _get(client, _PASSPORT + "/v3/login/main/qrbdusslogin", {
            "tpl": "netdisk", "apiver": "v3", "loginVersion": "v4", "qrcode": 1,
            "bduss": ticket, "tt": stamp, "v": stamp, "u": _MAIN,
        }, page=True)
        stage = _AUTH
        query = await _get(client, _PASSPORT + "/v3/login/api/auth/", _AUTH_PARAMS, page=True, mobile=True)
        if query is _MOBILE_HOP:
            stage = _MOBILE
            query = await _get(client, _MOBILE_AUTH, _MOBILE_PARAMS, page=True)
        stage = _LANDING
        await _get(client, _MAIN + ("?" + query if isinstance(query, str) and query else ""), page=True)
    except _ERRORS + (httpx2.HTTPError, OSError):
        raise HTTPException(502, stage) from None


async def _confirm(client, ticket):
    await _exchange(client, ticket)
    # Require successful read access with precisely the session we will save.
    try:
        headers = {"Cookie": _session_cookie(client), "Referer": _MAIN}
    except _ERRORS:
        raise HTTPException(502, _SESSION) from None
    try:
        token = await pan._token(client, headers)
        check = await pan._data(await client.get(
            pan._ORIGIN + "/api/list", headers=headers,
            params={**pan._WEB, "bdstoken": token, "dir": "/", "num": 1, "page": 1},
        ))
    except pan._Refused as exc:
        raise HTTPException(422, _LIMITED if exc.reason == "blocked" else _PROBE) from None
    except _ERRORS + (httpx2.HTTPError, OSError):
        raise HTTPException(502, _PROBE) from None
    if (check["errno"] or not isinstance(check.get("list"), list)
            or not all(isinstance(row, dict) for row in check["list"])):
        raise HTTPException(422, _PROBE)
    return {"cookie": headers["Cookie"]}


async def poll(challenge: cloud_oauth.Challenge) -> str | dict:
    if (not isinstance(challenge, _Challenge) or challenge.drive != "baidu"
            or challenge.verifier != BINDING or not challenge.code or time.monotonic() >= challenge.deadline):
        raise HTTPException(410, _EXPIRED)
    async with _login(_CHANNEL) as client:
        client.cookies = challenge.cookies
        try:
            result = await _get(client, _PASSPORT + "/channel/unicast",
                                dict(_params(challenge.sign), channel_id=challenge.code), timeout=33)
        except httpx2.ReadTimeout:
            # This is a long poll. Only the status request can be repeated.
            return "waiting"
        if not challenge.code or time.monotonic() >= challenge.deadline:
            raise HTTPException(410, _EXPIRED)
        challenge.cookies = client.cookies
        if str(result.get("errno")) == "1":
            return "waiting"
        if str(result.get("errno")) != "0" or result.get("channel_id", challenge.code) != challenge.code:
            raise HTTPException(422, _LIMITED)
        message = result.get("channel_v")
        if not isinstance(message, dict):
            message = _object(message)
        state = str(message.get("status"))
        if state == "1":
            return "scanned"
        challenge.code = ""
        challenge.cookies = httpx2.Cookies()
        if state == "2":
            raise HTTPException(410, "已取消百度网盘授权，请按需重新扫码。")
        if state != "0":
            raise HTTPException(410, _EXPIRED)
        ticket = message.get("v")
        if not isinstance(ticket, str) or not re.fullmatch(r"[!-~]{1,4096}", ticket):
            raise ValueError
        return await _confirm(client, ticket)


@asynccontextmanager
async def _session(drive, auth, error):
    if drive != "baidu" or not isinstance(auth, dict) or not isinstance(auth.get("cookie"), str):
        raise SkillError(_LOGIN)
    private = fnos_drive._private.set(True)
    try:
        cookie = pan._session(auth["cookie"])
        async with asyncio.timeout(45), fnos_drive._client() as client:
            headers = {"Cookie": cookie, "Referer": _MAIN}
            yield client, headers, await pan._token(client, headers)
    except pan._Refused as exc:
        raise SkillError({"auth": _LOGIN, "blocked": _LIMITED, "conflict": _CONFLICT,
                          "limit": "请检查百度网盘空间及目录大小，每个目录最多读取 20000 项。"}
                         .get(exc.reason, error)) from None
    except _ERRORS + (OSError, httpx2.HTTPError):
        raise SkillError(error) from None
    finally:
        fnos_drive._private.reset(private)


async def _read(session, parent):
    if parent != "/":
        fnos_skill_open._path(parent)
    rows = await pan._listing(*session, directory=parent, limit=20_000)
    entries = [fnos_skill_open._row("baidu", parent, row) for row in rows]
    if entries and not root_names(entry.name for entry in entries):
        raise ValueError
    return entries


async def listing(drive: str, auth: dict, parent: str) -> list[Entry]:
    async with _session(drive, auth, _READ) as session:
        return await _read(session, parent)


async def mkdir(drive: str, auth: dict, parent: str, name: str) -> str:
    async with _session(drive, auth, _CREATE) as session:
        client, headers, token = session
        base = "" if parent == "/" and name == "影视墙新片" else fnos_skill_open._path(parent)
        path = fnos_skill_open._path(base + "/" + fnos_skill_open._name(name))
        before = await _read(session, parent)
        if any(name_key(row.name) == name_key(name) for row in before):
            raise SkillError(_CONFLICT)
        data = await pan._data(await client.post(
            pan._ORIGIN + "/api/create", headers=headers,
            params={**pan._WEB, "a": "commit", "bdstoken": token},
            data={"path": path, "isdir": 1, "rtype": 0, "size": "", "block_list": "[]", "method": "post"},
        ))
        identity = str(pan._id(data.get("fs_id")))
        if (data["errno"] or data.get("path") != path or str(data.get("isdir")) != "1"
                or any(row.identity == identity for row in before)
                or Entry(path, name, True, identity=identity) not in await _read(session, parent)):
            raise SkillError(_CREATE)
        return path


async def copy(drive: str, auth: dict, source: Entry, destination: str, name: str) -> None:
    """Copy only into a newly created empty leaf. The worker verifies both files afterwards."""
    async with _session(drive, auth, _COPY) as session:
        client, headers, token = session
        if (not isinstance(source, Entry) or source.folder is not False or type(source.size) is not int
                or source.size <= 0 or not fnos_skill_open._name(name).lower().endswith(webdav.VIDEO)
                or fnos_skill_open._path(source.id).rsplit("/", 1)[-1] != source.name
                or source.name.lower().rsplit(".", 1)[-1] != name.lower().rsplit(".", 1)[-1]):
            raise ValueError
        parent = fnos_skill_open._path(source.id.rsplit("/", 1)[0])
        if (name_key(parent) == name_key(fnos_skill_open._path(destination))
                or source not in await _read(session, parent) or await _read(session, destination)):
            raise SkillError(_CONFLICT)
        item = {"path": source.id, "dest": destination, "newname": name, "ondup": "fail"}
        result = await pan._data(await client.post(
            pan._ORIGIN + "/api/filemanager", headers=headers,
            params={**pan._WEB, "opera": "copy", "bdstoken": token, "async": 0, "ondup": "fail"},
            data={"async": 0, "ondup": "fail", "filelist": json.dumps([item], ensure_ascii=False)},
        ))
        info = result.get("info")
        if (result["errno"] or result.get("taskid") or result.get("task_id") or not isinstance(info, list)
                or len(info) != 1 or not isinstance(info[0], dict) or str(info[0].get("errno")) != "0"):
            raise SkillError(_COPY)
