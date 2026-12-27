"""NAS side of the opt-in Baidu device flow. Only the publisher chooses the broker."""
import asyncio
import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx2
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from . import cloud_oauth, managed_openlist
from .database import connect
from .setup_store import SetupStore

router = APIRouter(include_in_schema=False)
_UNAVAILABLE = "暂时无法连接百度授权服务，请稍后重试，或使用已有挂载"
_DISABLED = "此安装未启用百度统一授权，请使用已有挂载或自己的应用"
_ERRORS = {
    410: "百度授权已过期或取消，请重新扫码",
    422: "百度未授予网盘访问权限，请确认授权或联系安装包提供方",
    429: "授权请求过多，请稍后再试",
    503: _UNAVAILABLE,
}


def _origin(value: str) -> str:
    if value == "http://baidu-broker:8000":
        return value
    label = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    if len(value) > 270 or not re.fullmatch(rf"https://{label}(?:\.{label})+(?::[1-9][0-9]{{0,4}})?/?", value):
        return ""
    try:
        urlsplit(value).port
    except ValueError:
        return ""
    return value.rstrip("/").lower()


@dataclass(repr=False)
class Session:
    id: str
    proof: str
    user_code: str
    image: str
    interval: int
    expires_in: int


def _tokens(data: dict) -> dict[str, str]:
    return {
        "access_token": cloud_oauth._field(data, "access_token", cloud_oauth._TOKEN.pattern),
        "grant": cloud_oauth._field(data, "grant", r"[A-Za-z0-9_-]{96,12286}={0,2}"),
    }


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("ascii")).digest()


