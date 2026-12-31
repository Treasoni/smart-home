"""Shared 115 response validation and complete directory listings."""
import re
from dataclasses import dataclass

import httpx2

from .transfer_types import Reason, Share, read_json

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
    client: httpx2.AsyncClient, headers: dict, *, share: Share | None = None, cid: str = "", limit: int | None = None,
) -> list[_Entry]:
    if share:
        url = f"{API}/share/snap"
        params = {"share_code": share.share_id, "receive_code": share.code, "cid": cid or "0", "limit": 100}
    else:
        url = f"{API}/files"
        params = {"cid": cid, "cur": 1, "show_dir": 1, "fc_mix": 1, "limit": 500}
    entries = {}
    total = None
    page_size = params["limit"]
    pages = MAX_PAGES if limit is None else (limit + page_size - 1) // page_size
    maximum = limit if limit is not None else MAX_SHARE_ITEMS if share else MAX_PAGES * page_size
    for _ in range(pages):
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
        if total > maximum:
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
