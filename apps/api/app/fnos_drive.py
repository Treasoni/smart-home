"""Single-file drive transfers for the dedicated fnOS deployment.

Each call uses a fresh client for just one provider. Share tokens stay in memory.
A provider's acknowledgment is never proof of arrival or of media indexing.
"""
import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath

import httpx2

from . import transfer_115 as pan, transfer_baidu as baidu, transfer_quark as quark
from .fnos_sources import _VIDEO
from .transfer_types import Account, Drive, Outcome, Reason, Share, name_key, root_names

# Keep the stricter legacy whole-bundle copy and extraction limits independent.
MAX_ITEMS = 500
MAX_FOLDERS = 16
MAX_DEPTH = 4
SHARE_MAX_ITEMS = 10000
SHARE_MAX_FOLDERS = 120
SHARE_MAX_DEPTH = 10

# URL parameters and even response headers can contain private share tokens.
_private = ContextVar("fnos_drive", default=False)
for _name in ("httpx2", "httpcore2.http11", "httpcore2.http2"):
    logging.getLogger(_name).addFilter(lambda record: not _private.get())


class DriveError(Exception):
    def __init__(self, reason: Reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, repr=False)
class File:
    id: str
    name: str
    size: int
    path: str = ""  # Relative to the share, including the base name.
    digest: str = ""
    subtitles: tuple[str, ...] = field(default=(), compare=False)


@dataclass(frozen=True, repr=False)
class _Entry:
    id: str
    name: str
    folder: bool
    size: int
    digest: str
    directory: str = ""
    token: str = ""


def _sidecars(rows):
    """Only associate a subtitle with one same-directory video stem."""
    from .fnos_library_scan import _SUBTITLE
    owners, found = {}, {}
    for r in rows:
        file = PurePosixPath(r.name)
        if not r.folder and r.size and file.suffix.lower() in _VIDEO:
            key = file.stem.casefold()
            owners[key] = r.name if key not in owners else None
    for r in rows:
        if r.folder or not r.size or not _SUBTITLE.fullmatch(PurePosixPath(r.name).suffix):
            continue
        stem = PurePosixPath(r.name).stem
        for _ in range(4):
            if stem.casefold() in owners:
                name = owners[stem.casefold()]
                tail = r.name[len(stem):]
                if name and _SUBTITLE.fullmatch(tail):
                    found.setdefault(name, []).append(tail)
                break
            stem = re.sub(r"[._-][^._-]+$", "", stem)
    return {name: tuple(suffixes) for name, suffixes in found.items()}


def _path(value: str) -> bool:
    return (isinstance(value, str) and value.startswith("/") and len(value) <= 512
            and all(root_names([part]) for part in value[1:].split("/")))


def _check(drive: Drive, account: Account, share: Share | None = None):
    if drive not in ("115", "quark", "baidu"):
        raise DriveError("invalid")
    dest = account.destination
    if (drive == "115" and not re.fullmatch(r"[1-9][0-9]{0,19}", dest)
            or drive == "quark" and not re.fullmatch(r"[0-9a-fA-F]{32}", dest)
            or drive == "baidu" and not _path(dest)):
        raise DriveError("destination")
    cookie = account.credential
    if len(cookie) > 16384 or not re.fullmatch(r"[\w.-]+=[ -~]+", cookie, re.ASCII):
        raise DriveError("auth")
    if drive == "baidu":
        try:
            baidu._session(cookie)
        except baidu._Refused:
            raise DriveError("auth") from None
    if share:
        pattern = r"1[a-zA-Z0-9_-]{1,64}" if drive == "baidu" else r"[a-zA-Z0-9_-]{1,128}"
        if not re.fullmatch(pattern, share.share_id):
            raise DriveError("invalid")
        length = "{4}" if drive == "baidu" else "{1,16}"
        if share.code and not re.fullmatch("[a-zA-Z0-9]" + length, share.code):
            raise DriveError("code")


def validate(drive: Drive, account: Account) -> bool:
    try:
        _check(drive, account)
        return True
    except DriveError:
        return False


def _client():
    return httpx2.AsyncClient(timeout=httpx2.Timeout(8, connect=4), follow_redirects=False, trust_env=False,
                              headers={"Accept-Encoding": "identity"})


def _size(value) -> int:
    return int(value) if re.fullmatch(r"[1-9][0-9]{0,17}", str(value)) else 0


def _digest(value) -> str:
    if not value:
        return ""
    if not isinstance(value, str) or not re.fullmatch("[a-fA-F0-9]{1,128}", value):
        raise ValueError
    return value.lower()


