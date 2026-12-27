"""Save one authorized Baidu web share with the user's server-side session."""
import asyncio
import json
import re

import httpx2

from .transfer_types import Account, Outcome, Reason, Share, read_json, root_names

_ORIGIN = "https://pan.baidu.com"
_WEB = {"app_id": "250528", "channel": "chunlei", "web": "1", "clienttype": "0"}
_PAGE_SIZE = 100
_MAX_ROOTS = 1000
_REJECTIONS: dict[int, Reason] = {
    -6: "auth", 112: "auth", -9: "code", 200025: "code", -12: "expired",
    -62: "blocked", 8001: "blocked", -30: "conflict", -8: "conflict",
    -10: "limit", 13072: "limit", 13073: "limit", 13045: "invalid", 2: "invalid", 4: "service",
}


class _Refused(Exception):
    def __init__(self, reason: Reason):
        self.reason = reason


def _session(credential: str) -> str:
    # BDCLND is specific to one share, never reuse it for the next selection.
    if not credential.isascii() or not credential.isprintable():
        raise _Refused("auth")
    pairs = [pair.strip() for pair in credential.split(";") if pair.strip()]
    if not any(re.fullmatch(r"BDUSS=.+", pair) for pair in pairs):
        raise _Refused("auth")
    return "; ".join(pair for pair in pairs if not pair.startswith("BDCLND="))


def _check_http(response: httpx2.Response) -> None:
    if response.status_code == 401:
        raise _Refused("auth")
    if response.status_code in (403, 406, 429):
        raise _Refused("blocked")
    if response.status_code in (400, 409, 413):
        raise _Refused({400: "invalid", 409: "conflict", 413: "limit"}[response.status_code])


async def _data(response: httpx2.Response) -> dict:
    _check_http(response)
    data = await read_json(response)
    if data.get("vcode_str") or data.get("vcode_img"):
        raise _Refused("blocked")
    errno = data.get("errno")
    if type(errno) is not int:
        raise ValueError
    if errno in _REJECTIONS:
        raise _Refused(_REJECTIONS[errno])
    if errno == 12:
        count, limit = data.get("target_file_nums"), data.get("target_file_nums_limit")
        if type(count) is int and type(limit) is int and count > limit:
            raise _Refused("limit")
    return data


def _id(value: object) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,19}", str(value)):
        raise ValueError
    return int(str(value))


async def _token(client: httpx2.AsyncClient, headers: dict) -> str:
    auth = await _data(await client.get(
        _ORIGIN + "/api/gettemplatevariable", params={**_WEB, "fields": '["bdstoken"]'}, headers=headers,
    ))
    result = auth.get("result")
    token = result.get("bdstoken") if isinstance(result, dict) else None
    if auth["errno"] or not isinstance(token, str) or not token:
        raise _Refused("auth")
    return token


async def _metadata(client: httpx2.AsyncClient, share: Share, headers: dict) -> tuple[str, int, int]:
    token = await _token(client, headers)
    if share.code:
        response = await client.post(
            _ORIGIN + "/share/verify", headers=headers,
            params={**_WEB, "surl": share.share_id[1:], "bdstoken": token},
            data={"pwd": share.code, "vcode": "", "vcode_str": ""},
        )
        verification = await _data(response)
        ticket = verification.get("randsk") or response.cookies.get("BDCLND")
        if verification["errno"] or not isinstance(ticket, str) or not re.fullmatch(r"[\w%+./=~-]+", ticket, re.ASCII):
            raise _Refused("service")
        headers["Cookie"] += "; BDCLND=" + ticket

    # Read the page's embedded JSON only. Never execute scripts or follow redirects.
    page = await client.get(_ORIGIN + "/s/" + share.share_id, headers=headers)
    _check_http(page)
    if page.status_code == 404:
        raise _Refused("expired")
    if not share.code and page.headers.get("location", "").startswith(("/share/init?", _ORIGIN + "/share/init?")):
        raise _Refused("code")
    if page.status_code != 200 or len(page.content) > 2 * 1024 * 1024:
        raise ValueError
    if "platform-non-found" in page.text or "error-404" in page.text:
        raise _Refused("expired")
    marker = re.search(r"\blocals\.mset\(\s*(?=\{)", page.text)
    if not marker:
        raise ValueError
    meta, _ = json.JSONDecoder().raw_decode(page.text, marker.end())
    if meta.get("loginstate") in (0, "0"):
        raise _Refused("auth")
    return token, _id(meta.get("shareid")), _id(meta.get("share_uk"))


