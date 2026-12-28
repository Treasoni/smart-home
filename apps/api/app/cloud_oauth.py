"""Server-side device grants for the administrator's own registered applications."""
import asyncio
import base64
import hashlib
import io
import json
import logging
import re
import secrets
from dataclasses import dataclass

import httpx2
import qrcode
from fastapi import HTTPException
from qrcode.image.pure import PyPNGImage

from .transfer_types import Drive

_START_115 = "https://passportapi.115.com/open/authDeviceCode"
_STATUS_115 = "https://qrcodeapi.115.com/get/status/"
_TOKEN_115 = "https://passportapi.115.com/open/deviceCodeToToken"
_START_BAIDU = "https://openapi.baidu.com/oauth/2.0/device/code"
_TOKEN_BAIDU = "https://openapi.baidu.com/oauth/2.0/token"
_INVALID = "网盘授权服务返回异常，请重新获取二维码。"
_EXPIRED = "二维码已失效，请重新获取。"
_DECLINED = "已取消授权。如需连接，请重新扫码。"
_APPLICATION = "请核对网盘开放平台的应用信息，并确认该应用已获准使用设备授权。"
_QUARK = "夸克请使用网盘连接页的本地扫码登录。"
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,8192}")


# 115 requires a signed query on its status GET. Keep that one URL out of HTTPX's INFO log.
logging.getLogger("httpx2").addFilter(lambda record: _STATUS_115 not in record.getMessage())


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def _invalid_constant(value):
    raise ValueError


def unique_object(body: bytes) -> dict:
    payload = json.loads(body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_constant)
    if not isinstance(payload, dict):
        raise ValueError
    return payload


@dataclass(repr=False)
class Challenge:
    """The public user code is for manual confirmation. The device code stays on the server."""
    drive: Drive
    image: str
    interval: int
    expires_in: int
    code: str
    client_id: str = ""
    client_secret: str = ""
    verifier: str = ""
    sign: str = ""
    timestamp: int = 0
    user_code: str = ""
    verification_uri: str = ""
    token_ttl: int = 0


def _image(text: str) -> str:
    stream = io.BytesIO()
    qrcode.make(text, image_factory=PyPNGImage, box_size=6, border=4).save(stream)
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


async def _request(endpoint: str, fields: dict) -> dict:
    status_check = endpoint == _STATUS_115
    try:
        async with asyncio.timeout(12), httpx2.AsyncClient(
            timeout=10, follow_redirects=False, trust_env=False, headers={"Accept-Encoding": "identity"},
        ) as client:
            args = {"params": fields} if status_check else {"data": fields}
            async with client.stream("GET" if status_check else "POST", endpoint, **args) as response:
                if response.status_code == 429:
                    raise HTTPException(429, "网盘授权请求过多，请稍后重试。")
                if response.status_code in (401, 403):
                    raise HTTPException(422, _APPLICATION)
                if (response.status_code not in (200, 400)
                        or response.headers.get("Content-Encoding", "identity") != "identity"):
                    raise HTTPException(502, _INVALID)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 65536:
                        raise HTTPException(502, _INVALID)
                    body.extend(chunk)
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise HTTPException(502, _INVALID)
        if response.status_code != 200 and not payload.get("error"):
            raise HTTPException(422, _APPLICATION)
        return payload
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(502, _INVALID) from None
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL) as exc:
        if status_check and isinstance(exc, httpx2.ReadTimeout):
            raise
        raise HTTPException(502, "暂时无法连接网盘授权服务，请检查网络后重试。") from None


def _field(values: dict, key: str, pattern: str = r"[A-Za-z0-9_-]{1,256}") -> str:
    value = values.get(key)
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise HTTPException(502, _INVALID)
    return value


def _data_115(payload: dict, *, pending: bool = False) -> dict:
    if not any(key in payload for key in ("state", "code", "error", "errno")):
        raise HTTPException(502, _INVALID)
    if (payload.get("error") or payload.get("errno") or payload.get("code")
            or payload.get("state", 1) != 1):
        if pending:
            raise HTTPException(410, _EXPIRED)
        raise HTTPException(422, _APPLICATION)
    if not isinstance(payload.get("data"), dict):
        raise HTTPException(502, _INVALID)
    return payload["data"]


def _seconds(payload: dict, name: str, default: int) -> int:
    value = payload.get(name, default)
    if type(value) is not int or value <= 0:
        raise HTTPException(502, _INVALID)
    return value


