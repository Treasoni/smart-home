"""Shared metadata validation and MacCMS matching for the household wall."""
import asyncio
import ipaddress
import json
import re
import unicodedata
from urllib.parse import SplitResult, unquote, urljoin, urlsplit

import httpx2 as httpx

from .media_types import Choice, Selection, Source

MAX_BYTES = 1024 * 1024
MAX_CMS = 4
VIDEO_EXTENSIONS = (".mp4", ".webm", ".m3u8", ".m4v", ".mov", ".mkv", ".ts")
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


def ascii_host(address: str) -> str:
    if not address.isprintable() or re.search(r'[\s\\<>"\ud800-\udfff]', address):
        raise ValueError
    url = urlsplit(address)
    if not url.netloc.isascii():
        if not url.hostname or "@" in url.netloc or "%" in url.netloc:
            raise ValueError
        host = url.hostname.encode("idna").decode("ascii")
        if not re.fullmatch(r"[a-z0-9.-]+", host, re.I):
            raise ValueError
        address = url._replace(netloc=host + (f":{url.port}" if url.port is not None else "")).geturl()
    return address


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
    if not url or not url.path.lower().endswith(VIDEO_EXTENSIONS):
        return False
    # Only the explicitly configured CMS origin may serve local media.
    default = 443 if url.scheme == "https" else 80
    if (url.scheme == endpoint.scheme and url.hostname == endpoint.host
            and (url.port or default) == (endpoint.port or default)):
        return True
    # Client candidate only. A server relay must independently validate and pin its destination.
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
            if entry.startswith(("http://", "https://", "/", "./", "../")):
                episode, address = "", entry
            address = address.strip()
            # Resolve same-origin paths only. A new authority must declare its protocol.
            if address.startswith("//"):
                continue
            if address.startswith(("/", "./", "../")) and address.isprintable() and "\\" not in address:
                try:
                    address = urljoin(str(endpoint), address)
                except ValueError:
                    continue
            if not address.isascii():
                try:
                    address = ascii_host(address)
                except ValueError:
                    continue
            if _direct(address, endpoint):
                episode = _label(episode) or "正片"
                matches.append((score, Choice(
                    label=f"{label} · {episode}", url=address,
                    provider=f"在线源 {number} · 线路 {line}",
                    quality=_quality(episode, unquote(urlsplit(address).path), fallback=quality),
                )))
    return matches


def _without_credentials(matches: list[Ranked], secrets: list[str]) -> list[Ranked]:
    # A provider may echo server-only credentials as part of its result.
    if not secrets:
        return matches
    return [
        (score, item) for score, item in matches
        if not any(key in unquote(item.url) or key in item.label for key in secrets)
    ]


async def _cms(address: str, selection: Selection, number: int, *, read_rows, timeout=7) -> list[Ranked] | None:
    matches = []
    secrets = []
    try:
        # Use the household reader's IP-pinned transport for every CMS lookup.
        async with asyncio.timeout(timeout):
            url = _endpoint(address)
            secrets = [
                value for key, value in url.params.multi_items()
                if value and re.search(r"key|token|auth|secret|pass|pwd|sign|cookie|credential", key, re.I)
            ]
            rows = await read_rows(None, url, ac="list", wd=selection.title)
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
                for row in await read_rows(None, url, ac="detail", ids=ids):
                    original = missing.get(str(row.get("vod_id", "")))
                    if original:
                        matches.extend(_streams(original | row, selection, number, url))
    except _FAILURES:
        return _without_credentials(matches, secrets) or None
    return _without_credentials(matches, secrets)