def _quark_folder(row: dict) -> bool:
    # Never infer a file from the suffix alone. A folder can end in ".mkv".
    flags = []
    for key in ("dir", "file", "file_type"):
        if key in row:
            if row[key] not in (0, 1, "0", "1"):
                raise ValueError
            flags.append(bool(int(row[key])) == (key == "dir"))
    if not flags or len(set(flags)) != 1:
        raise ValueError
    return flags[0]


class _Session:
    def __init__(self, client, drive, account):
        self.client = client
        self.drive = drive
        self.dest = account.destination
        self.headers = {"Cookie": account.credential}
        self.token = ""
        if drive == "115":
            self.headers.update(Origin="https://115.com", Referer="https://115.com/")
        elif drive == "quark":
            client.headers.update({**self.headers, "Origin": "https://pan.quark.cn",
                                   "Referer": "https://pan.quark.cn/", "Accept": "application/json"})
        else:
            self.headers["Cookie"] = baidu._session(account.credential)
            self.headers.update(baidu.browser_headers(Referer=baidu._ORIGIN + "/"))

    async def listing(self, parent: str, share: Share | None = None) -> list[_Entry]:
        """Read one entire directory. Only the selected destination is read outside the share."""
        if self.drive == "115":
            entries = await pan._listing(self.client, self.headers, share=share, cid=parent,
                                         limit=5000 if share else 20000)
            return [_Entry(e.id, e.name, e.folder, _size(e.size), "" if e.folder else _digest(e.sha), e.id)
                    for e in entries]
        result = []
        if self.drive == "quark":
            params = {"pdir_fid": parent or "0"}
            if share:
                params.update(pwd_id=share.share_id, stoken=self.token, ver=2, force=0)
                rows = await quark._listing(self.client, "/share/sharepage/detail", params, limit=5000)
            else:
                rows = await quark._listing(self.client, "/file/sort", {**params, "_fetch_sub_dirs": 0}, limit=20000)
            for fid, row in rows.items():
                # A shared root can refer to a folder in the owner's original library.
                if parent and row.get("pdir_fid", parent) != parent:
                    raise DriveError("destination" if not share else "invalid")
                result.append(_Entry(fid, row["file_name"], _quark_folder(row), _size(row.get("size")),
                                     _digest(row.get("md5")), fid, row.get("share_fid_token", "")))
        else:
            if not self.token:
                self.token = await baidu._token(self.client, self.headers)
            rows = await baidu._listing(self.client, self.headers, self.token, share=share, directory=parent,
                                        limit=5000 if share else 20000)
            for row in rows:
                name = row.get("server_filename")
                if row.get("isdir") not in (0, 1, "0", "1") or not isinstance(name, str):
                    raise ValueError
                folder = bool(int(row["isdir"]))
                path = row.get("path", "")
                if parent and path != parent + "/" + name:
                    raise DriveError("destination" if not share else "invalid")
                if folder and (not _path(path) or not path.endswith("/" + name)):
                    raise DriveError("invalid")
                result.append(_Entry(str(row["fs_id"]), name, folder, _size(row.get("size")),
                                     _digest(row.get("md5")), path))
        return result

    async def files(self, share: Share, *, for_save: bool = True) -> dict[File, tuple[str, str]]:
        """Bound traversal, reject partial listings and never persist a Quark save token."""
        if self.drive == "quark":
            result = await quark._request(self.client, "/share/sharepage/token", body={
                "pwd_id": share.share_id, "passcode": share.code,
            })
            self.token = quark._token(result["data"].get("stoken"))
        elif self.drive == "baidu":
            self.headers["Referer"] = baidu._ORIGIN + "/s/" + share.share_id
            self.token, self.share_id, self.owner = await baidu._metadata(self.client, share, self.headers)

        folders = [("", "")]
        seen = set()
        files = {}
        for parent, prefix in folders:
            rows = await self.listing(parent, share)
            if rows and not root_names(row.name for row in rows):
                raise DriveError("invalid")
            sidecars = _sidecars(rows)
            for row in rows:
                if row.id in seen:
                    raise DriveError("invalid")
                seen.add(row.id)
                path = prefix + row.name
                if len(seen) > SHARE_MAX_ITEMS or len(path) > 512:
                    raise DriveError("limit")
                if row.folder:
                    if len(folders) > SHARE_MAX_FOLDERS or prefix.count("/") >= SHARE_MAX_DEPTH:
                        raise DriveError("limit")
                    folders.append((row.directory, path + "/"))
                elif row.size and PurePosixPath(row.name).suffix.lower() in _VIDEO:
                    file = File(row.id, row.name, row.size, path, row.digest, sidecars.get(row.name, ()))
                    token = quark._token(row.token) if for_save and self.drive == "quark" else ""
                    files[file] = (parent or "0", token)
        if not files:
            raise DriveError("empty")
        return files

    async def submit(self, share, file, parent, token):
        if self.drive == "115":
            await pan._checked(await self.client.post(pan.API + "/share/receive", headers=self.headers, data={
                "share_code": share.share_id, "receive_code": share.code,
                "file_id": file.id, "cid": self.dest,
            }))
        elif self.drive == "quark":
            response = await quark._request(self.client, "/share/sharepage/save", params={"app": "clouddrive"}, body={
                "pwd_id": share.share_id, "stoken": self.token, "pdir_fid": parent,
                "fid_list": [file.id], "fid_token_list": [token], "to_pdir_fid": self.dest,
                "scene": "link", "pdir_save_all": False,
            })
            quark._identifier(response["data"].get("task_id"))
        else:
            reply = await baidu._data(await self.client.post(
                baidu._ORIGIN + "/share/transfer", headers=self.headers,
                params={**baidu._WEB, "shareid": self.share_id, "from": self.owner, "bdstoken": self.token,
                        "ondup": "fail", "async": 1},
                data={"fsidlist": json.dumps([int(file.id)]), "path": self.dest},
            ))
            receipt = baidu._outcome(reply, self.dest, 1, (file.name,))
            if receipt.status not in ("submitted", "saved") or receipt.roots != (file.name,):
                raise DriveError(receipt.reason)


