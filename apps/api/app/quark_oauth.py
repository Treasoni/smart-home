"""Opt-in RFC 8628 adapter for an approved private QuarkOpen deployment.

All endpoints come from the operator's private file. QuarkOpen's signing key
belongs to the storage driver and is never used as an OAuth credential.
"""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
from dataclasses import astuple, dataclass
from pathlib import Path
from urllib.parse import parse_qsl, quote_plus, urlsplit

import httpx2
from fastapi import HTTPException

from . import cloud_oauth as oauth

_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?::443)?")
_SCOPE = re.compile(r'[\x21\x23-\x5b\x5d-\x7e]+(?: [\x21\x23-\x5b\x5d-\x7e]+)*')
_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_EXPIRED = "夸克网盘授权已失效，请重新扫码。"
_DENIED = "已取消夸克网盘授权。"
_CONFIG = "请核对夸克网盘设备授权配置和应用权限。"
_INVALID = "夸克网盘授权服务返回异常，请稍后重试。"
_LIMIT = "夸克网盘授权请求过多，请稍后重试。"


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def _invalid_constant(value):
    raise ValueError


def _object(body: bytes) -> dict:
    payload = json.loads(body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_constant)
    if not isinstance(payload, dict):
        raise ValueError
    return payload


def _origin(url: str, *, complete: bool = False) -> str:
    """Allow only DNS names, HTTPS on 443 and unambiguous ASCII paths."""
    if not re.fullmatch(r"https://[!-~]{1,1016}", url) or "#" in url or ("?" in url and not complete):
        raise ValueError
    parts = urlsplit(url)
    if (len(parts.netloc) > 257 or not _HOST.fullmatch(parts.netloc)
            or parts.hostname.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa"))
            or not re.fullmatch(r"[/A-Za-z0-9._~-]*", parts.path) or "//" in parts.path
            or any(segment in (".", "..") for segment in parts.path.split("/"))):
        raise ValueError
    return "https://" + parts.netloc.removesuffix(":443")


def _scopes(value: str) -> set[str]:
    if not isinstance(value, str) or len(value) > 1024 or not _SCOPE.fullmatch(value):
        raise ValueError
    return set(value.split(" "))


@dataclass(frozen=True, repr=False)
class Config:
    device_endpoint: str
    token_endpoint: str
    verification_origin: str
    client_id: str
    sign_key: str
    scope: str
    client_secret: str = ""

    def __post_init__(self):
        if (not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) for value in (self.client_id, self.sign_key))
                or not re.fullmatch(r"[ -~]{0,512}", self.client_secret)
                or (self.client_secret and not self.client_secret.strip())
                or _origin(self.device_endpoint) != _origin(self.token_endpoint)
                or urlsplit(self.verification_origin).path not in ("", "/")):
            raise ValueError
        _origin(self.verification_origin)
        _scopes(self.scope)

    def fingerprint(self) -> str:
        # A replaced configuration must never receive the previous device code.
        return hashlib.sha256(json.dumps(astuple(self)).encode()).hexdigest()


def load() -> Config | None:
    path = os.getenv("CINEMA_QUARK_CONFIG_FILE")
    if not path:
        return None
    try:
        source = Path(path)
        if not source.is_file():
            return None
        with source.open("rb") as stream:
            data = stream.read(16385)
        if len(data) > 16384:
            return None
        fields = _object(data)
        if not all(isinstance(value, str) for value in fields.values()):
            return None
        return Config(**fields)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        return None


async def _request(config: Config, endpoint: str, fields: dict, *, polling=False) -> dict:
    headers = {"Accept-Encoding": "identity", "Accept": "application/json"}
    if config.client_secret:
        # RFC 6749 §2.3.1 encodes each part as a form value before HTTP Basic.
        pair = f"{quote_plus(config.client_id)}:{quote_plus(config.client_secret)}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode("ascii")).decode("ascii")
    else:
        fields = {**fields, "client_id": config.client_id}
    try:
        async with asyncio.timeout(12), httpx2.AsyncClient(
            timeout=10, follow_redirects=False, trust_env=False, headers=headers,
        ) as client:
            async with client.stream("POST", endpoint, data=fields) as response:
                status = response.status_code
                if status == 429:
                    raise HTTPException(429, _LIMIT)
                if status in (401, 403):
                    raise HTTPException(422, _CONFIG)
                if (status not in (200, 400) or response.headers.get("content-encoding", "identity") != "identity"
                        or response.headers.get("content-type", "").partition(";")[0].strip().lower()
                        != "application/json"):
                    raise ValueError
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 65536:
                        raise ValueError
                    body.extend(chunk)
        result = _object(body)
        if "error" not in result:
            if status != 200:
                raise ValueError
            return result
        error = result["error"]
        if not isinstance(error, str) or not error:
            raise ValueError
        if polling and error in ("authorization_pending", "slow_down"):
            return {"error": error}
        if error in ("access_denied", "authorization_declined"):
            raise HTTPException(410, _DENIED)
        if error in ("expired_token", "expired_device_code", "invalid_grant"):
            raise HTTPException(410, _EXPIRED)
        if error == "slow_down":
            raise HTTPException(429, _LIMIT)
        if error in ("invalid_client", "invalid_request", "invalid_scope",
                     "unauthorized_client", "unsupported_grant_type"):
            raise HTTPException(422, _CONFIG)
        raise ValueError
    except (ValueError, RecursionError, OverflowError):
        raise HTTPException(502, _INVALID) from None
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError) as exc:
        if polling and isinstance(exc, httpx2.ConnectTimeout):
            raise
        raise HTTPException(502, "暂时无法连接夸克网盘授权服务，请稍后重试。") from None


