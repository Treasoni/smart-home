"""Save one selected Quark share via a locally authorized web session."""
import asyncio
import re

import httpx2

from .transfer_types import Account, Outcome, Reason, Share, name_key, read_json, root_names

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
    if response.status_code in (400, 401, 403, 404, 409, 413, 429):
        raise _Rejected({401: "auth", 403: "blocked", 409: "conflict", 413: "limit",
                         429: "blocked"}.get(response.status_code, "service"))
    payload = await read_json(response)
    code = payload.get("code")
    if type(code) is int and code != 0:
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


async def _listing(client: httpx2.AsyncClient, path: str, params: dict) -> dict:
    files: dict[str, dict] = {}
    total = None
    for page in range(1, _MAX_PAGES + 1):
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
        if total > _MAX_PAGES * _PAGE_SIZE:
            raise _Rejected("limit")
        if total == 0 and not rows:
            return {}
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


def _names(files: dict) -> set[str]:
    return {name_key(row["file_name"]) for row in files.values()}


async def _contents(client: httpx2.AsyncClient, share: Share, destination: str) -> tuple[dict, tuple[str, ...]]:
    token = await _request(client, "/share/sharepage/token", body={
        "pwd_id": share.share_id, "passcode": share.code,
    })
    source = {
        "pwd_id": share.share_id, "stoken": _token(token["data"].get("stoken")),
        "pdir_fid": "0",
    }
    # Each top-level folder includes its descendants. Never save an incomplete page set.
    files = await _listing(client, "/share/sharepage/detail", {**source, "ver": 2, "force": 0})
    if not files:
        raise _Rejected("empty")
    tokens = [_token(row.get("share_fid_token")) for row in files.values()]
    names = _names(files)
    if len(names) != len(files):
        raise _Rejected("conflict")
    existing = await _listing(client, "/file/sort", {"pdir_fid": destination, "_fetch_sub_dirs": 0})
    if any(row.get("pdir_fid", destination) != destination for row in existing.values()):
        raise _Rejected("destination")
    if names & _names(existing):
        raise _Rejected("conflict")
    body = {**source, "fid_list": list(files), "fid_token_list": tokens}
    return body, root_names(row["file_name"] for row in files.values())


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


async def transfer(client: httpx2.AsyncClient, share: Share, account: Account) -> Outcome:
    """The caller provides a dedicated client. Never repeat an ambiguous save."""
    if not re.fullmatch(r"(?:0|[a-fA-F0-9]{32})", account.destination):
        return Outcome("failed", "destination")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", share.share_id):
        return Outcome("failed", "invalid")
    if not re.fullmatch(r"[a-zA-Z0-9]{0,16}", share.code):
        return Outcome("failed", "code")
    if not re.fullmatch(r"[ -~]+", account.credential) or "=" not in account.credential:
        return Outcome("failed", "auth")
    client.headers.update({
        "Cookie": account.credential, "Origin": "https://pan.quark.cn",
        "Referer": "https://pan.quark.cn/", "Accept": "application/json",
    })
    stage = "failed"
    roots = ()
    try:
        async with asyncio.timeout(40):
            body, names = await _contents(client, share, account.destination)
        stage = "unknown"
        result = await _request(client, "/share/sharepage/save", params={"app": "clouddrive"}, body={
            **body, "to_pdir_fid": account.destination, "scene": "link", "pdir_save_all": False,
        })
        task_id = _identifier(result["data"].get("task_id"))
        stage = "submitted"
        roots = names
        async with asyncio.timeout(12):
            return await _poll(client, task_id, len(body["fid_list"]), roots)
    except _Rejected as error:
        if stage == "submitted":
            return Outcome("submitted", error.reason, roots=roots)
        return Outcome("failed", error.reason)
    except (OSError, httpx2.HTTPError, httpx2.InvalidURL):
        return Outcome(stage, "network", roots=roots)
    except (ValueError, RecursionError):
        return Outcome(stage, "service", roots=roots)
