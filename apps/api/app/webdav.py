"""Read-only access within each drive's configured WebDAV directory."""
import asyncio
import hashlib
import re
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

import httpx2

from .settings import setting
from .transfer_types import Drive, name_key, root_names

PATHS = {"115": "PAN115_DAV_PATH", "quark": "QUARK_DAV_PATH", "baidu": "BAIDU_DAV_PATH"}
VIDEO = (".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mov", ".ts", ".m2ts", ".mts",
         ".mpg", ".mpeg", ".wmv", ".flv", ".rmvb", ".3gp")
MAX_XML_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 8192
MAX_DIRECTORIES = 64
MAX_DEPTH = 6
PROPFIND = b'<propfind xmlns="DAV:"><prop><resourcetype/></prop></propfind>'
DAV = "{DAV:}"


class AccessDenied(ValueError):
    """The selected account or path is no longer authorized."""


class InvalidRange(ValueError):
    """Only one byte range may be read at a time."""


def _parts(path: str, *, absolute: bool) -> tuple[str, ...]:
    if not isinstance(path, str) or len(path) > 4096 or path.startswith("/") != absolute:
        raise ValueError("Invalid WebDAV path")
    if absolute and path == "/":
        return ()
    if absolute:
        path = path[1:].removesuffix("/")
    parts = tuple(path.split("/"))
    if not all(root_names([part]) for part in parts):
        raise ValueError("Invalid WebDAV path component")
    return parts


def _reference(value: str) -> tuple[httpx2.URL | None, tuple[str, ...]]:
    # Validate before URL normalization can collapse dot segments or strip controls.
    if (not value.isprintable() or value != value.strip() or value.startswith("//")
            or re.search(r"[?#\\]|%(?:2f|5c|(?![0-9a-f]{2}))", value, re.I)):
        raise ValueError("Invalid WebDAV URL")
    ref = urlsplit(value)
    origin = None
    if ref.scheme or ref.netloc:
        if (ref.scheme not in ("http", "https") or not ref.hostname or ref.port == 0
                or "@" in ref.netloc or any(c.isspace() for c in ref.netloc)):
            raise ValueError("Invalid WebDAV authority")
        try:
            origin = httpx2.URL(f"{ref.scheme}://{ref.netloc}")
        except httpx2.InvalidURL:
            raise ValueError("Invalid WebDAV origin") from None
    return origin, _parts(unquote(ref.path, errors="strict"), absolute=True)


class _Tree(ET.TreeBuilder):
    """Accept small DAV property trees without DTDs or entity declarations."""
    depth = 0
    nodes = 0

    def doctype(self, *args):
        raise ValueError("Unexpected WebDAV document type")

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 12 or self.nodes > MAX_ITEMS * 8 + 32:
            raise ValueError("Oversized WebDAV document")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _listing(body: bytearray, origin: httpx2.URL, parent: tuple[str, ...]) -> dict[str, bool]:
    try:
        root = ET.fromstring(body, parser=ET.XMLParser(target=_Tree()))
    except (ET.ParseError, LookupError):
        raise ValueError("Invalid WebDAV document") from None
    if root.tag != DAV + "multistatus":
        raise ValueError("Expected WebDAV multistatus")
    entries = {}
    seen = set()
    found_parent = False
    for row in root:
        if row.tag == DAV + "responsedescription":
            continue
        if row.tag != DAV + "response":
            raise ValueError("Unexpected WebDAV entry")
        hrefs = row.findall(DAV + "href")
        props = row.findall(DAV + "propstat")
        if len(hrefs) != 1 or len(hrefs[0]) or len(props) != 1 or row.find(DAV + "status") is not None:
            raise ValueError("Invalid WebDAV response")
        status = props[0].findtext(DAV + "status", "")
        types = props[0].findall(f"{DAV}prop/{DAV}resourcetype")
        if not re.fullmatch(r"HTTP/\d(?:\.\d)? 200(?: .*)?", status.strip()) or len(types) != 1:
            raise ValueError("Incomplete WebDAV properties")
        is_dir = types[0].find(DAV + "collection") is not None
        href = hrefs[0].text or ""
        if len(types[0]) != int(is_dir) or (href.endswith("/") and not is_dir):
            raise ValueError("Unsupported WebDAV resource")
        host, parts = _reference(href)
        if host is not None and host != origin:
            raise ValueError("Cross-origin WebDAV resource")
        if parts == parent and is_dir and not found_parent:
            found_parent = True
            continue
        if not parts or parts[:-1] != parent or name_key(parts[-1]) in seen:
            raise ValueError("Ambiguous or out-of-scope WebDAV resource")
        seen.add(name_key(parts[-1]))
        entries[parts[-1]] = is_dir
    if not found_parent:
        raise FileNotFoundError("Missing WebDAV directory")
    return entries


def _connection() -> tuple[httpx2.URL, tuple[str, ...], str, str]:
    user = setting("CINEMA_DAV_USER")
    password = setting("CINEMA_DAV_PASSWORD")
    if not user.strip() or ":" in user or not password.strip() or not (user + password).isprintable():
        raise ValueError("Invalid WebDAV credentials")
    origin, prefix = _reference(setting("CINEMA_DAV_URL"))
    if origin is None:
        raise ValueError("Missing WebDAV origin")
    return origin, prefix, user, password