class BaiduConnect:
    def __init__(self, store: SetupStore):
        self.store = store
        self.origin = _origin(os.getenv("CINEMA_BAIDU_BROKER", "")) if store.bundled else ""
        self.refresh_lock = asyncio.Lock()
        if self.origin:
            with connect(store.database) as db:
                db.execute("""CREATE TABLE IF NOT EXISTS cinema_baidu (
                    id INTEGER PRIMARY KEY, origin BLOB NOT NULL, handle BLOB UNIQUE NOT NULL,
                    connection BLOB NOT NULL)""")

    def status(self):
        available = bool(self.origin and self.store.claimed)
        return {
            "available": available, "host": urlsplit(self.origin).netloc,
            "resumable": available and self._row() is not None,
            "managed": managed_openlist.managed(self.store),
        }

    def require(self):
        if not self.origin or not self.store.claimed:
            raise HTTPException(422, _DISABLED)

    async def _post(self, action: str, **body: str) -> dict:
        self.require()
        try:
            async with asyncio.timeout(18), httpx2.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=16, headers={"Accept-Encoding": "identity"},
            ) as client:
                async with client.stream("POST", f"{self.origin}/v1/baidu/{action}", json=body) as response:
                    code = response.status_code
                    if code in _ERRORS:
                        raise HTTPException(code, _ERRORS[code])
                    if code != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                        raise ValueError
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(raw) + len(chunk) > 32768:
                            raise ValueError
                        raw.extend(chunk)
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, RecursionError, OSError, httpx2.HTTPError, httpx2.InvalidURL):
            raise HTTPException(502, _UNAVAILABLE) from None

    async def start(self) -> Session:
        proof = secrets.token_urlsafe(32)
        data = await self._post("start", proof=proof)
        sid = cloud_oauth._field(data, "id", r"[A-Za-z0-9_-]{43}")
        code = cloud_oauth._field(data, "user_code", r"[A-Za-z0-9_-]{1,64}")
        interval = cloud_oauth._seconds(data, "interval", 0)
        expires = min(600, cloud_oauth._seconds(data, "expires_in", 0))
        if interval >= expires:
            raise HTTPException(410, _ERRORS[410])
        image = cloud_oauth._image(f"https://openapi.baidu.com/device?code={code}&display=mobile")
        return Session(sid, proof, code, image, interval, expires)

    async def cancel(self, session: Session):
        # The local draft has already been invalidated. The broker also expires orphaned grants.
        try:
            async with asyncio.timeout(2):
                await self._post("cancel", id=session.id, proof=session.proof)
        except (TimeoutError, HTTPException):
            pass

    async def poll(self, session: Session) -> str | dict:
        data = await self._post("poll", id=session.id, proof=session.proof)
        status = data.get("status")
        if status in ("waiting", "scanned"):
            session.interval = min(600, cloud_oauth._seconds(data, "interval", session.interval))
            return status
        if status != "ready":
            raise HTTPException(502, _UNAVAILABLE)
        return _tokens(data)

    def _row(self, handle: str = ""):
        self.require()
        with connect(self.store.database) as db:
            return db.execute("""SELECT connection FROM cinema_baidu
                WHERE origin=? AND (? IS NULL OR handle=?) ORDER BY id DESC LIMIT 1""",
                (_digest(self.origin), _digest(handle) if handle else None, _digest(handle))).fetchone()

    def _load(self, handle: str = "") -> dict:
        row = self._row(handle)
        if row:
            try:
                entry = json.loads(self.store.box.decrypt(row["connection"]))
                if entry["origin"] == self.origin and (not handle or secrets.compare_digest(entry["handle"], handle)):
                    return entry
            except (InvalidToken, ValueError, TypeError, KeyError, RecursionError):
                raise HTTPException(503, "请核对影院数据库和配套密钥") from None
        raise HTTPException(410, _ERRORS[410])

    def _save(self, entry: dict):
        # Refresh must not make an older account the most recently connected one.
        with connect(self.store.database) as db:
            db.execute("""INSERT INTO cinema_baidu(origin,handle,connection) VALUES (?,?,?)
                ON CONFLICT(handle) DO UPDATE SET connection=excluded.connection""",
                (_digest(self.origin), _digest(entry["handle"]), self.store.box.encrypt(json.dumps(entry).encode())))

    async def provision(self, admin: str, session: Session | None = None, tokens: dict | None = None) -> str:
        self.require()
        if session:
            entry = {**_tokens(tokens or {}), "origin": self.origin, "proof": session.proof,
                     "handle": "cinema_" + secrets.token_urlsafe(32), "path": "/cinema-baidu-" + secrets.token_hex(5)}
            # Persist before OpenList's first request. Its driver may call back during creation.
            self._save(entry)
        else:
            entry = self._load()
        await managed_openlist.ensure_mount(admin, entry["path"], {
            "root_folder_path": "/", "AccessToken": entry["access_token"], "refresh_token": entry["handle"],
            "download_api": "official", "use_online_api": True,
            "api_url_address": "http://api:8000/internal/baidu/refresh",
        })
        return entry["path"]

    async def refresh(self, handle: str) -> str:
        # Independent from settings and mount locks, including when called during WebDAV validation.
        current = self._load(handle)
        async with self.refresh_lock:
            entry = self._load(handle)
            if entry["grant"] == current["grant"]:
                data = await self._post("refresh", grant=entry["grant"], proof=entry["proof"])
                entry.update(_tokens(data))
                self._save(entry)
            return entry["access_token"]


@router.get("/internal/baidu/refresh")
async def refresh(request: Request):
    # OpenList v4's online refresh contract puts a token in the query string. Only a
    # NAS-local opaque handle ever appears there. This endpoint is blocked by both gateways.
    params = request.query_params
    handle = params.get("refresh_ui", "")
    if (request.headers.get("host") != "api:8000" or "origin" in request.headers
            or any(k.startswith(("forwarded", "x-forwarded-")) for k in request.headers)
            or len(params.multi_items()) != 3 or params.get("server_use") != "true"
            or params.get("driver_txt") != "baiduyun_go" or not re.fullmatch(r"cinema_[A-Za-z0-9_-]{43}", handle)):
        raise HTTPException(404)
    try:
        token = await request.app.state.baidu.refresh(handle)
    except HTTPException:
        raise HTTPException(403, "无法刷新网盘授权") from None
    return JSONResponse({"access_token": token, "refresh_token": handle, "text": ""},
                        headers={"Cache-Control": "no-store"})