async def start(drive: Drive, client_id: str, client_secret: str) -> Challenge:
    if drive == "115":
        if not isinstance(client_id, str) or not re.fullmatch(r"[0-9]{1,32}", client_id) or client_secret != "":
            raise HTTPException(422, "115 设备授权只需填写自有应用的数字 App ID。")
        # 115 uses standard Base64 (including padding), not base64url.
        verifier = secrets.token_hex(32)
        digest = base64.b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii")
        data = _data_115(await _request(_START_115, {
            "client_id": client_id, "code_challenge": digest, "code_challenge_method": "sha256",
        }))
        qr = _field(data, "qrcode", r"https://115\.com/scan/[A-Za-z0-9_-][A-Za-z0-9._~-]{0,511}")
        return Challenge(drive, _image(qr), 3, min(180, _seconds(data, "expires_in", 180)),
                         code=_field(data, "uid"), verifier=verifier, sign=_field(data, "sign"),
                         timestamp=_seconds(data, "time", 0))
    if drive != "baidu":
        raise HTTPException(422, _QUARK)
    if not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
               for value in (client_id, client_secret)):
        raise HTTPException(422, "请填写百度网盘自有应用的 API Key 和 Secret Key。")
    data = await _request(_START_BAIDU, {
        "client_id": client_id, "response_type": "device_code", "scope": "basic,netdisk",
    })
    if data.get("error"):
        raise HTTPException(422, _APPLICATION)
    # Encode the official user-code page locally. Never fetch a server-provided QR image URL.
    code = _field(data, "user_code", r"[A-Za-z0-9_-]{1,64}")
    image = _image(f"https://openapi.baidu.com/device?code={code}&display=mobile")
    interval = _seconds(data, "interval", 5)
    expires = min(600, _seconds(data, "expires_in", 0))
    if interval >= expires:
        raise HTTPException(410, _EXPIRED)
    return Challenge(drive, image, interval, expires, code=_field(data, "device_code"), user_code=code,
                     client_id=client_id, client_secret=client_secret)


async def poll(challenge: Challenge) -> str | dict:
    if challenge.drive == "115":
        try:
            payload = await _request(_STATUS_115, {
                "uid": challenge.code, "time": challenge.timestamp, "sign": challenge.sign,
            })
        except httpx2.ReadTimeout:
            # A status long-poll may outlast our read deadline. Never retry a token exchange here.
            return "waiting"
        status = _data_115(payload, pending=True).get("status")
        if type(status) is not int:
            raise HTTPException(502, _INVALID)
        if status in (0, 1):
            return "waiting" if status == 0 else "scanned"
        if status in (-1, -2):
            raise HTTPException(410, _DECLINED if status == -2 else _EXPIRED)
        if status != 2:
            raise HTTPException(502, _INVALID)
        tokens = _data_115(await _request(_TOKEN_115, {
            "uid": challenge.code, "code_verifier": challenge.verifier,
        }), pending=True)
        if type(tokens.get("expires_in")) is int and tokens["expires_in"] > 0:
            challenge.token_ttl = tokens["expires_in"]
        return {"access_token": _field(tokens, "access_token", _TOKEN.pattern),
                "refresh_token": _field(tokens, "refresh_token", _TOKEN.pattern)}
    if challenge.drive != "baidu":
        raise HTTPException(422, _QUARK)
    tokens = await _request(_TOKEN_BAIDU, {
        "grant_type": "device_token", "code": challenge.code,
        "client_id": challenge.client_id, "client_secret": challenge.client_secret,
    })
    error = tokens.get("error")
    if error in ("authorization_pending", "slow_down"):
        if error == "slow_down":
            challenge.interval += 5
        return "waiting"
    if error in ("access_denied", "authorization_declined"):
        raise HTTPException(410, _DECLINED)
    if error in ("expired_token", "invalid_grant", "expired_device_code"):
        raise HTTPException(410, _EXPIRED)
    if error:
        raise HTTPException(422, _APPLICATION)
    if "scope" in tokens and (not isinstance(tokens["scope"], str)
                              or "netdisk" not in re.split(r"[, ]+", tokens["scope"])):
        raise HTTPException(422, "未获得百度网盘文件访问权限，请确认应用权限后重新授权。")
    if type(tokens.get("expires_in")) is int and tokens["expires_in"] > 0:
        challenge.token_ttl = tokens["expires_in"]
    # Preserve the AccessToken field used by existing encrypted profiles.
    return {"client_id": challenge.client_id, "client_secret": challenge.client_secret,
            "AccessToken": _field(tokens, "access_token", _TOKEN.pattern),
            "refresh_token": _field(tokens, "refresh_token", _TOKEN.pattern)}
