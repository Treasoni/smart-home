"""Initialize the private OpenList once and reconcile its managed cloud mounts."""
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
_QUARK = {
    "root_folder_id": "0", "order_by": "none", "order_direction": "asc", "use_online_api": True,
    "api_url_address": "http://api:8000/internal/quark/refresh",
}
_QUARK_LOCAL = {
    "root_folder_id": "0", "order_by": "none", "order_direction": "asc",
    "use_transcoding_address": False, "only_list_video_file": False, "AdditionVersion": 2,
}
_DRIVERS = {"115": "115 Open", "quark": "QuarkOpen", "quark-local": "Quark", "baidu": "BaiduNetdisk"}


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


def _marker(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"cinema_[A-Za-z0-9_-]{43}", value))


def _token(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,8192}", value))


def _valid_baidu(value: dict) -> bool:
    return (isinstance(value, dict) and value.get("use_online_api") is True
            and all(value.get(k) == v for k, v in _BAIDU.items())
            and _marker(value.get("refresh_token")))


def _valid_drive(drive: str, remark: str, value: dict, *, stored: bool) -> bool:
    if (not isinstance(value, dict) or not _token(value.get("access_token"))
            or remark in (value["access_token"], value.get("refresh_token"))):
        return False
    if drive == "115":
        keys = {"root_folder_id", "access_token", "refresh_token", "limit_rate", "page_size"}
        if stored:
            # OpenList serializes both optional sort fields when persisting rotated tokens.
            keys.update(("order_by", "order_direction"))
        return (value.keys() <= keys and value.get("root_folder_id") == "0"
                and _token(value.get("refresh_token"))
                and type(value.get("limit_rate")) in (int, float) and value["limit_rate"] == 1
                and type(value.get("page_size")) is int and value["page_size"] == 200)
    return (drive == "quark" and set(value) == set(_QUARK) | {"access_token", "refresh_token", "app_id", "sign_key"}
            and value["use_online_api"] is True and all(value[k] == v for k, v in _QUARK.items())
            and _marker(value["refresh_token"])
            and all(isinstance(value[k], str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value[k])
                    for k in ("app_id", "sign_key")))


def _quark_fields(cookie: str) -> dict[str, str]:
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


def quark_uid(cookie: str) -> str:
    return _quark_fields(cookie)["__uid"]


def _local_session_changed(settings: dict, addition: dict | None, expected_uid: str | None,
                           confirming: bool) -> bool:
    if (not isinstance(settings, dict) or settings.keys() != _QUARK_LOCAL.keys() | {"cookie"}
            or any(type(settings[k]) is not type(v) or settings[k] != v for k, v in _QUARK_LOCAL.items())):
        raise HTTPException(409, _CONFLICT)
    try:
        current = _quark_fields(settings["cookie"])
    except HTTPException:
        raise HTTPException(409, _CONFLICT) from None
    if ((expected_uid is not None and current["__uid"] != expected_uid)
            or not (current.get("__pus") or current.get("__puus"))):
        raise HTTPException(409, _CONFLICT)
    if addition is None:
        return False
    fresh = _quark_fields(addition["cookie"])
    # OpenList can rotate __puus during initialization. Compare it before a new login
    # when the account has no stable __pus, so a renewed session is still installed.
    if confirming or fresh.get("__pus"):
        current.pop("__puus", None)
        fresh.pop("__puus", None)
    return current != fresh


def _existing(rows: list[dict], drive: str, path: str, remark: str, addition: dict | None,
              expected_uid: str | None, *, confirming: bool = False) -> tuple[dict | None, bool]:
    """Return the verified mount and whether it needs a new local login."""
    matches = [row for row in rows if row.get("mount_path") == path]
    if len(matches) > 1 or any(str(row.get("mount_path")).startswith(path + "/") for row in rows):
        raise HTTPException(409, _CONFLICT)
    if remark and any(row.get("remark") == remark and row.get("mount_path") != path for row in rows):
        raise HTTPException(409, _CONFLICT)
    if drive == "quark-local" and any(str(r.get("mount_path")).startswith(path + ".balance") for r in rows):
        raise HTTPException(409, _CONFLICT)
    if not matches:
        return None, False
    row = matches[0]
    try:
        settings = json.loads(row["addition"])
    except (KeyError, TypeError, ValueError, RecursionError):
        raise HTTPException(409, _CONFLICT) from None
    if (row.get("driver") != _DRIVERS[drive] or row.get("disabled") is not False
            or row.get("webdav_policy") != "native_proxy" or row.get("web_proxy") is not True
            or row.get("down_proxy_url")):
        raise HTTPException(409, _CONFLICT)
    if drive == "quark-local":
        if (row.get("remark") != remark or row.get("disable_index") is not True
                or row.get("disable_proxy_sign", False) is not False):
            raise HTTPException(409, _CONFLICT)
        return row, _local_session_changed(settings, addition, expected_uid, confirming)
    # 115 rotates both tokens locally. Baidu and QuarkOpen keep a stable local refresh handle.
    if drive == "baidu":
        if (addition is None or not _valid_baidu(settings) or settings["refresh_token"] != addition["refresh_token"]
                or settings.get("client_secret") or settings.get("client_id")):
            raise HTTPException(409, _CONFLICT)
    elif (row.get("remark") != remark or row.get("disable_index") is not True
          or not _valid_drive(drive, remark, settings, stored=True)):
        raise HTTPException(409, _CONFLICT)
    elif drive == "quark" and addition is not None and any(
        settings[k] != addition[k] for k in ("refresh_token", "app_id", "sign_key")
    ):
        raise HTTPException(409, _CONFLICT)
    return row, False