def _verification(config: Config, data: dict, code: str, user_code: str) -> tuple[str, str]:
    """Only the parameter-free page is displayed. Encode the complete URL locally."""
    page = data.get("verification_uri")
    qr = data.get("verification_uri_complete", page)
    try:
        origin = _origin(config.verification_origin)
        if (not isinstance(page, str) or not isinstance(qr, str)
                or _origin(page) != origin or _origin(qr, complete=True) != origin):
            raise ValueError
        params = parse_qsl(urlsplit(qr).query, strict_parsing=True, keep_blank_values=True,
                           max_num_fields=16, errors="strict")
        if len({key.lower() for key, _ in params}) != len(params):
            raise ValueError
        for key, value in params:
            if (not re.fullmatch(r"[A-Za-z0-9._~-]+", key)
                    or not re.fullmatch(r"[A-Za-z0-9._~+=/-]+", value) or "//" in value
                    or (key.lower() == "user_code" and value != user_code)
                    or key.lower() in ("device_code", "client_secret", "sign_key", "access_token", "refresh_token")):
                raise ValueError
        public = [user_code, *urlsplit(page).path.split("/"), *urlsplit(qr).path.split("/"),
                  *(part for pair in params for part in pair)]
        if any(secret and secret in public for secret in (code, config.client_secret, config.sign_key)):
            raise ValueError
        return page, qr
    except ValueError:
        raise HTTPException(502, _INVALID) from None


async def start(config: Config) -> oauth.Challenge:
    data = await _request(config, config.device_endpoint, {"scope": config.scope})
    code = oauth._field(data, "device_code", oauth._TOKEN.pattern)
    user_code = oauth._field(data, "user_code", r"[A-Za-z0-9_-]{1,64}")
    page, qr = _verification(config, data, code, user_code)
    interval = oauth._seconds(data, "interval", 5)
    expires = min(600, oauth._seconds(data, "expires_in", 0))
    if interval >= expires:
        raise HTTPException(410, _EXPIRED)
    return oauth.Challenge("quark", oauth._image(qr), interval, expires, code,
                           verifier=config.fingerprint(), user_code=user_code, verification_uri=page)


def _tokens(config: Config, data: dict, previous: str = "") -> dict[str, str]:
    if not isinstance(data.get("token_type"), str) or data["token_type"].lower() != "bearer":
        raise HTTPException(502, _INVALID)
    if "expires_in" in data:
        oauth._seconds(data, "expires_in", 0)
    try:
        if "scope" in data and _scopes(data["scope"]) != _scopes(config.scope):
            raise ValueError
    except ValueError:
        raise HTTPException(422, _CONFIG) from None
    access = oauth._field(data, "access_token", oauth._TOKEN.pattern)
    refresh = previous if previous and "refresh_token" not in data else oauth._field(
        data, "refresh_token", oauth._TOKEN.pattern,
    )
    if access in (refresh, previous, config.client_secret, config.sign_key) or refresh in (
            config.client_secret, config.sign_key):
        raise HTTPException(502, _INVALID)
    return {"access_token": access, "refresh_token": refresh}


async def poll(config: Config, challenge: oauth.Challenge) -> str | dict[str, str]:
    if challenge.drive != "quark" or not secrets.compare_digest(challenge.verifier, config.fingerprint()):
        raise HTTPException(410, _EXPIRED)
    try:
        data = await _request(config, config.token_endpoint, {
            "grant_type": _GRANT, "device_code": challenge.code,
        }, polling=True)
    except httpx2.ConnectTimeout:
        challenge.interval = min(challenge.interval * 2, challenge.expires_in)
        return "waiting"
    if data.get("error") in ("authorization_pending", "slow_down"):
        if data["error"] == "slow_down":
            challenge.interval += 5
        return "waiting"
    result = _tokens(config, data)
    if challenge.code in result.values():
        raise HTTPException(502, _INVALID)
    return result


async def refresh(config: Config, refresh_token: str) -> dict[str, str]:
    if not isinstance(refresh_token, str) or not oauth._TOKEN.fullmatch(refresh_token):
        raise HTTPException(410, _EXPIRED)
    data = await _request(config, config.token_endpoint, {
        "grant_type": "refresh_token", "refresh_token": refresh_token,
    })
    return _tokens(config, data, refresh_token)
