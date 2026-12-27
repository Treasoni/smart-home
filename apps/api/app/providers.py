"""Search explicitly configured MacCMS and PanSou APIs. Never fetch result URLs."""
import asyncio
import ipaddress
import json
import re
import unicodedata
from contextlib import nullcontext
from urllib.parse import SplitResult, unquote, urlsplit

import httpx2 as httpx

from .media_types import Choice, Selection, Source
from .settings import setting

MAX_BYTES = 1024 * 1024
MAX_CMS = 4
DRIVES = {
    "baidu": ("百度网盘", {"pan.baidu.com", "yun.baidu.com"}),
    "quark": ("夸克网盘", {"pan.quark.cn"}),
    "aliyun": ("阿里云盘", {"www.alipan.com", "alipan.com", "www.aliyundrive.com", "aliyundrive.com"}),
    "115": ("115 网盘", {"115.com", "115cdn.com", "anxia.com", "www.115.com"}),
}
_FAILURES = (OSError, ValueError, RecursionError, httpx.HTTPError, httpx.InvalidURL)
Ranked = tuple[int, Choice]


def _text(value: object) -> str:
    if not isinstance(value, str) or re.search(r"[\ud800-\udfff]", value):
        return ""
    return value.strip()


def _label(value: object) -> str:
    text = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", _text(value)[:256])
    return " ".join(text.split())[:100]


def _normal(text: str) -> str:
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).casefold())


def _score(selection: Selection, name: str, year: str = "") -> int:
    title = _normal(name)
    targets = {_normal(selection.title), _normal(selection.original)} - {""}
    if not any(target in title for target in targets):
        return 0
    years = [year] if year else re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", name)
    date = 0 if not years or not selection.year else (2 if selection.year in years else -2)
    return 4 + date + (title in targets)


def _result(matches: list[Ranked], limit: int) -> Source:
    items = {}
    for _, choice in sorted(matches, key=lambda pair: -pair[0]):
        items.setdefault(choice.url, choice)
        if len(items) == limit:
            break
    return Source(status="found" if items else "empty", items=list(items.values()))


def _endpoint(value: str) -> httpx.URL:
    endpoint = httpx.URL(value)
    if (endpoint.scheme not in ("http", "https") or not endpoint.host
            or endpoint.userinfo or endpoint.fragment):
        raise ValueError("Invalid endpoint")
    return endpoint


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(5, connect=2), trust_env=False, follow_redirects=False,
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
    )


async def _json(client: httpx.AsyncClient, method: str, url: httpx.URL, **kwargs) -> dict:
    async with client.stream(method, url, **kwargs) as response:
        if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("Unexpected response")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > MAX_BYTES:
                raise ValueError("Oversized response")
            body.extend(chunk)
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("Invalid response")
    return payload


def _link(raw: str) -> SplitResult | None:
    if not raw or len(raw) > 4096 or re.search(r'[\x00-\x20\x7f\\<>"\s]', raw):
        return None
    try:
        url = urlsplit(raw)
        if (url.scheme in ("http", "https") and url.hostname and "@" not in url.netloc
                and url.netloc.isascii() and "%" not in url.netloc and url.port != 0):
            return url
    except ValueError:
        pass
    return None


def share_link(address: str, drive: str) -> SplitResult | None:
    url = _link(address)
    if (url and url.scheme == "https" and url.netloc.lower() in DRIVES[drive][1]
            and re.fullmatch(r"/s/[a-zA-Z0-9_-]{1,128}/?", url.path)):
        return url
    return None


