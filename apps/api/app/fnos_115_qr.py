"""Administrator-initiated 115 web login on the household's own server.

Protocol references: OpenList's 115 web QR guide and SheltonZhu/115driver.
No app identifiers or external brokers. Only the mobile app can approve a
login. The resulting web session may replace an earlier 115 browser login.
"""
import asyncio
import re
from contextlib import asynccontextmanager

import httpx2
from fastapi import HTTPException

from . import cloud_oauth, fnos_drive, transfer_115 as pan, webdav
from .fnos_skill_types import Entry, SkillError
from .transfer_types import name_key, root_names

BINDING = "115-local-web-v1"
_START = "https://qrcodeapi.115.com/api/1.0/web/1.0/token/"
_STATUS = "https://qrcodeapi.115.com/get/status/"
_LOGIN = "https://passportapi.115.com/app/1.0/web/1.0/login/qrcode/"
_EXPIRED = "115 二维码已失效，请重新扫码。"
_INVALID = "无法确认 115 扫码结果，请检查 115 网页版登录是否可用。"
_BLOCKED = "115 限制了本次访问，请在 115 App 核对账号后稍后重试。"
_AUTH = "115 网页授权失效，请重新扫码。"
_READ = "无法核实 115 网盘目录，请检查访问权限和目录内容。"
_CREATE = "无法确认 115 网盘的新目录，请在网盘中核对。"
_CONFLICT = "115 目标已存在，请换一个空目录。"
_COPY = "无法确认 115 复制结果，请先在网盘核对，避免重复提交。"
_VALUE = r"[A-Za-z0-9._~%+=/-]{1,2048}"
_SESSION = re.compile(rf"UID={_VALUE}; CID={_VALUE}; SEID={_VALUE}(?:; KID={_VALUE})?")


async def _qr(endpoint, fields=None):
    private = fnos_drive._private.set(True)
    try:
        async with asyncio.timeout(15), fnos_drive._client() as client:
            method = "POST" if endpoint == _LOGIN else "GET"
            kwargs = {"data": fields} if method == "POST" else {"params": fields}
            async with client.stream(method, endpoint, **kwargs) as response:
                if response.status_code in (401, 403, 405, 429):
                    raise HTTPException(429 if response.status_code == 429 else 422, _BLOCKED)
                if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                    raise ValueError
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 65536:
                        raise ValueError
                    body.extend(chunk)
        result = cloud_oauth.unique_object(body)
        if (type(result.get("state")) not in (bool, int) or result["state"] != 1
                or result.get("error") or result.get("errno") or not isinstance(result.get("data"), dict)):
            raise HTTPException(422, _INVALID)
        return result["data"]
    except (ValueError, RecursionError, OverflowError, httpx2.CookieConflict):
        raise HTTPException(502, _INVALID) from None
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL) as exc:
        if endpoint == _STATUS and isinstance(exc, httpx2.ReadTimeout):
            return {"status": 0}  # The status long-poll can outlast the HTTP read timeout.
        raise HTTPException(502, "暂时无法连接 115，请检查家庭主机的网络。") from None
    finally:
        fnos_drive._private.reset(private)


async def start() -> cloud_oauth.Challenge:
    data = await _qr(_START)
    uid = cloud_oauth._field(data, "uid")
    token = cloud_oauth._field(data, "qrcode", r"https://115\.com/scan/[A-Za-z0-9_-][A-Za-z0-9._~-]{0,511}")
    if token.rsplit("/", 1)[1] not in (uid, "dg-" + uid):
        raise HTTPException(502, _INVALID)
    return cloud_oauth.Challenge(
        "115", cloud_oauth._image(token), 3, min(180, cloud_oauth._seconds(data, "expires_in", 180)),
        code=uid, sign=cloud_oauth._field(data, "sign"), verifier=BINDING,
        timestamp=cloud_oauth._seconds(data, "time", 0),
    )


