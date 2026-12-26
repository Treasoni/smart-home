"""Initialize the private OpenList once, and reconcile broker-backed Baidu mounts."""
import asyncio
import json
import os
import re
import secrets
import sqlite3
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from . import setup_openlist as oplist
from .database import connect
from .setup_store import SetupStore, _write_new

_INITIALIZE = asyncio.Lock()
_MOUNT = asyncio.Lock()
_PROMPT = "内置 OpenList 已有管理员，请输入用户名和密码，仅用于本次连接"
_CONFLICT = "已有挂载与此次授权不匹配，未修改原存储"
_PENDING = "暂时无法确认挂载就绪，请稍后重新检查"
_DELAYS = (0, 0.25, 0.75, 1.5)
_BAIDU = {
    "root_folder_path": "/", "download_api": "official", "use_online_api": True,
    "api_url_address": "http://api:8000/internal/baidu/refresh",
}


def _record(database: Path) -> sqlite3.Row | None:
    with connect(database) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cinema_openlist'").fetchone():
            return None
        return db.execute("""SELECT credentials, confirmed FROM cinema_openlist
            JOIN cinema_admin USING(id) WHERE id=1""").fetchone()


def managed(store: SetupStore) -> bool:
    if not store.bundled or not store.claimed:
        return False
    row = _record(store.database)
    return bool(row and row["confirmed"])