def _direct(raw: str, endpoint: httpx.URL) -> bool:
    url = _link(raw)
    if not url or not url.path.lower().endswith((".mp4", ".webm", ".m3u8")):
        return False
    # Only the explicitly configured CMS origin may serve local media.
    default = 443 if url.scheme == "https" else 80
    if (url.scheme == endpoint.scheme and url.hostname == endpoint.host
            and (url.port or default) == (endpoint.port or default)):
        return True
    # A result is a client-side video candidate, never a server-side proxy target.
    host = url.hostname.rstrip(".")
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        # Exclude local and abbreviated numeric addresses recognized by browsers.
        return bool(re.fullmatch(r"[a-z0-9.-]+\.[a-z][a-z0-9-]*", host)) and not host.endswith(
            (".localhost", ".local", ".internal")
        )


_HEIGHTS = {"8k": 4320, "4k": 2160, "uhd": 2160, "fhd": 1080}
_QUALITY = re.compile(
    r"(?<![a-z0-9])(?:(8k|4k|uhd|fhd)|"
    r"(4320|2160|1440|1080|720|480|360)p|"
    r"(?:7680|4096|3840|2560|1920|1280|854|640)\s*[x×]\s*(4320|2160|1440|1080|720|480|360)p?)"
    r"(?![a-z0-9])", re.I,
)


def _quality(*hints: str, fallback: int | None = None) -> int | None:
    """Prefer the most specific hint. Multiple grades in one label are ambiguous."""
    for hint in hints:
        grades = {_HEIGHTS[alias.lower()] if alias else int(pixels or height)
                  for alias, pixels, height in _QUALITY.findall(unicodedata.normalize("NFKC", hint))}
        if grades:
            return grades.pop() if len(grades) == 1 else None
    return fallback


def _streams(row: dict, selection: Selection, number: int, endpoint: httpx.URL) -> list[Ranked]:
    title = _label(row.get("vod_name"))
    year = str(row.get("vod_year", ""))
    year = year if re.fullmatch(r"[0-9]{4}", year) else ""
    score = _score(selection, title, year)
    if not score:
        return []
    label = f"{title} ({year})" if year else title
    matches = []
    lines = _text(row.get("vod_play_from")).split("$$$", 8)
    notes = []
    for key in ("vod_resolution", "vod_quality"):
        raw = row.get(key)
        value = str(raw) if type(raw) is int else _label(raw)
        notes.append(value + "p" if re.fullmatch(r"4320|2160|1440|1080|720|480|360", value) else value)
    notes.append(_label(row.get("vod_remarks")))
    for line, group in enumerate(_text(row.get("vod_play_url")).split("$$$", 8)[:8], 1):
        hint = _label(lines[line - 1]) if line <= len(lines) else ""
        quality = _quality(hint, *notes, title)
        for entry in group.split("#", 200)[:200]:
            episode, _, address = entry.partition("$")
            if entry.startswith(("http://", "https://")):
                episode, address = "", entry
            address = address.strip()
            if _direct(address, endpoint):
                episode = _label(episode) or "正片"
                matches.append((score, Choice(
                    label=f"{label} · {episode}", url=address,
                    provider=f"在线源 {number} · 线路 {line}",
                    quality=_quality(episode, unquote(urlsplit(address).path), fallback=quality),
                )))
    return matches


async def _cms_rows(client: httpx.AsyncClient, url: httpx.URL, **params) -> list[dict]:
    payload = await _json(client, "GET", url.copy_merge_params(params))
    rows = payload.get("list")
    if payload.get("code", 1) not in (1, "1") or not isinstance(rows, list):
        raise ValueError("Invalid CMS response")
    return [row for row in rows[:50] if isinstance(row, dict)]


def _without_credentials(matches: list[Ranked], secrets: list[str]) -> list[Ranked]:
    # A provider may echo server-only credentials as part of its result.
    if not secrets:
        return matches
    return [
        (score, item) for score, item in matches
        if not any(key in unquote(item.url) or key in item.label or key in item.code for key in secrets)
    ]