@asynccontextmanager
async def _session(drive, account, share=None):
    _check(drive, account, share)
    context = _private.set(True)
    try:
        async with asyncio.timeout(60), _client() as client:
            yield _Session(client, drive, account)
    except (pan._Refused, quark._Rejected, baidu._Refused) as error:
        raise DriveError(error.reason) from None
    except (OSError, httpx2.HTTPError):
        raise DriveError("network") from None
    except (ValueError, RecursionError, httpx2.InvalidURL, httpx2.CookieConflict):
        raise DriveError("service") from None
    finally:
        _private.reset(context)


async def shared_files(drive: Drive, share: Share, account: Account) -> list[File]:
    """Read the share only, without listing a personal destination or preparing a save."""
    async with _session(drive, account, share) as session:
        return list(await session.files(share, for_save=False))


async def inspect(drive: Drive, share: Share, account: Account) -> list[File]:
    async with _session(drive, account, share) as session:
        files = await session.files(share)
        existing = {name_key(row.name) for row in await session.listing(account.destination)}
        available = [file for file in files if name_key(file.name) not in existing]
        if not available:
            raise DriveError("conflict")
        return available


async def save(drive: Drive, share: Share, account: Account, file: File, *,
               before_write: Callable[[], bool] | None = None, empty_only: bool = False,
               verify_destination: Callable[[], Awaitable[str]] | None = None) -> Outcome:
    """Re-enumerate before writing. A lost response is never permission to repeat a write."""
    writing = False
    try:
        async with _session(drive, account, share) as session:
            files = await session.files(share)
            if file not in files:
                return Outcome("failed", "invalid")
            if verify_destination and await verify_destination() != account.destination:
                return Outcome("failed", "conflict")
            destination = await session.listing(account.destination)
            if (empty_only and destination) or any(name_key(row.name) == name_key(file.name) for row in destination):
                return Outcome("failed", "conflict")
            # The subscription may have changed during the read-only checks.
            # Persist the write intent without yielding before dispatch.
            if before_write is not None and before_write() is not True:
                return Outcome("failed", "invalid")
            writing = True
            await session.submit(share, file, *files[file])
        return Outcome("submitted", roots=(file.name,))
    except DriveError as error:
        return Outcome("unknown" if writing else "failed", error.reason)


async def arrived(drive: Drive, account: Account, file: File) -> bool:
    """Only read the exact destination, without needing a still-valid share."""
    async with _session(drive, account) as session:
        destination = await session.listing(account.destination)
    matches = [row for row in destination if name_key(row.name) == name_key(file.name)]
    return (len(matches) == 1 and matches[0].name == file.name and not matches[0].folder
            and matches[0].size == file.size > 0 and (not file.digest or matches[0].digest == file.digest))
