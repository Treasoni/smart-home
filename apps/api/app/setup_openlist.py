"""Provision new storage in the private, bundled OpenList only."""
import asyncio
import json
import secrets

import httpx2
from fastapi import HTTPException

from .transfer_types import Drive
from .webdav import _parts

SERVER = "http://openlist:5244"
DAV = SERVER + "/dav"
DRIVERS = {"115": ("115 Open", "115 Cloud"), "quark": ("Quark", "QuarkOpen", "QuarkTV"),
           "baidu": ("BaiduNetdisk",)}
_FAILED = "无法连接内置 OpenList，请检查服务和管理权限"
_LOGIN = "请核对内置 OpenList 的管理员账号和密码。已启用两步验证时，改用专用 WebDAV 账号"


async def _call(path: str, token="", body=None, *, failure=_FAILED):
    try:
        async with asyncio.timeout(24), httpx2.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=20,
        ) as client:
            headers = {"Accept-Encoding": "identity"}
            if token:
                headers["Authorization"] = token
            async with client.stream("GET" if body is None else "POST", SERVER + "/api/" + path,
                                     json=body, headers=headers) as response:
                if response.status_code != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                    raise ValueError()
                raw = bytearray()
                async for part in response.aiter_bytes():
                    if len(raw) + len(part) > 2 * 1024 * 1024:
                        raise ValueError()
                    raw.extend(part)
        result = json.loads(raw)
        if not isinstance(result, dict) or result.get("code") != 200:
            raise HTTPException(422, failure)
        return result.get("data")
    except (OSError, httpx2.HTTPError, ValueError, RecursionError):
        raise HTTPException(502, _FAILED) from None


async def initialized() -> bool:
    status = await _call("public/init_status")
    if not isinstance(status, dict) or type(status.get("initialized")) is not bool:
        raise HTTPException(502, _FAILED)
    return status["initialized"]


async def login(username: str, password: str, *, initialize: bool) -> str:
    if (not username.strip() or not password.strip() or ":" in username
            or not (username + password).isprintable()):
        raise HTTPException(422, _LOGIN)
    if not await initialized():
        if not initialize:
            raise HTTPException(422, "请先打开内置 OpenList，创建管理员并添加网盘")
        await initialize_admin(username, password)
    return await authenticate(username, password)


async def initialize_admin(username: str, password: str):
    if not 12 <= len(password) <= 128:
        raise HTTPException(422, "首次使用，请为 OpenList 设置 12 至 128 位独立密码")
    await _call("public/init/setup", body={"username": username, "password": password},
                failure="初始化失败，若已设置请使用原管理员密码")


async def authenticate(username: str, password: str) -> str:
    login_data = {"username": username, "password": password}
    data = await _call("auth/login", body=login_data, failure=_LOGIN)
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token or not token.isascii() or not token.isprintable():
        raise HTTPException(422, _LOGIN)
    return token


async def _list(token, resource):
    data = await _call(f"admin/{resource}/list?page=1&per_page=500", token, failure=_LOGIN)
    if not isinstance(data, dict):
        raise HTTPException(502, _FAILED)
    rows = data.get("content") or []
    if (not isinstance(rows, list) or data.get("total") != len(rows)
            or not all(isinstance(row, dict) for row in rows)):
        raise HTTPException(422, "无法核对全部权限，请改用专用 WebDAV 账号")
    return rows


def _bounded(path):
    try:
        return path != "/" and path == "/" + "/".join(_parts(path, absolute=True))
    except ValueError:
        return False


async def check_access(token: str) -> list[dict]:
    users = await _list(token, "user")
    # Do not expose a new mount to guests or any existing general reader rooted at /.
    if not users or not all(
        type(row.get("role")) is int and type(row.get("disabled")) is bool
        and (row["role"] == 2 or row["disabled"] or (row["role"] == 0 and _bounded(row.get("base_path"))))
        for row in users
    ):
        raise HTTPException(422, "请先在 OpenList 禁用访客，并把普通账号的根目录限定到各自的文件夹")
    storages = await _list(token, "storage")
    if any(not _bounded(row.get("mount_path")) for row in storages):
        raise HTTPException(422, "已有存储占用 OpenList 根目录，请使用已有的 WebDAV 只读账号")
    return storages


async def mounts(token: str, drive: Drive) -> tuple[str, ...]:
    found = []
    for row in await _list(token, "storage"):
        if (row.get("driver") not in DRIVERS[drive] or row.get("disabled") or row.get("status") != "work"
                or row.get("webdav_policy") != "native_proxy"):
            continue
        path = row.get("mount_path")
        if _bounded(path):
            found.append(path)
    if not found:
        raise HTTPException(422, "未找到可用挂载。请先在 OpenList 添加该网盘，确认已启用且 WebDAV 策略为本机代理")
    return tuple(found)


async def mount(token: str, drive: Drive, addition: dict) -> str:
    if drive not in ("115", "baidu"):
        raise HTTPException(422, "此网盘请使用已有挂载")
    await check_access(token)
    path = f"/cinema-{drive}-{secrets.token_hex(5)}"
    await _call("admin/storage/create", token, {
        "mount_path": path, "driver": DRIVERS[drive][0],
        "cache_expiration": 1, "disable_index": True, "web_proxy": True, "webdav_policy": "native_proxy",
        "addition": json.dumps(addition),
    }, failure="已授权，但挂载未就绪。请在内置 OpenList 检查该网盘，再用已有挂载连接")
    return path


async def reader(token: str, path: str) -> tuple[str, str]:
    if not _bounded(path):
        raise HTTPException(422, "请先选定网盘内的文件夹")
    user = "cinema_" + secrets.token_hex(8)
    password = secrets.token_urlsafe(32)
    # OpenList v4: role 0 = ordinary user, bit 8 = read WebDAV, no write or share permission.
    await _call("admin/user/create", token, {
        "username": user, "password": password, "role": 0, "base_path": path, "permission": 1 << 8,
    }, failure="无法创建只读账号，请检查 OpenList 权限")
    return user, password