def _reserve(store: SetupStore) -> sqlite3.Row:
    # A crash before the setup reply must not strand a newly created administrator.
    value = ["cinema_" + secrets.token_hex(4), secrets.token_urlsafe(32)]
    encrypted = store.box.encrypt(json.dumps(value).encode())
    with connect(store.database) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS cinema_openlist (
            id INTEGER PRIMARY KEY CHECK(id=1), credentials BLOB NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0)""")
        db.execute("INSERT OR IGNORE INTO cinema_openlist (id, credentials) VALUES (1, ?)", (encrypted,))
        return db.execute("SELECT credentials, confirmed FROM cinema_openlist WHERE id=1").fetchone()


def _decode(box: Fernet, row: sqlite3.Row) -> tuple[str, str]:
    try:
        pair = json.loads(box.decrypt(row["credentials"]))
        if (isinstance(pair, list) and len(pair) == 2 and re.fullmatch(r"cinema_[a-f0-9]{8}", pair[0])
                and re.fullmatch(r"[a-zA-Z0-9_-]{43}", pair[1])):
            return pair[0], pair[1]
    except (InvalidToken, ValueError, TypeError, RecursionError):
        pass
    raise HTTPException(503, "无法读取托管凭据，请核对数据库和配套密钥")


async def login(store: SetupStore, username: str = "", password: str = "") -> tuple[str, str, str]:
    if not store.bundled or not store.claimed:
        raise HTTPException(403, "请先在随附 OpenList 的影院完成管理员认领")
    async with _INITIALIZE:
        initialized = await oplist.initialized()
        if initialized and (username or password):
            if not username.strip() or not password.strip():
                raise HTTPException(428, _PROMPT)
            # A manually supplied password must never be promoted to managed storage.
            token = await oplist.login(username, password, initialize=False)
            return token, username, password

        row = _record(store.database)
        if not row:
            if initialized:
                raise HTTPException(428, _PROMPT)
            row = _reserve(store)
        user, secret = _decode(store.box, row)
        if not initialized:
            if row["confirmed"]:
                raise HTTPException(409, "托管的 OpenList 数据缺失，请先恢复原数据卷")
            await oplist.initialize_admin(user, secret)

        try:
            token = await oplist.authenticate(user, secret)
        except HTTPException as error:
            if error.status_code == 422:
                raise HTTPException(428, _PROMPT) from None
            raise
        if not row["confirmed"]:
            with connect(store.database) as db:
                db.execute("UPDATE cinema_openlist SET confirmed=1 WHERE id=1 AND credentials=?",
                           (row["credentials"],))
        return token, user, secret


def _valid_addition(value: dict) -> bool:
    return (isinstance(value, dict) and value.get("use_online_api") is True
            and all(value.get(k) == v for k, v in _BAIDU.items())
            and isinstance(value.get("refresh_token"), str)
            and bool(re.fullmatch(r"cinema_[A-Za-z0-9_-]{43}", value["refresh_token"])))


def _existing(rows: list[dict], path: str, handle: str) -> bool | None:
    """Absent, present but still starting, or ready. An unrelated mount is never adopted."""
    matches = [row for row in rows if row.get("mount_path") == path]
    if len(matches) > 1 or any(str(row.get("mount_path")).startswith(path + "/") for row in rows):
        raise HTTPException(409, _CONFLICT)
    if not matches:
        return None
    row = matches[0]
    try:
        settings = json.loads(row["addition"])
    except (KeyError, TypeError, ValueError, RecursionError):
        raise HTTPException(409, _CONFLICT) from None
    # OpenList may already have rotated the access token. The local handle remains stable.
    if (row.get("driver") != "BaiduNetdisk" or row.get("disabled") is not False
            or row.get("webdav_policy") != "native_proxy" or row.get("web_proxy") is not True
            or row.get("down_proxy_url") or not _valid_addition(settings)
            or settings["refresh_token"] != handle or settings.get("client_secret") or settings.get("client_id")):
        raise HTTPException(409, _CONFLICT)
    return row.get("status") == "work"


async def ensure_mount(token: str, path: str, addition: dict) -> None:
    if (not isinstance(path, str) or not re.fullmatch(r"/cinema-baidu-[0-9a-f]{10}", path)
            or not _valid_addition(addition)
            or set(addition) != set(_BAIDU) | {"refresh_token", "AccessToken"}
            or not isinstance(addition["AccessToken"], str)
            or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,8192}", addition["AccessToken"])):
        raise HTTPException(422, "百度挂载信息不完整，请重新连接")
    handle = addition["refresh_token"]
    async with _MOUNT:
        present = _existing(await oplist.check_access(token), path, handle)
        if present:
            return
        if present is None:
            try:
                await oplist._call("admin/storage/create", token, {
                    "mount_path": path, "driver": "BaiduNetdisk", "cache_expiration": 1,
                    "disable_index": True, "web_proxy": True, "webdav_policy": "native_proxy",
                    "addition": json.dumps(addition),
                }, failure=_PENDING)
            except HTTPException:
                # Even an initialization error can follow a committed OpenList insert.
                # Reconcile only with reads. Never repeat the write in this attempt.
                pass
        for delay in _DELAYS:
            if delay:
                await asyncio.sleep(delay)
            try:
                async with asyncio.timeout(3):
                    rows = await oplist._list(token, "storage")
            except TimeoutError:
                continue
            except HTTPException as error:
                if error.status_code == 502:
                    continue
                raise
            if _existing(rows, path, handle):
                return
        raise HTTPException(503, _PENDING)


def export() -> None:
    """Run only from the API container's trusted local console, never from an HTTP handler."""
    database = Path(os.getenv("SMART_HOME_DB", "data/smart-home.sqlite3"))
    root = Path(os.getenv("CINEMA_SETUP_DIR") or (str(database) + ".setup"))
    if (os.getenv("CINEMA_SETUP") != "1" or os.getenv("CINEMA_BUNDLED") != "1"
            or not database.is_file() or root.is_symlink()):
        raise SystemExit("当前部署未启用托管 OpenList。")
    try:
        # Avoid constructing SetupStore, which could rotate a pending pairing code.
        row = _record(database)
        if not row or not row["confirmed"]:
            raise SystemExit("没有已确认的托管管理员。")
        user, password = _decode(Fernet((root / "settings.key").read_bytes()), row)
        _write_new(root / "openlist-admin.txt", f"username={user}\npassword={password}\n".encode())
    except FileExistsError:
        raise SystemExit("导出文件已存在，未覆盖。") from None
    except (OSError, ValueError, sqlite3.Error, HTTPException):
        raise SystemExit("导出失败，请检查数据卷、设置密钥和目录权限。") from None


if __name__ == "__main__":
    if sys.argv[1:] != ["export"]:
        raise SystemExit("用法：python -m app.managed_openlist export")
    export()