async def _listing(client: httpx2.AsyncClient, headers: dict, token: str, *,
                   share: Share | None = None, directory: str = "") -> list[dict]:
    """Read one complete share folder or destination, checking pagination and IDs."""
    params = {**_WEB, "bdstoken": token, "num": _PAGE_SIZE}
    if share:
        params.update(web="5", shorturl=share.share_id[1:], root=int(not directory))
    if directory:
        params["dir"] = directory
    entries = {}
    expected = None
    required = False
    for page in range(1, _MAX_ROOTS // _PAGE_SIZE + 2):
        listing = await _data(await client.get(
            _ORIGIN + ("/share/list" if share else "/api/list"), headers=headers,
            params={**params, "page": page},
        ))
        rows = listing.get("list")
        if listing["errno"] or not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError
        if required and not rows:
            raise ValueError
        if "total" in listing:
            total = listing["total"]
            if type(total) is not int or total < 0 or (expected is not None and expected != total):
                raise ValueError
            if total > _MAX_ROOTS:
                raise _Refused("limit")
            expected = total
        if len(rows) > _PAGE_SIZE:
            raise ValueError
        for row in rows:
            fid = _id(row.get("fs_id"))
            if fid in entries:
                raise ValueError
            entries[fid] = row
        if len(entries) > _MAX_ROOTS:
            raise _Refused("limit")
        more = listing.get("has_more", listing.get("hasmore"))
        if more not in (None, 0, 1, "0", "1"):
            raise ValueError
        required = more in (1, "1")
        # If the endpoint has no pagination flag we probe after a full page.
        end = len(entries) == expected if expected is not None else len(rows) < _PAGE_SIZE
        if more in (0, "0") or (more is None and end):
            if expected is not None and len(entries) != expected:
                raise ValueError
            return list(entries.values())
        if not rows or (expected is not None and len(entries) >= expected):
            raise ValueError
    raise _Refused("limit")


async def _roots(client: httpx2.AsyncClient, share: Share, headers: dict, token: str) -> tuple[list[int], tuple[str, ...]]:
    rows = await _listing(client, headers, token, share=share)
    if not rows:
        raise _Refused("empty")
    return [_id(row["fs_id"]) for row in rows], root_names(row.get("server_filename") for row in rows)


def _outcome(data: dict, destination: str, count: int, expected: tuple[str, ...]) -> Outcome:
    info = data.get("info")
    if isinstance(info, list) and info:
        if not all(isinstance(item, dict) for item in info):
            raise ValueError
        if all(item.get("errno") in (-30, -8) for item in info) and len(info) == count:
            return Outcome("failed", "conflict")
        if any(type(item.get("errno", 0)) is not int or item.get("errno", 0) != 0 for item in info):
            return Outcome("unknown", "service")
    if data["errno"]:
        return Outcome("unknown", "service")
    if info is None or info == []:
        return Outcome("submitted", roots=expected)
    if not isinstance(info, list) or len(info) != count:
        return Outcome("unknown", "service")
    # Require an explicit destination path and a distinct saved id for every root.
    prefix = destination.rstrip("/") + "/"
    saved = set()
    names = []
    for item in info:
        path = item.get("path")
        if not isinstance(path, str) or not path.startswith(prefix):
            return Outcome("unknown", "service")
        names.append(path[len(prefix):])
        file_id = item.get("fsid", item.get("fs_id"))
        if file_id is not None:
            identifier = _id(file_id)
            if identifier in saved:
                return Outcome("unknown", "service")
            saved.add(identifier)
    roots = root_names(names)
    if not roots:
        return Outcome("unknown", "service")
    if data.get("task_id") or data.get("taskid") or data.get("show_msg") or len(saved) != count:
        return Outcome("submitted", roots=roots)
    return Outcome("saved", roots=roots)


async def transfer(client: httpx2.AsyncClient, share: Share, account: Account) -> Outcome:
    if not re.fullmatch(r"1[a-zA-Z0-9_-]{1,64}", share.share_id):
        return Outcome("failed", "invalid")
    if share.code and not re.fullmatch("[a-zA-Z0-9]{4}", share.code):
        return Outcome("failed", "code")
    path = account.destination
    if (not path.startswith("/") or not path.isprintable() or "\\" in path or "//" in path
            or any(part in (".", "..") for part in path.split("/"))):
        return Outcome("failed", "destination")
    writing = False
    try:
        headers = {"Cookie": _session(account.credential), "Referer": _ORIGIN + "/s/" + share.share_id}
        async with asyncio.timeout(55):
            token, share_id, owner = await _metadata(client, share, headers)
            ids, names = await _roots(client, share, headers, token)
        writing = True
        result = await _data(await client.post(
            _ORIGIN + "/share/transfer", headers=headers,
            params={**_WEB, "shareid": share_id, "from": owner, "bdstoken": token, "ondup": "fail", "async": 1},
            data={"fsidlist": json.dumps(ids, separators=(",", ":")), "path": path},
        ))
        return _outcome(result, path, len(ids), names)
    except _Refused as exc:
        return Outcome("failed", exc.reason)
    except (httpx2.HTTPError, OSError):
        return Outcome("unknown" if writing else "failed", "network")
    except (ValueError, RecursionError, httpx2.InvalidURL, httpx2.CookieConflict):
        return Outcome("unknown" if writing else "failed", "service")
