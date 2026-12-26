"""Publisher's Baidu device grant service. Run separately, in one event loop."""
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
from collections import Counter, OrderedDict, deque
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from time import monotonic

from cryptography.fernet import Fernet, InvalidToken
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from . import cloud_oauth as oauth

_MAX_BODY = 16384
_ID = re.compile(r"[A-Za-z0-9_-]{43}")
_MESSAGES = {
    408: "授权请求超时，请重新发送。",
    410: "授权已失效或取消，请重新扫码。",
    413: "授权请求过大。",
    415: "请使用 JSON 请求。",
    422: "请核对授权参数、百度应用配置与网盘权限。",
    429: "授权请求过多，请稍后重试。",
    502: "暂时无法完成百度网盘授权，请稍后重试。",
    503: "百度网盘授权服务尚未配置。",
}


def _setting(name: str) -> str:
    path = os.getenv(name + "_FILE")
    value = os.getenv(name, "")
    if path:
        if value:
            raise ValueError
        with open(path, "rb") as source:
            value = source.read(513).decode("ascii")
        if len(value) > 512:
            raise ValueError
    return value.strip()


@dataclass(frozen=True, repr=False)
class _Config:
    key: str
    secret: str
    box: Fernet


def _config() -> _Config | None:
    try:
        key, secret = _setting("BAIDU_CLIENT_ID"), _setting("BAIDU_CLIENT_SECRET")
        box_key = _setting("BAIDU_GRANT_KEY")
        if (not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", v) for v in (key, secret))
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}=", box_key)):
            return None
        return _Config(key, secret, Fernet(box_key.encode("ascii")))
    except (OSError, ValueError):
        return None


class _Quota:
    """Sliding one-minute limits. The global limit bounds both data structures."""
    def __init__(self, per_host: int, total: int):
        self.per_host, self.total = per_host, total
        self.calls = deque()
        self.hosts = Counter()

    def check(self, host: str):
        now = monotonic()
        while self.calls and self.calls[0][0] <= now:
            _, old = self.calls.popleft()
            self.hosts[old] -= 1
            if not self.hosts[old]:
                del self.hosts[old]
        if len(self.calls) >= self.total or self.hosts[host] >= self.per_host:
            raise HTTPException(429)
        self.calls.append((now + 60, host))
        self.hosts[host] += 1


@dataclass(repr=False)
class _Session:
    proof_hash: str
    challenge: oauth.Challenge
    expires: float
    next_poll: float
    timer: asyncio.TimerHandle
    busy: bool = False


class _Broker:
    def __init__(self):
        self.config = _config()
        self.sessions: dict[str, _Session] = {}
        self.quotas = {
            "start": _Quota(10, 120), "poll": _Quota(180, 2400),
            "cancel": _Quota(30, 300), "refresh": _Quota(30, 300),
        }
        self.active = 0
        self.refreshing: set[bytes] = set()
        self.spent: OrderedDict[bytes, None] = OrderedDict()

    @contextmanager
    def slot(self):
        if self.active >= 32:
            raise HTTPException(429)
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1

    def discard(self, sid: str):
        item = self.sessions.pop(sid, None)
        if item:
            item.timer.cancel()

    def lookup(self, sid: str, proof_hash: str) -> _Session:
        item = self.sessions.get(sid)
        if (not item or item.expires <= monotonic()
                or not secrets.compare_digest(proof_hash, item.proof_hash)):
            raise HTTPException(410)
        return item


@asynccontextmanager
async def _lifespan(app: FastAPI):
    broker = app.state.broker = _Broker()
    try:
        yield
    finally:
        for sid in list(broker.sessions):
            broker.discard(sid)


app = FastAPI(lifespan=_lifespan, openapi_url=None, redirect_slashes=False)


def _response(body: dict, code=200):
    return JSONResponse(body, status_code=code, headers={"Cache-Control": "private, no-store"})


@app.exception_handler(HTTPException)
async def _failure(request: Request, exc: HTTPException):
    # Never serialize the provider's body, credentials, request fields or exceptions.
    code = exc.status_code if exc.status_code in _MESSAGES else 502
    return _response({"detail": _MESSAGES[code]}, code)


def _unique(pairs):
    fields = dict(pairs)
    if len(pairs) != len(fields):
        raise ValueError
    return fields


async def _body(request: Request, action: str) -> tuple[_Broker, str, str]:
    broker = request.app.state.broker
    if not broker.config:
        raise HTTPException(503)
    broker.quotas[action].check(request.client.host if request.client else "")
    headers = request.headers
    if (headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json"
            or headers.get("content-encoding", "identity") != "identity"):
        raise HTTPException(415)
    length = headers.get("content-length", "0")
    if not re.fullmatch(r"[0-9]{1,5}", length) or int(length) > _MAX_BODY:
        raise HTTPException(413)
    data = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(data) + len(chunk) > _MAX_BODY:
                    raise HTTPException(413)
                data.extend(chunk)
        body = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (ClientDisconnect, TimeoutError):
        raise HTTPException(408) from None
    except (ValueError, RecursionError):
        raise HTTPException(422) from None
    fields = {"proof"} if action == "start" else {"proof", "grant" if action == "refresh" else "id"}
    if (request.scope["query_string"] or not isinstance(body, dict) or body.keys() != fields
            or not all(isinstance(value, str) for value in body.values())
            or not _ID.fullmatch(body["proof"]) or ("id" in body and not _ID.fullmatch(body["id"]))):
        raise HTTPException(422)
    proof_hash = hashlib.sha256(body["proof"].encode("ascii")).hexdigest()
    return broker, proof_hash, body.get("id", body.get("grant", ""))


