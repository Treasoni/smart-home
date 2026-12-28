"""Owner-initiated Quark web login on an operator-controlled NAS.

Interoperability reference: qrypt/pkg/drivers/quark/login.go at a6583dd5.
All destinations are fixed. The browser sees only the locally rendered QR
and progress. Only the native Quark adapter receives the resulting web session.
"""
from __future__ import annotations

import asyncio
import logging
import re
from contextvars import ContextVar
from urllib.parse import urlencode
from uuid import uuid4

import httpx2
from fastapi import HTTPException

from . import cloud_oauth

BINDING = "quark-local-web-v1"
_START = "https://uop.quark.cn/cas/ajax/getTokenForQrcodeLogin"
_STATUS = "https://uop.quark.cn/cas/ajax/getServiceTicketByQrcodeToken"
_CONFIRM = "https://pan.quark.cn/account/info"
_CHECK = "https://drive.quark.cn/1/clouddrive/file/sort"
_WEB_CLIENT = "532"  # Public web QR protocol identifier, not a QuarkOpen application.
_FAILED = "夸克暂时无法确认登录，请在夸克 App 检查账号后重新扫码。"
_LIMITED = "夸克需要进一步验证或暂时限制登录，请在夸克 App 确认后稍后再试。"
_EXPIRED = "夸克登录二维码已过期，请重新生成。"
_INVALID = "夸克登录信息不完整，请重新扫码。"

# Both query strings and response headers are sensitive. Limit suppression
# to this async context, including debug traces of Set-Cookie.
_private = ContextVar("quark_local_login", default=False)
for _name in ("httpx2", "httpcore2.http11"):
    logging.getLogger(_name).addFilter(lambda record: not _private.get())


def cookie_fields(cookie: str) -> dict[str, str]:
    # Reject malformed or ambiguous identities before passing anything to another HTTP client.
    invalid = "无法核对夸克登录账号，请使用本人账号重新扫码"
    if not isinstance(cookie, str) or len(cookie) > 16384:
        raise HTTPException(422, invalid)
    fields = {}
    for pair in cookie.split(";"):
        name, equal, value = pair.lstrip(" ").partition("=")
        if (not equal or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name)
                or not re.fullmatch(r"[!-~]{0,8192}", value) or any(char in value for char in '"\\,')
                or name in fields or (name.lower() == "__uid" and name != "__uid")):
            raise HTTPException(422, invalid)
        fields[name] = value
    if not re.fullmatch(r"[A-Za-z0-9._~%+=/@-]{1,256}", fields.get("__uid", "")):
        raise HTTPException(422, invalid)
    return fields


def _session(response: httpx2.Response, existing: dict[str, str]) -> dict[str, str]:
    """Accept only provider-set cookies on these two fixed first-party hosts."""
    result = existing.copy()
    seen = set()
    for part in response.cookies.jar:
        if part.domain.lstrip(".").lower() not in {"quark.cn", response.request.url.host}:
            continue
        if (part.name in seen or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", part.name)
                or not isinstance(part.value, str) or not re.fullmatch(r"[!-:<-~]{0,8192}", part.value)):
            raise ValueError
        seen.add(part.name)
        if part.name == "__uid" and existing and part.value != existing.get("__uid"):
            raise ValueError
        if part.value and not part.is_expired():
            result[part.name] = part.value
        else:
            result.pop(part.name, None)
    return result


def _header(values: dict[str, str]) -> str:
    header = "; ".join(f"{key}={value}" for key, value in values.items())
    if len(header) > 16384 or not values.get("__uid") or not (values.get("__pus") or values.get("__puus")):
        raise HTTPException(502, _INVALID)
    cookie_fields(header)
    return header


async def _get(endpoint: str, params: dict, session: dict[str, str] | None = None):
    headers = {"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "SmartHome-Cinema/1.0"}
    if session is not None:
        if endpoint != _CHECK:
            raise HTTPException(422, _INVALID)
        headers["Cookie"] = _header(session)
    context = _private.set(True)
    try:
        async with asyncio.timeout(15), httpx2.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=12, headers=headers,
        ) as client:
            async with client.stream("GET", endpoint, params=params) as response:
                if response.status_code in (401, 403, 429):
                    raise HTTPException(429 if response.status_code == 429 else 422, _LIMITED)
                if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                    raise ValueError
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 262144:
                        raise ValueError
                    body.extend(chunk)
                payload = cloud_oauth.unique_object(body)
                cookies = _session(response, session or {}) if endpoint in (_CONFIRM, _CHECK) else {}
                return payload, cookies
    except (ValueError, RecursionError, OverflowError, httpx2.CookieConflict):
        raise HTTPException(502, _INVALID) from None
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL):
        raise HTTPException(502, "无法连接夸克网盘，请检查家庭主机的网络后重试。") from None
    finally:
        _private.reset(context)


async def _challenge(code: str = "") -> str | None:
    params = {"client_id": _WEB_CLIENT, "v": "1.2", "request_id": str(uuid4())}
    if code:
        params["token"] = code
    reply, _ = await _get(_STATUS if code else _START, params)
    status = reply.get("status")
    if code and status == 50004001:
        return None
    if code and status == 50004002:
        raise HTTPException(410, _EXPIRED)
    if code and status == 50004004:
        raise HTTPException(410, "已取消夸克登录，需要时可重新扫码。")
    if status != 2000000:
        raise HTTPException(422, _FAILED)
    data = reply.get("data")
    fields = data.get("members") if isinstance(data, dict) else None
    key = "service_ticket" if code else "token"
    value = fields.get(key) if isinstance(fields, dict) else None
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,1024}", value):
        raise HTTPException(502, _INVALID)
    return value


async def start() -> cloud_oauth.Challenge:
    code = await _challenge()
    if not code or len(code) > 512:
        raise HTTPException(502, _INVALID)
    qr = "https://su.quark.cn/4_eMHBJ?" + urlencode({
        "token": code, "client_id": _WEB_CLIENT, "ssb": "weblogin", "uc_param_str": "",
        "uc_biz_str": "S:custom|OPT:SAREA@0|OPT:IMMERSIVE@1|OPT:BACK_BTN_STYLE@0",
    })
    return cloud_oauth.Challenge("quark", cloud_oauth._image(qr), 2, 180, code, verifier=BINDING)


async def poll(challenge: cloud_oauth.Challenge) -> str | dict:
    if challenge.drive != "quark" or challenge.verifier != BINDING or not challenge.code:
        raise HTTPException(410, _EXPIRED)
    ticket = await _challenge(challenge.code)
    if ticket is None:
        return "waiting"
    # Never replay a one-use ticket after a failure or a cancelled setup.
    challenge.code = ""
    _, session = await _get(_CONFIRM, {"st": ticket, "lw": "scan"})
    reply, updated = await _get(_CHECK, {
        "pr": "ucpro", "fr": "pc", "uc_param_str": "", "pdir_fid": "0", "_page": "1", "_size": "1",
    }, session)
    if (type(reply.get("code")) is not int or reply["code"] != 0 or reply.get("status", 200) != 200
            or not isinstance(reply.get("data"), dict) or not isinstance(reply["data"].get("list"), list)):
        raise HTTPException(422, _FAILED)
    return {"cookie": _header(updated)}