async def _cms(address: str, selection: Selection, number: int, *, read_rows=None, timeout=7) -> list[Ranked] | None:
    matches = []
    secrets = []
    try:
        # The household reader creates its own IP-pinned transport. Don't
        # construct a redundant TLS client for every concurrent lookup.
        async with asyncio.timeout(timeout), (nullcontext() if read_rows else _client()) as client:
            url = _endpoint(address)
            secrets = [
                value for key, value in url.params.multi_items()
                if value and re.search(r"key|token|auth|secret|pass|pwd|sign|cookie|credential", key, re.I)
            ]
            read = read_rows or _cms_rows
            rows = await read(client, url, ac="list", wd=selection.title)
            missing = {}
            for row in rows:
                title = _label(row.get("vod_name"))
                if not _score(selection, title):
                    continue
                if _text(row.get("vod_play_url")):
                    matches.extend(_streams(row, selection, number, url))
                else:
                    key = str(row.get("vod_id", ""))
                    if re.fullmatch(r"[1-9][0-9]{0,17}", key):
                        missing[key] = row
            if missing:
                ids = ",".join(missing)
                for row in await read(client, url, ac="detail", ids=ids):
                    original = missing.get(str(row.get("vod_id", "")))
                    if original:
                        matches.extend(_streams(original | row, selection, number, url))
    except _FAILURES:
        return _without_credentials(matches, secrets) or None
    return _without_credentials(matches, secrets)


async def search_online(selection: Selection) -> Source:
    configured = re.split(r"[,\n]", setting("TVBOX_API_URL"))
    urls = list(dict.fromkeys(item.strip() for item in configured if item.strip()))
    if not urls:
        return Source(status="unconfigured")
    groups = await asyncio.gather(*(
        _cms(address, selection, i) for i, address in enumerate(urls[:MAX_CMS], 1)
    ))
    if all(group is None for group in groups):
        return Source(status="error")
    matches = [match for group in groups if group for match in group]
    return _result(matches, 200 if selection.kind == "tv" else 20)


def _drive_matches(selection: Selection, groups: dict, token: str) -> list[Ranked]:
    matches = []
    for key, (name, _) in DRIVES.items():
        entries = groups.get(key, [])
        if not isinstance(entries, list):
            continue
        shares = {}
        for row in entries[:100]:
            if not isinstance(row, dict):
                continue
            address = _text(row.get("url"))
            url = share_link(address, key)
            if not url:
                continue
            label = _label(row.get("note")) or "网盘分享"
            code = _text(row.get("password"))
            if token and (token in unquote(address) or token in label or token in code):
                continue
            # Match duplicate shares even if tracking parameters or access codes differ.
            share = url.path.rstrip("/")
            score = _score(selection, label)
            if share not in shares or score > shares[share][0]:
                shares[share] = (score, Choice(
                    label=label, url=address, provider=name,
                    code=code if re.fullmatch(r"[a-zA-Z0-9]{1,16}", code) else "",
                ))
        # Avoid allowing one large result group to crowd out the other drives.
        matches.extend(sorted(shares.values(), key=lambda pair: -pair[0])[:8])
    return matches


async def search_drives(selection: Selection) -> Source:
    base = setting("PANSOU_URL").strip().rstrip("/")
    if not base:
        return Source(status="unconfigured")
    token = setting("PANSOU_TOKEN").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    query = {"kw": selection.title, "res": "merge", "cloud_types": list(DRIVES)}
    try:
        url = _endpoint(base + "/api/search")
        if url.query:
            raise ValueError("Expected a base URL")
        async with asyncio.timeout(7), _client() as client:
            payload = await _json(client, "POST", url, headers=headers, json=query)
        data = payload.get("data", payload)
        if payload.get("code", 0) not in (0, 200) or not isinstance(data, dict):
            raise ValueError("Invalid search response")
        groups = data.get("merged_by_type", {} if data.get("total") == 0 else None)
        if not isinstance(groups, dict):
            raise ValueError("Invalid search results")
        return _result(_drive_matches(selection, groups, token), 8 * len(DRIVES))
    except _FAILURES:
        return Source(status="error")