async def ensure_mount(token: str, path: str, addition: dict) -> None:
    if (not isinstance(path, str) or not re.fullmatch(r"/cinema-baidu-[0-9a-f]{10}", path)
            or not _valid_baidu(addition)
            or set(addition) != set(_BAIDU) | {"refresh_token", "AccessToken"}
            or not _token(addition["AccessToken"])):
        raise HTTPException(422, "百度挂载信息不完整，请重新连接")
    await _ensure(token, "baidu", path, "", addition.copy())


async def ensure_drive_mount(token: str, drive: str, path: str, remark: str, addition: dict | None = None,
                             *, allow_create: bool = True) -> None:
    """Never recreate a confirmed mount when allow_create is false or the grant is absent."""
    if (drive not in ("115", "quark") or not isinstance(path, str) or type(allow_create) is not bool
            or not re.fullmatch(rf"/cinema-{drive}-[0-9a-f]{{10}}", path) or not _marker(remark)
            or (addition is not None and not _valid_drive(drive, remark, addition, stored=False))):
        raise HTTPException(422, "网盘挂载信息不完整，请重新连接")
    await _ensure(token, drive, path, remark, addition.copy() if addition is not None else None, allow_create)


async def ensure_local_quark(token: str, path: str, remark: str, cookie: str | None, *,
                             allow_create: bool, expected_uid: str | None = None) -> None:
    """Only an explicit new login can change credentials. Resume is always read-only."""
    if (not isinstance(path, str) or not re.fullmatch(r"/cinema-quark-local-[0-9a-f]{10}", path)
            or not _marker(remark) or type(allow_create) is not bool):
        raise HTTPException(422, "夸克挂载信息不完整，请重新连接")
    addition = None
    if cookie is not None:
        fields = _quark_fields(cookie)
        if not (fields.get("__pus") or fields.get("__puus")):
            raise HTTPException(422, "夸克登录信息不完整，请重新扫码")
        uid = fields["__uid"]
        if expected_uid is not None and expected_uid != uid:
            raise HTTPException(409, _CONFLICT)
        expected_uid = uid
        addition = {**_QUARK_LOCAL, "cookie": cookie}
    await _ensure(token, "quark-local", path, remark, addition, allow_create, expected_uid)


async def _ensure(token: str, drive: str, path: str, remark: str, addition: dict | None,
                  allow_create: bool = True, expected_uid: str | None = None) -> None:
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
        raise HTTPException(422, "请重新登录内置 OpenList")
    async with _MOUNT:
        rows = await oplist.check_access(token)
        present, changed = _existing(rows, drive, path, remark, addition, expected_uid)
        if present and not changed and present.get("status") == "work":
            return
        update = {}
        if present is None or changed:
            if addition is None or (present is None and not allow_create):
                raise HTTPException(410, "未找到原挂载，请重新扫码连接网盘")
            if present:
                storage_id = present.get("id")
                if (type(storage_id) is not int or storage_id <= 0
                        or sum(r.get("id") == storage_id for r in rows) != 1):
                    raise HTTPException(409, _CONFLICT)
                # OpenList updates the full storage record by ID, not just the addition.
                update = {key: present[key] for key in (
                    "id", "order", "custom_cache_policies", "enable_sign", "seed_policy",
                    "order_by", "order_direction", "extract_folder", "proxy_range",
                ) if key in present}
            try:
                await oplist._call("admin/storage/update" if update else "admin/storage/create", token, {
                    **update,
                    "mount_path": path, "driver": _DRIVERS[drive], "cache_expiration": 1,
                    "disable_index": True, "web_proxy": True, "webdav_policy": "native_proxy",
                    **({"remark": remark} if remark else {}),
                    "addition": json.dumps(addition),
                }, failure=_PENDING)
            except HTTPException:
                # Even an initialization error can follow a committed OpenList write.
                # Reconcile only with reads. Never repeat the write in this attempt.
                pass
        for delay in _DELAYS:
            if delay:
                await asyncio.sleep(delay)
            try:
                # OpenList may wait 3 seconds for optional mount details before returning rows.
                async with asyncio.timeout(5):
                    rows = await oplist._list(token, "storage")
            except TimeoutError:
                continue
            except HTTPException as error:
                if error.status_code == 502:
                    continue
                raise
            found, changed = _existing(rows, drive, path, remark, addition, expected_uid, confirming=True)
            if found and update:
                if found.get("id") != update["id"]:
                    raise HTTPException(409, _CONFLICT)
                if found["addition"] == present["addition"]:
                    continue
            if found and not changed and found.get("status") == "work":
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
