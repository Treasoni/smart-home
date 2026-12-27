"""Receive one authorized 115 share using the user's existing web session."""
import asyncio
import re
from dataclasses import dataclass

import httpx2

from .transfer_types import Account, Outcome, Reason, Share, name_key, read_json, root_names

API = "https://webapi.115.com"
MAX_SHARE_ITEMS = 500
MAX_PAGES = 10


class _Refused(Exception):
    def __init__(self, reason: Reason):
        self.reason = reason


@dataclass(frozen=True, repr=False)
class _Entry:
    id: str
    name: str
    folder: bool
    size: str
    sha: str

    @classmethod
    def parse(cls, row: object):
        if not isinstance(row, dict):
            raise ValueError
        name = row.get("n")
        folder = "fid" not in row
        item_id = str(row.get("cid" if folder else "fid"))
        if not isinstance(name, str) or not name or not re.fullmatch(r"[1-9][0-9]{0,19}", item_id):
            raise ValueError
        return cls(item_id, name, folder, str(row.get("s", "")), str(row.get("sha", "")).lower())


def _reason(payload: dict) -> Reason:
    message = str(payload.get("error") or payload.get("message") or payload.get("error_msg") or "")
    if re.search("验证码|验证身份|安全验证|风控|频繁|异常访问", message):
        return "blocked"
    if re.search("登录|登陆|授权", message):
        return "auth"
    if re.search("访问码|提取码|接收码|密码", message):
        return "code"
    if re.search("过期|失效|取消分享|分享不存在", message):
        return "expired"
    if re.search("重复接收|已接收|已存在|重名", message):
        return "conflict"
    if re.search("空间不足|容量|超限|上限|数量限制", message):
        return "limit"
    if re.search("目录|文件夹", message):
        return "destination"
    return "service"


async def _checked(response: httpx2.Response) -> dict:
    if response.status_code == 401:
        raise _Refused("auth")
    if response.status_code in (403, 405, 429):
        raise _Refused("blocked")
    payload = await read_json(response)
    state = payload.get("state")
    if state is False:
        raise _Refused(_reason(payload))
    if state is not True:
        raise ValueError
    return payload


async def _listing(
    client: httpx2.AsyncClient, headers: dict, *, share: Share | None = None, cid: str = "",
) -> list[_Entry]:
    if share:
        url = f"{API}/share/snap"
        params = {"share_code": share.share_id, "receive_code": share.code, "cid": cid or "0", "limit": 100}
    else:
        url = f"{API}/files"
        params = {"cid": cid, "cur": 1, "show_dir": 1, "fc_mix": 1, "limit": 500}
    entries = {}
    total = None
    for _ in range(MAX_PAGES):
        offset = len(entries)
        response = await client.get(url, headers=headers, params={**params, "offset": offset})
        result = await _checked(response)
        data = result.get("data") if share else result
        if not isinstance(data, dict):
            raise ValueError
        # A missing target folder can cause /files to return the root instead.
        if not share and str(data.get("cid")) != cid:
            raise _Refused("destination")
        rows = data.get("list" if share else "data")
        if not isinstance(rows, list) or str(data.get("offset", offset)) != str(offset):
            raise ValueError
        count = str(data.get("count"))
        if not count.isascii() or not count.isdigit() or (total is not None and int(count) != total):
            raise ValueError
        total = int(count)
        if share and total > MAX_SHARE_ITEMS:
            raise _Refused("limit")
        for row in rows:
            entry = _Entry.parse(row)
            if entry.id in entries:
                raise ValueError
            entries[entry.id] = entry
        if len(entries) == total:
            return list(entries.values())
        if not rows or len(entries) > total:
            raise ValueError
    raise _Refused("limit")


async def transfer(client: httpx2.AsyncClient, share: Share, account: Account) -> Outcome:
    if not re.fullmatch(r"0|[1-9][0-9]{0,19}", account.destination):
        return Outcome("failed", "destination")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", share.share_id):
        return Outcome("failed", "invalid")
    if not re.fullmatch(r"[A-Za-z0-9]{0,16}", share.code):
        return Outcome("failed", "code")
    if "=" not in account.credential or not re.fullmatch(r"[ -~]+", account.credential):
        return Outcome("failed", "auth")
    headers = {"Cookie": account.credential, "Referer": "https://115.com/", "Origin": "https://115.com"}
    writing = False
    accepted = False
    try:
        async with asyncio.timeout(40):
            entries = await _listing(client, headers, share=share)
            if not entries:
                return Outcome("failed", "empty")
            names = {name_key(item.name) for item in entries}
            if len(names) != len(entries):
                return Outcome("failed", "conflict")
            before = await _listing(client, headers, cid=account.destination)
            if any(name_key(item.name) in names for item in before):
                return Outcome("failed", "conflict")
            roots = root_names(item.name for item in entries)

        # Never split or retry writes. A lost response can still mean a successful transfer.
        writing = True
        async with asyncio.timeout(15):
            response = await client.post(f"{API}/share/receive", headers=headers, data={
                "share_code": share.share_id, "receive_code": share.code,
                "file_id": ",".join(item.id for item in entries), "cid": account.destination,
            })
            await _checked(response)
        accepted = True
        async with asyncio.timeout(12):
            after = await _listing(client, headers, cid=account.destination)
    except _Refused as error:
        if accepted:
            return Outcome("submitted", roots=() if error.reason == "destination" else roots)
        return Outcome("failed", error.reason)
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError) as error:
        if accepted:
            return Outcome("submitted", roots=roots)
        reason = "service" if isinstance(error, ValueError) else "network"
        return Outcome("unknown" if writing else "failed", reason)

    # The acknowledgment alone does not prove that all top-level entries arrived.
    existing = {item.id for item in before}
    matches = [item for item in after if name_key(item.name) in names]
    if not matches:
        # Accepted but still pending. WebDAV must confirm every expected name.
        return Outcome("submitted", roots=roots)
    if len(matches) != len(entries):
        return Outcome("submitted")
    new = {item.name: item for item in matches if item.id not in existing}
    for item in entries:
        target = new.get(item.name)
        if not target or target.folder != item.folder:
            return Outcome("submitted")
        if not item.folder and ((item.sha and item.sha != target.sha) or (item.size and item.size != target.size)):
            return Outcome("submitted")
    return Outcome("saved", roots=roots)