def configured(drive: Drive) -> bool:
    """Check settings without creating a client or contacting the drive."""
    try:
        _connection()
        _parts(setting(PATHS[drive]), absolute=True)
        return True
    except ValueError:
        return False


class WebDAV:
    def __init__(self, *, transport: httpx2.AsyncBaseTransport | None = None):
        self.paths: dict[Drive, str] = {}
        self._ids: dict[Drive, str] = {}
        self._client: httpx2.AsyncClient | None = None
        try:
            origin, self._prefix, user, password = _connection()
        except ValueError:
            return
        self._origin = origin
        for drive, key in PATHS.items():
            try:
                parts = _parts(setting(key), absolute=True)
            except ValueError:
                continue
            self.paths[drive] = "/" + "/".join(parts)
            raw = "\0".join((str(origin), "/".join(self._prefix), user, drive, self.paths[drive]))
            self._ids[drive] = hashlib.sha256(raw.encode()).hexdigest()
        if self.paths:
            self._client = httpx2.AsyncClient(
                auth=(user, password), transport=transport, follow_redirects=False, trust_env=False,
                headers={"Accept-Encoding": "identity"}, timeout=httpx2.Timeout(10, connect=4),
            )

    def identity(self, drive: Drive) -> str:
        return self._ids.get(drive, "")

    async def close(self):
        if self._client:
            await self._client.aclose()

    def _base(self, drive: Drive) -> tuple[str, ...]:
        if drive not in self.paths:
            raise ValueError("WebDAV drive not configured")
        return self._prefix + _parts(self.paths[drive], absolute=True)

    def _url(self, parts: tuple[str, ...], *, directory: bool = False) -> httpx2.URL:
        # Always rebuild from our own origin and validated components, never follow an href.
        path = "/" + "/".join(parts)
        if directory and parts:
            path += "/"
        return self._origin.copy_with(raw_path=quote(path).encode("ascii"))

    async def _list(self, parts: tuple[str, ...]) -> dict[str, bool]:
        assert self._client is not None
        headers = {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"}
        async with self._client.stream(
            "PROPFIND", self._url(parts, directory=True), headers=headers, content=PROPFIND,
        ) as response:
            if response.status_code in (401, 403):
                raise AccessDenied("WebDAV access denied")
            if response.status_code == 404:
                raise FileNotFoundError("Missing WebDAV directory")
            if response.status_code != 207 or response.headers.get("Content-Encoding", "identity") != "identity":
                raise ValueError("Unexpected WebDAV response")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > MAX_XML_BYTES:
                    raise ValueError("Oversized WebDAV response")
                body.extend(chunk)
        return _listing(body, self._origin, parts)

    async def entries(self, drive: Drive, folder: str = "") -> dict[str, bool]:
        """Exactly one level below a relative folder, with True for directories."""
        parts = self._base(drive) + (_parts(folder, absolute=False) if folder else ())
        async with asyncio.timeout(12):
            entries = await self._list(parts)
        if len(entries) > MAX_ITEMS:
            raise ValueError("WebDAV item limit exceeded")
        return entries

    async def top_names(self, drive: Drive) -> set[str]:
        return set(await self.entries(drive))

    async def discover(self, drive: Drive, roots: tuple[str, ...]) -> list[str]:
        base = self._base(drive)
        if not roots or len(roots) > MAX_ITEMS or root_names(roots) != roots:
            raise ValueError("Invalid WebDAV roots")
        videos = []
        pending = [()]
        directories = items = 0
        async with asyncio.timeout(30):
            while pending:
                path = pending.pop()
                directories += 1
                if directories > MAX_DIRECTORIES or len(path) > MAX_DEPTH:
                    raise ValueError("WebDAV scan limit exceeded")
                entries = await self._list(base + path)
                items += len(entries)
                if items > MAX_ITEMS:
                    raise ValueError("WebDAV item limit exceeded")
                if not path:
                    if not set(roots).issubset(entries):
                        raise FileNotFoundError("Incomplete WebDAV transfer")
                    entries = {name: entries[name] for name in roots}
                for name, is_dir in entries.items():
                    if is_dir:
                        pending.append((*path, name))
                    elif name.lower().endswith(VIDEO):
                        videos.append("/".join((*path, name)))
        if not videos:
            raise FileNotFoundError("No video in WebDAV transfer")
        return sorted(videos)

    async def open_stream(self, drive: Drive, path: str, method: str, byte_range: str | None) -> httpx2.Response:
        parts = self._base(drive) + _parts(path, absolute=False)
        if method not in ("GET", "HEAD") or not path.lower().endswith(VIDEO):
            raise ValueError("Invalid WebDAV playback request")
        headers = {}
        if byte_range is not None:
            if not re.fullmatch(r"bytes=(?:[0-9]{1,20}-[0-9]{0,20}|-[0-9]{1,20})", byte_range):
                raise InvalidRange("Invalid WebDAV byte range")
            headers["Range"] = byte_range
        assert self._client is not None
        request = self._client.build_request(
            method, self._url(parts), headers=headers, timeout=httpx2.Timeout(30, connect=4),
        )
        response = await self._client.send(request, stream=True)
        if 300 <= response.status_code < 400:
            await response.aclose()
            raise ValueError("Unexpected WebDAV redirect")
        return response
