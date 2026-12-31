"""Shared Quark request, listing and task status checks."""
import asyncio
import json
import re

import httpx2

from .transfer_types import Outcome, Reason, read_json

_BASE = "https://drive-pc.quark.cn/1/clouddrive"
_PAGE_SIZE = 50
_MAX_PAGES = 10
_POLLS = 6
_CODES: dict[int, Reason] = {
    20002: "auth", 24000: "code", 24001: "expired", 41007: "code", 41008: "code",
    41009: "code", 41010: "blocked", 41012: "expired",
}


class _Rejected(Exception):
    def __init__(self, reason: Reason):
        self.reason = reason


def _reason(data: dict) -> Reason:
    code = data.get("code")
    if type(code) is int and code in _CODES:
        return _CODES[code]
    message = str(data.get("message", ""))[:512].lower()
    for reason, terms in (
        ("blocked", ("验证码", "安全验证", "风控", "captcha", "违规", "permission denied")),
        ("auth", ("未登录", "登录失效", "登录已失效", "login", "unauthorized")),
        ("code", ("提取码", "passcode")),
        ("expired", ("已失效", "已取消", "已过期", "expired")),
        ("conflict", ("同名", "已存在", "重复转存", "already exist")),
        ("limit", ("容量", "空间不足", "数量超", "上限", "capacity limit", "quota")),
        ("destination", ("目标目录", "目标文件夹", "parent directory")),
    ):
        if any(term in message for term in terms):
            return reason
    return "service"


async def _request(client: httpx2.AsyncClient, path: str, *, params=None, body=None) -> dict:
    response = await client.request(
        "GET" if body is None else "POST", _BASE + path,
        params={"pr": "ucpro", "fr": "pc", "uc_param_str": "", **(params or {})},
        json=body, follow_redirects=False,
    )
    # A token can outlive the shared file. Check the first page of the
    # root as well. A missing subfolder or a generic 404 is inconclusive.
    share_root = path == "/share/sharepage/token" or (
        path == "/share/sharepage/detail" and params and params.get("pdir_fid") == "0" and params.get("_page") == 1)
    if share_root and response.status_code == 404 and len(response.content) <= 65536:
        try:
            rejection = json.loads(response.content)
        except (ValueError, RecursionError):
            rejection = None
        if (isinstance(rejection, dict) and rejection.get("status") == 404
                and type(rejection.get("code")) is int and rejection["code"] in (41004, 41006, 41011, 41012)):
            raise _Rejected("expired")
    if response.status_code in (400, 401, 403, 404, 409, 413, 429):
        raise _Rejected({401: "auth", 403: "blocked", 409: "conflict", 413: "limit",
                         429: "blocked"}.get(response.status_code, "service"))
    payload = await read_json(response)
    code = payload.get("code")
    if type(code) is int and code != 0:
        if share_root and code in (41004, 41006, 41011):
            raise _Rejected("expired")
        raise _Rejected(_reason(payload))
    if (type(code) is not int or payload.get("status", 200) != 200
            or not isinstance(payload.get("data"), dict)):
        raise ValueError
    return payload


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
        raise ValueError
    return value


def _token(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,4096}", value):
        raise ValueError
    return value


async def _listing(client: httpx2.AsyncClient, path: str, params: dict, *,
                   limit: int = _MAX_PAGES * _PAGE_SIZE) -> dict:
    files: dict[str, dict] = {}
    total = None
    for page in range(1, (limit + _PAGE_SIZE - 1) // _PAGE_SIZE + 1):
        detail = await _request(client, path, params={
            **params, "_page": page, "_size": _PAGE_SIZE, "_fetch_total": 1,
            "_sort": "file_type:asc,updated_at:desc",
        })
        metadata, rows = detail.get("metadata"), detail["data"].get("list")
        if not isinstance(metadata, dict) or not isinstance(rows, list):
            raise ValueError
        count = metadata.get("_total")
        if type(count) is not int or count < 0 or (total is not None and count != total):
            raise ValueError
        total = count
        if total > limit:
            raise _Rejected("limit")
        if total == 0 and not rows:
            return {}
        if total > 500 and len(rows) < _PAGE_SIZE and len(files) + len(rows) < total:
            raise ValueError
        if not rows or len(rows) > _PAGE_SIZE or len(files) + len(rows) > total:
            raise ValueError
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError
            fid = _identifier(row.get("fid"))
            if fid in files or not isinstance(row.get("file_name"), str) or not row["file_name"]:
                raise ValueError
            files[fid] = row
        if len(files) == total:
            return files
    raise _Rejected("limit")


async def _poll(client: httpx2.AsyncClient, task_id: str, expected: int, roots: tuple[str, ...]) -> Outcome:
    for index in range(_POLLS):
        if index:
            await asyncio.sleep(0.5)
        result = await _request(client, "/task", params={"task_id": task_id, "retry_index": index})
        task = result["data"]
        status = task.get("status")
        if task.get("task_id", task_id) != task_id or type(status) is not int:
            return Outcome("submitted")
        saved = task.get("save_as")
        ids = saved.get("save_as_top_fids") if isinstance(saved, dict) else None
        if status == 2:
            if ids is not None and (not isinstance(ids, list) or len(ids) != expected
                                    or not all(isinstance(fid, str) and fid for fid in ids)
                                    or len(set(ids)) != expected):
                return Outcome("unknown", "service")
            return Outcome("saved", roots=roots)
        if status == 3:
            if ids:
                return Outcome("unknown", "service")
            return Outcome("failed", _reason(task))
        if status not in (0, 1):
            return Outcome("submitted")
    return Outcome("submitted", roots=roots)
