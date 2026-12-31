"""Quark's web protocol, using only a local QR session and fixed endpoints.

The file/copy request follows kuake_cli/sdk/file.go. It is not guaranteed
by Quark's official photo Skill. Never replace it with move or share.
"""
import asyncio
from contextlib import asynccontextmanager

import httpx2
from fastapi import HTTPException

from . import fnos_drive, quark_local, transfer_quark as quark, webdav
from .fnos_skill_types import Entry, SkillError
from .transfer_types import name_key, root_names

_AUTH = "夸克网盘登录已失效，请重新扫码。"
_READ = "未能核实夸克网盘目录，请检查权限和目录内容。"
_CREATE = "未能确认夸克网盘的新目录，请先核对网盘。"
_COPY = "夸克可能不支持此复制操作或尚未完成，请先在网盘核对副本，不要重复提交。"
_CONFLICT = "夸克网盘目标已存在，请选择新的空目录。"


@asynccontextmanager
async def _session(drive, auth, error):
    if drive != "quark" or not isinstance(auth, dict):
        raise SkillError(_AUTH)
    cookie = auth.get("cookie")
    try:
        fields = quark_local.cookie_fields(cookie)
    except HTTPException:
        raise SkillError(_AUTH) from None
    if not (fields.get("__pus") or fields.get("__puus")):
        raise SkillError(_AUTH)
    context = fnos_drive._private.set(True)
    try:
        async with asyncio.timeout(30), fnos_drive._client() as client:
            client.headers.update({"Cookie": cookie, "Origin": "https://pan.quark.cn",
                                   "Referer": "https://pan.quark.cn/", "Accept": "application/json"})
            yield client
    except quark._Rejected as exc:
        message = {"auth": _AUTH, "conflict": _CONFLICT, "blocked": "夸克暂时限制了访问，请在 App 内核对。",
                   "limit": "请检查夸克网盘容量和权限，每个目录最多读取 20000 项。"}
        raise SkillError(message.get(exc.reason, error)) from None
    except (OSError, ValueError, RecursionError, httpx2.HTTPError, httpx2.InvalidURL, httpx2.CookieConflict):
        raise SkillError(error) from None
    finally:
        fnos_drive._private.reset(context)


def _id(value, *, root=False):
    if not quark._identifier(value).strip("0") and not (root and value == "0"):
        raise ValueError
    return value


def _name(value):
    if not root_names([value]) or len(value) > 255 or value != value.rstrip(". "):
        raise ValueError
    return value


async def _read(client, parent):
    records = await quark._listing(client, "/file/sort", {"pdir_fid": _id(parent, root=True), "_fetch_sub_dirs": 0},
                                   limit=20_000)
    entries = []
    for fid, row in records.items():
        if row.get("pdir_fid") != parent or _id(fid) == parent:
            raise ValueError
        folder = fnos_drive._quark_folder(row)
        size = 0 if folder else fnos_drive._size(row.get("size"))
        if not folder and not size and str(row.get("size")) != "0":
            raise ValueError
        entries.append(Entry(fid, _name(row["file_name"]), folder, size))
    if entries and not root_names(row.name for row in entries):
        raise ValueError
    return entries


async def listing(drive: str, auth: dict, parent: str) -> list[Entry]:
    async with _session(drive, auth, _READ) as client:
        return await _read(client, parent)


async def mkdir(drive: str, auth: dict, parent: str, name: str) -> str:
    async with _session(drive, auth, _CREATE) as client:
        _name(name)
        before = await _read(client, _id(parent, root=name == "影视墙新片"))
        if any(name_key(row.name) == name_key(name) for row in before):
            raise SkillError(_CONFLICT)
        result = await quark._request(client, "/file", body={
            "dir_init_lock": False, "dir_path": "", "file_name": name, "pdir_fid": parent,
        })
        data = result["data"]
        fid = _id(data.get("fid"))
        if (data.get("pdir_fid", parent) != parent or data.get("file_name", name) != name
                or fid == parent or any(fid == row.id for row in before)
                or Entry(fid, name, True) not in await _read(client, parent)):
            raise SkillError(_CREATE)
        return fid


async def copy(drive: str, auth: dict, source: Entry, destination: str, name: str) -> None:
    """Only for a freshly created folder. The caller also verifies both files afterwards."""
    async with _session(drive, auth, _COPY) as client:
        if (not isinstance(source, Entry) or source.folder is not False or _id(source.id) == _id(destination)
                or type(source.size) is not int or source.size <= 0 or _name(name) != source.name
                or not name.lower().endswith(webdav.VIDEO)):
            raise ValueError
        if await _read(client, destination):
            raise SkillError(_CONFLICT)
        result = await quark._request(client, "/file/copy", body={
            "action_type": 1, "exclude_fids": [], "filelist": [source.id], "to_pdir_fid": destination,
        })
        data = result["data"]
        if (data.get("pdir_fid", destination) != destination or data.get("file_name", name) != name
                or "fid" in data and _id(data["fid"]) in (source.id, destination)):
            raise SkillError(_COPY)
        if "task_id" in data:
            outcome = await quark._poll(client, quark._identifier(data["task_id"]), 1, (name,))
            if outcome.status != "saved":
                raise SkillError(_COPY)
        elif "fid" not in data:
            raise SkillError(_COPY)