async def poll(challenge: cloud_oauth.Challenge) -> str | dict:
    if challenge.drive != "115" or challenge.verifier != BINDING or not challenge.code:
        raise HTTPException(410, _EXPIRED)
    uid = challenge.code
    response = await _qr(_STATUS, {"uid": uid, "time": challenge.timestamp, "sign": challenge.sign})
    status = response.get("status")
    if type(status) is not int or response.get("uid", uid) != uid or challenge.code != uid:
        raise HTTPException(502, _INVALID)
    if status in (0, 1):
        return "scanned" if status == 1 else "waiting"
    challenge.code = ""  # Never exchange a confirmation twice, even on a lost reply.
    if status in (-1, -2):
        raise HTTPException(410, "已取消 115 登录。" if status == -2 else _EXPIRED)
    if status != 2:
        raise HTTPException(422, _INVALID)

    data = await _qr(_LOGIN, {"app": "web", "account": uid})
    fields = data.get("cookie")
    if not isinstance(fields, dict):
        raise HTTPException(502, _INVALID)
    keys = ["UID", "CID", "SEID"]
    if fields.get("KID"):
        keys.append("KID")
    auth = {"cookie": "; ".join(key + "=" + cloud_oauth._field(fields, key, _VALUE) for key in keys)}
    # Check one read, never create a test file or enumerate the entire drive on login.
    try:
        async with _session("115", auth, _INVALID) as client:
            result = await pan._checked(await client.get(pan.API + "/files", params={
                "cid": "0", "cur": 1, "show_dir": 1, "offset": 0, "limit": 1,
            }))
            if str(result.get("cid")) != "0" or not isinstance(result.get("data"), list):
                raise SkillError(_INVALID)
    except SkillError as error:
        raise HTTPException(422, str(error)) from None
    return auth


@asynccontextmanager
async def _session(drive, auth, failure):
    cookie = auth.get("cookie") if isinstance(auth, dict) else None
    if drive != "115" or not isinstance(cookie, str) or not _SESSION.fullmatch(cookie):
        raise SkillError(_AUTH)
    private = fnos_drive._private.set(True)
    try:
        async with asyncio.timeout(35), fnos_drive._client() as client:
            client.headers.update({"Cookie": cookie, "Referer": "https://115.com/", "Origin": "https://115.com"})
            yield client
    except pan._Refused as error:
        messages = {"auth": _AUTH, "blocked": _BLOCKED, "conflict": _CONFLICT,
                    "limit": "请检查 115 容量及目录文件数量。"}
        raise SkillError(messages.get(error.reason, failure)) from None
    except (OSError, ValueError, RecursionError, httpx2.HTTPError, httpx2.InvalidURL, httpx2.CookieConflict):
        raise SkillError(failure) from None
    finally:
        fnos_drive._private.reset(private)


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise ValueError
    return value


def _name(value):
    if not root_names([value]) or len(value) > 255 or value != value.strip().rstrip("."):
        raise ValueError
    return value


async def _read(client, parent):
    if parent != "0":
        _id(parent)
    rows = await pan._listing(client, {}, cid=parent, limit=20_000)
    if rows and not root_names(row.name for row in rows):
        raise ValueError
    entries = []
    for row in rows:
        size = 0 if row.folder else fnos_drive._size(row.size)
        if row.id == parent or not row.folder and not size and row.size != "0":
            raise ValueError
        entries.append(Entry(row.id, _name(row.name), row.folder, size))
    return entries


async def listing(drive: str, auth: dict, parent: str) -> list[Entry]:
    async with _session(drive, auth, _READ) as client:
        return await _read(client, parent)


async def mkdir(drive: str, auth: dict, parent: str, name: str) -> str:
    async with _session(drive, auth, _CREATE) as client:
        _name(name)
        before = await _read(client, parent if parent == "0" and name == "影视墙新片" else _id(parent))
        if any(name_key(row.name) == name_key(name) for row in before):
            raise SkillError(_CONFLICT)
        reply = await pan._checked(await client.post(pan.API + "/files/add", data={"pid": parent, "cname": name}))
        fid = _id(str(reply.get("cid") or reply.get("file_id")))
        if (fid == parent or any(row.id == fid for row in before)
                or str(reply.get("pid", parent)) != parent or reply.get("cname", name) != name
                or Entry(fid, name, True) not in await _read(client, parent)):
            raise SkillError(_CREATE)
        return fid


async def copy(drive: str, auth: dict, source: Entry, destination: str, name: str) -> None:
    """Only copy into a newly created empty leaf. The worker verifies the original and the copy."""
    async with _session(drive, auth, _COPY) as client:
        if (not isinstance(source, Entry) or source.folder is not False or _id(source.id) == _id(destination)
                or type(source.size) is not int or source.size <= 0 or _name(name) != source.name
                or not name.lower().endswith(webdav.VIDEO)):
            raise ValueError
        if await _read(client, destination):
            raise SkillError(_CONFLICT)
        await pan._checked(await client.post(pan.API + "/files/copy", data={
            "pid": destination, "fid[0]": source.id, "no_dupli": 1,
        }))