@app.get("/health")
async def health(request: Request):
    if not request.app.state.broker.config:
        raise HTTPException(503)
    return _response({"status": "ok"})


@app.post("/v1/baidu/start")
async def start(request: Request):
    broker, proof_hash, _ = await _body(request, "start")
    config = broker.config
    if len(broker.sessions) + broker.active >= 256:
        raise HTTPException(429)
    with broker.slot():
        challenge = await oauth.start("baidu", config.key, config.secret)
    if challenge.user_code in (challenge.code, config.secret):
        raise HTTPException(502)
    sid = secrets.token_urlsafe(32)
    now = monotonic()
    timer = asyncio.get_running_loop().call_later(challenge.expires_in, broker.discard, sid)
    broker.sessions[sid] = _Session(proof_hash, challenge, now + challenge.expires_in,
                                    now + challenge.interval, timer)
    return _response({"id": sid, "user_code": challenge.user_code,
                      "interval": challenge.interval, "expires_in": challenge.expires_in})


@app.post("/v1/baidu/cancel")
async def cancel(request: Request):
    broker, proof_hash, sid = await _body(request, "cancel")
    broker.lookup(sid, proof_hash)
    broker.discard(sid)
    return _response({"status": "cancelled"})


def _seal(config: _Config, proof_hash: str, access: str, refresh: str) -> dict[str, str]:
    if access in (config.secret, refresh):
        raise HTTPException(502)
    payload = json.dumps(["baidu-v1", config.key, proof_hash, refresh]).encode()
    return {"access_token": access, "grant": config.box.encrypt(payload).decode("ascii")}


@app.post("/v1/baidu/poll")
async def poll(request: Request):
    broker, proof_hash, sid = await _body(request, "poll")
    item = broker.lookup(sid, proof_hash)
    challenge = item.challenge
    if item.busy or monotonic() < item.next_poll:
        return _response({"status": "waiting", "interval": challenge.interval})
    with broker.slot():
        item.busy = True
        try:
            answer = await oauth.poll(challenge)
            # Cancellation and expiry must win even if the exchange just succeeded.
            broker.lookup(sid, proof_hash)
            if isinstance(answer, str):
                return _response({"status": answer, "interval": challenge.interval})
            broker.discard(sid)
            if answer["AccessToken"] == challenge.code:
                raise HTTPException(502)
            tokens = _seal(broker.config, proof_hash, answer["AccessToken"], answer["refresh_token"])
            return _response({"status": "ready", **tokens})
        except HTTPException as exc:
            if exc.status_code in (410, 422):
                broker.discard(sid)
            raise
        finally:
            item.busy = False
            item.next_poll = monotonic() + challenge.interval


def _unseal(config: _Config, proof_hash: str, grant: str) -> str:
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]{96,12286}={0,2}", grant):
            raise ValueError
        fields = json.loads(config.box.decrypt(grant.encode("ascii")))
        if (not isinstance(fields, list) or len(fields) != 4 or fields[:2] != ["baidu-v1", config.key]
                or not secrets.compare_digest(fields[2], proof_hash) or not oauth._TOKEN.fullmatch(fields[3])):
            raise ValueError
        return fields[3]
    except (InvalidToken, TypeError, ValueError, RecursionError):
        raise HTTPException(410) from None


@app.post("/v1/baidu/refresh")
async def refresh(request: Request):
    broker, proof_hash, grant = await _body(request, "refresh")
    config = broker.config
    token = _unseal(config, proof_hash, grant)
    # Identify the authenticated envelope independently of Base64 padding. The
    # next envelope is distinct even if the provider returns the same token.
    fingerprint = hashlib.sha256(base64.urlsafe_b64decode(grant)).digest()
    if fingerprint in broker.refreshing:
        raise HTTPException(429)
    if fingerprint in broker.spent:
        raise HTTPException(410)
    with broker.slot():
        broker.refreshing.add(fingerprint)
        try:
            payload = await oauth._request(oauth._TOKEN_BAIDU, {
                "grant_type": "refresh_token", "client_id": config.key,
                "client_secret": config.secret, "refresh_token": token,
            })
            if payload.get("error") in ("invalid_grant", "expired_token", "access_denied", "invalid_request"):
                raise HTTPException(410)
            if payload.get("error") == "slow_down":
                raise HTTPException(429)
            if payload.get("error"):
                raise HTTPException(422)
            if "scope" in payload and (not isinstance(payload["scope"], str)
                                       or "netdisk" not in re.split(r"[, ]+", payload["scope"])):
                raise HTTPException(422)
            access = oauth._field(payload, "access_token", oauth._TOKEN.pattern)
            renewed = oauth._field(payload, "refresh_token", oauth._TOKEN.pattern)
            if access == token:
                raise HTTPException(502)
            result = _seal(config, proof_hash, access, renewed)
            # Across restarts, revocation relies on the provider's token rotation.
            broker.spent[fingerprint] = None
            if len(broker.spent) > 4096:
                broker.spent.popitem(last=False)
            return _response(result)
        finally:
            broker.refreshing.discard(fingerprint)
