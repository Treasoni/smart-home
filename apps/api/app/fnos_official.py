"""Admin-only OAuth pairing with a private CLI workspace and a read-only Baidu browser."""
import asyncio
import json
import secrets
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import fnos_acquire, fnos_cli as cli, setup
from .database import connect

router = APIRouter(prefix="/fnos/official")
_TTL = 300
_ERROR = "飞牛授权工具未能完成操作。请检查影视墙的配套服务与临时存储。"
_INVALID = "授权请求已失效或已在其他页面更改，请重新开始"


class Edit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: int = Field(ge=0)


class Start(Edit):
    origin: str = Field(min_length=1, max_length=1024)
    allow_http: bool = False


class Ticket(Edit):
    ticket: str = Field(pattern=r"^[a-f0-9]{32}$")


class Finish(Ticket):
    skip_baidu: bool = False
    code: str = Field(min_length=1, max_length=2048, repr=False)


class Folders(Edit):
    path: str = Field(min_length=1, max_length=1024)
    page: int = Field(ge=1, le=10000)


def _session(request):
    if not setup._signed_in(request):
        raise HTTPException(401, "请重新登录管理页")
    return request.cookies[setup._cookie(request)]


class Official:
    """One connection per home, independent of media credentials and transfer revisions."""

    def __init__(self, store):
        self.store = store
        self.lock = asyncio.Lock()
        self.pending = {}
        with connect(store.database) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS fn_official (
                id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, profile BLOB)""")
            db.execute("INSERT OR IGNORE INTO fn_official VALUES(1,0,NULL)")

    def read(self):
        with connect(self.store.database) as db:
            revision, encrypted = db.execute("SELECT revision,profile FROM fn_official WHERE id=1").fetchone()
        try:
            return revision, json.loads(self.store.box.decrypt(encrypted)) if encrypted else None
        except (InvalidToken, ValueError):
            raise HTTPException(409, "无法读取官方连接，请核对设置密钥和数据库备份") from None

    def save(self, revision, profile, *, changed):
        blob = self.store.box.encrypt(json.dumps(profile).encode()) if profile else None
        with connect(self.store.database) as db:
            updated = db.execute("UPDATE fn_official SET profile=?,revision=revision+? WHERE id=1 AND revision=?",
                                 (blob, int(changed), revision))
            if updated.rowcount != 1:
                raise HTTPException(409, _INVALID)
        if changed:
            self.pending.clear()

    def status(self):
        revision, profile = self.read()
        live = fnos_acquire.live(self.store)
        return {"available": cli.available(), "revision": revision, "connected": bool(profile),
                "origin": profile["origin"] if profile else live.url if live else ""}

    def validate(self, request, edit, *, require_cli=True):
        _session(request)
        revision, profile = self.read()
        if edit.revision != revision:
            raise HTTPException(409, _INVALID)
        if require_cli and not cli.available():
            raise HTTPException(503, "请先部署飞牛官方 CLI 配套服务")
        return profile

    def issue(self, request, origin, files):
        owner = _session(request)
        for key, item in list(self.pending.items()):
            if item[0] == owner or item[1] <= time.monotonic():
                del self.pending[key]
        if len(self.pending) >= 8:
            raise HTTPException(429, "请稍后重新授权")
        ticket = secrets.token_hex(16)
        self.pending[ticket] = (owner, time.monotonic() + _TTL, origin, files)
        asyncio.get_running_loop().call_later(_TTL, self.pending.pop, ticket, None)
        return ticket

    def take(self, request, ticket):
        item = self.pending.get(ticket)
        if not item or item[0] != _session(request) or item[1] <= time.monotonic():
            raise HTTPException(409, _INVALID)
        del self.pending[ticket]
        return item[2], item[3]


@contextmanager
def _workspace(files=None):
    try:
        with tempfile.TemporaryDirectory(dir=cli.ROOT, prefix="oauth-") as tmp:
            directory = Path(tmp)
            if files:
                cli.restore(directory, files)
            yield directory
    except cli.ConnectionIssue as issue:
        raise HTTPException(422, str(issue)) from None
    except (cli.CliError, OSError, ValueError):
        raise HTTPException(422, _ERROR) from None


@router.get("")
async def status(request: Request):
    return request.app.state.official.status()


@router.post("/start")
async def start(request: Request, edit: Start):
    service = request.app.state.official
    async with service.lock:
        service.validate(request, edit)
        try:
            origin = cli.origin(edit.origin)
        except ValueError:
            raise HTTPException(422, "请填写飞牛系统的根地址。HTTP 仅支持局域网 IPv4 地址，例如 http://192.168.1.20:5666。请勿附带账号、参数或其他路径。") from None
        if origin.startswith("http://") and not edit.allow_http:
            raise HTTPException(422, "请确认这是可信局域网并同意使用明文 HTTP。")
        with _workspace() as directory:
            await cli.preflight(origin)
            _session(request)
            reply = await cli.run(directory, origin, "start")
            url = cli.authorization(reply, origin)
            ticket = service.issue(request, origin, cli.capture(directory))
        return {"ticket": ticket, "authorization_url": url, "expires_in": _TTL}


@router.post("/cancel")
async def cancel(request: Request, edit: Ticket):
    service = request.app.state.official
    async with service.lock:
        service.validate(request, edit, require_cli=False)
        service.take(request, edit.ticket)
        return {"ok": True}


@router.post("/disconnect")
async def disconnect(request: Request, edit: Edit):
    service = request.app.state.official
    async with service.lock:
        service.validate(request, edit, require_cli=False)
        service.save(edit.revision, None, changed=True)
        return service.status()


async def _baidu(directory, origin):
    try:
        status = await cli.run(directory, origin, "status")
        if status.get("authorized") is False:
            return {"state": "unavailable", "message": "请在飞牛的百度网盘应用内登录或重新授权"}
        if status.get("authorized") is not True:
            raise cli.CliError
    except cli.CliError:
        return {"state": "unknown", "message": "暂时无法确认百度授权，请检查网络、飞牛授权范围和百度应用代理权限"}
    result = {"state": "authorized", "message": "百度网盘应用已授权"}
    try:
        quota = await cli.run(directory, origin, "quota")
        for field in ("total", "used", "free"):
            value = quota.get(field)
            if type(value) is int and 0 <= value < 2**53:
                result[field] = value
    except cli.CliError:
        result["message"] = "百度网盘应用已授权，暂时无法读取容量"
    return result


def _folders(reply, parent, page):
    entries = reply.get("list")
    if not isinstance(entries, list) or len(entries) > cli.PAGE:
        raise cli.CliError
    folders = []
    prefix = parent.rstrip("/") + "/"
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get("isdir")) not in (int, bool) or entry["isdir"] not in (0, 1):
            raise cli.CliError
        if not entry["isdir"]:
            continue
        name = entry.get("server_filename")
        if not isinstance(name, str) or not name or "/" in name or entry.get("path") != prefix + name:
            raise cli.CliError
        folders.append({"name": name, "path": cli.folder_path(entry["path"])})
    return {"folders": folders, "more": len(entries) == cli.PAGE and page < 10000}


async def _inspect(request, edit):
    service = request.app.state.official
    async with service.lock:
        profile = service.validate(request, edit)
        pairing = isinstance(edit, Finish)
        if pairing:
            origin, files = service.take(request, edit.ticket)
        elif profile:
            origin, files = profile["origin"], profile["files"]
        else:
            raise HTTPException(409, "请先连接飞牛官方账号")
        with _workspace(files) as directory:
            if pairing:
                reply = await cli.run(directory, origin, "finish", code=edit.code.strip())
                if reply.get("token_persisted") is not True:
                    raise cli.ConnectionIssue("飞牛授权工具未能保存登录会话，请重新连接。")
                _session(request)
                # Commit a successful exchange before probing optional Baidu capabilities.
                files = cli.capture(directory, pending=False)
                if not any(name.startswith("profiles/") for name in files):
                    raise cli.ConnectionIssue("授权后未找到飞牛会话，请检查影视墙的临时存储。")
                service.save(edit.revision, {"origin": origin, "files": files}, changed=True)
            try:
                if isinstance(edit, Folders):
                    path = cli.folder_path(edit.path)
                    listing = await cli.run(directory, origin, "folders", path=path, page=edit.page)
                    data = _folders(listing, path, edit.page)
                elif pairing and edit.skip_baidu:
                    data = {}
                else:
                    data = {"baidu": await _baidu(directory, origin)}
            finally:
                # Even a failed lookup can rotate tokens. Do not replace a good
                # connection with a failed pairing or ignore a concurrent removal.
                updated = cli.capture(directory, pending=False)
                if updated != files:
                    service.save(edit.revision + int(pairing), {"origin": origin, "files": updated}, changed=False)
            _session(request)
            if isinstance(edit, Folders):
                return data
            return {**service.status(), **data}


@router.post("/finish")
async def finish(request: Request, edit: Finish):
    return await _inspect(request, edit)


@router.post("/check")
async def check(request: Request, edit: Edit):
    return await _inspect(request, edit)


@router.post("/folders")
async def folders(request: Request, edit: Folders):
    return await _inspect(request, edit)
