"""Short-lived, audience-bound media reads. No route accepts a destination URL."""
import asyncio
import re
import secrets
from collections import OrderedDict
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import unquote, urljoin, urlsplit

import httpx2 as httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from . import fnos_proxy, fnos_sites, fnos_tvbox, native, providers, setup

router = APIRouter()
_IDLE = 30 * 60
_MAX_ACTIVE = 12
_MAX_PLAYLIST = 1024**2
_MAX_SEGMENT = 256 * 1024**2
_MAX_VIDEO = 128 * 1024**3
_MAX_URL_BYTES = 16 * 1024**2
_TYPES = {
    "mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "webm": "video/webm",
    "mkv": "video/x-matroska", "ts": "video/mp2t", "m3u8": "application/vnd.apple.mpegurl",
    "m4s": "video/mp4", "aac": "audio/aac", "mp3": "audio/mpeg", "vtt": "text/vtt",
}
_BINARY = set(_TYPES.values()) - {_TYPES["m3u8"]} | {
    "", "application/octet-stream", "binary/octet-stream", "video/x-m4v", "audio/mp4", "application/mp4",
    "video/mpeg", "audio/aacp", "audio/mp2t", "video/mkv",
}
_HEADERS = {
    "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox", "Cross-Origin-Resource-Policy": "same-origin",
}


@dataclass(repr=False)
class Session:
    # One search may contain hundreds of episodes. Keep the next episode
    # available during active playback, with an absolute eight-hour cutoff.
    owner: bytes
    expires: float = field(default_factory=lambda: monotonic() + _IDLE)
    deadline: float = field(default_factory=lambda: monotonic() + 8 * 3600)

    def renew(self):
        self.expires = min(self.deadline, monotonic() + _IDLE)


@dataclass(repr=False)
class Grant:
    session: Session
    url: str
    allow_http: bool
    depth: int = 0
    public_dns: bool = False


class Relay:
    def __init__(self, store, private):
        self.sources = store.values.get("FNOS_ONLINE_CMS")
        self.private = private
        self.entries: OrderedDict[str, Grant] = OrderedDict()
        self.size = 0
        self.active = 0
        self.cleanup_at = monotonic() + _IDLE

    def current(self, store):
        return self is store.online_relay and self.sources == store.values.get("FNOS_ONLINE_CMS")

    def release(self):
        self.active -= 1

    def _save(self, entries):
        now = monotonic()
        if self.cleanup_at <= now:
            self.cleanup_at = now + 60
            for key in [k for k, grant in self.entries.items() if grant.session.expires <= now]:
                self.size -= len(self.entries.pop(key).url.encode())
        self.entries.update(entries)
        self.size += sum(len(entry.url.encode()) for entry in entries.values())
        while len(self.entries) > 32768 or self.size > _MAX_URL_BYTES:
            _, old = self.entries.popitem(last=False)
            self.size -= len(old.url.encode())

    def issue(self, session, url, allow_http, public_dns=False):
        try:
            url = fnos_tvbox._url(url, allow_http=allow_http)
        except ValueError:
            return None
        ext = _extension(url)
        if "." + ext not in providers.VIDEO_EXTENSIONS:
            return None
        key = _key(ext)
        self._save({key: Grant(session, url, allow_http, public_dns=public_dns)})
        return "/api/cinema/relay/" + key

    def _resolve(self, parent, target, allow_http):
        if not target or not target.isprintable() or len(target) > 4096 or "{$" in target:
            raise ValueError
        url = fnos_tvbox._url(urljoin(parent, target), allow_http=allow_http)
        if self._private(url):
            raise ValueError
        return url

    def _private(self, text):
        decoded = unquote(text)
        return any(key in decoded for key in self.private)

    def playlist(self, entry, parent, body):
        """Grant each distinct HLS resource locally, including renditions and maps."""
        pending = {}
        paths = {}
        size = count = 0

        def child(target, *, playlist=False, init=False):
            nonlocal size, count
            address = self._resolve(parent, target, entry.allow_http)
            count += 1
            size += len(address.encode())
            if count > 4096 or size > 2 * _MAX_PLAYLIST or (playlist and entry.depth >= 3):
                raise ValueError
            ext = _extension(address)
            if playlist:
                ext = "m3u8"
            elif init:
                ext = "m4s"
            elif ext not in ("mp4", "m4s", "aac", "mp3", "vtt"):
                ext = "ts"
            # An implicit EXT-X-BYTERANGE offset continues the previous URI.
            # Keep that identity within this manifest only.
            if (address, ext) not in paths:
                key = _key(ext)
                pending[key] = Grant(entry.session, address, entry.allow_http, entry.depth + 1, entry.public_dns)
                paths[address, ext] = "/api/cinema/relay/" + key
            return paths[address, ext]

        lines = body.decode("utf-8-sig").splitlines()
        if not lines or lines[0].strip() != "#EXTM3U":
            raise ValueError
        output = ["#EXTM3U"]
        variant = False
        for line in lines[1:]:
            line = line.strip()
            if not line:
                continue
            if not line.isprintable() or len(line) > 8192:
                raise ValueError
            if not line.startswith("#"):
                output.append(child(line, playlist=variant))
                variant = False
                continue
            tag, _, data = line.partition(":")
            if tag == "#EXTINF":
                line = "#EXTINF:" + data.partition(",")[0] + ","
            elif tag in ("#EXT-X-MEDIA", "#EXT-X-I-FRAME-STREAM-INF", "#EXT-X-MAP", "#EXT-X-STREAM-INF"):
                line = tag + ":" + _attributes(data, tag, child)
                if tag == "#EXT-X-STREAM-INF":
                    variant = True
            elif tag == "#EXT-X-KEY" and data == "METHOD=NONE":
                continue
            elif tag not in _TAGS:
                if tag.startswith("#EXT-X-"):
                    raise ValueError
                continue  # Omit all comments, including metadata and custom player commands.
            elif _URI.search(data):
                raise ValueError
            if "://" in line or "{$" in line or self._private(line):
                raise ValueError
            output.append(line)
        if variant or not pending:
            raise ValueError
        self._save(pending)
        return "\n".join(output) + "\n"


_TAGS = {
    "#EXT-X-VERSION", "#EXT-X-PLAYLIST-TYPE", "#EXT-X-TARGETDURATION", "#EXT-X-MEDIA-SEQUENCE",
    "#EXT-X-DISCONTINUITY-SEQUENCE", "#EXT-X-ENDLIST", "#EXT-X-I-FRAMES-ONLY", "#EXT-X-INDEPENDENT-SEGMENTS",
    "#EXT-X-START", "#EXT-X-BYTERANGE", "#EXT-X-DISCONTINUITY", "#EXT-X-PROGRAM-DATE-TIME",
    "#EXT-X-GAP", "#EXT-X-BITRATE",
}
_URI = re.compile(r"URI\s*=", re.I)
_ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^",\s]+)(?:,|$)')


def _attributes(data, tag, child):
    pos = 0
    attrs = {}
    while pos < len(data):
        match = _ATTRIBUTE.match(data, pos)
        if (not match or match[1] in attrs or (match[1] != "URI" and match[1].endswith("URI"))
                or _URI.search(match[2])):
            raise ValueError
        attrs[match[1]] = match[2]
        pos = match.end()
    if "URI" in attrs:
        uri = attrs["URI"]
        if tag == "#EXT-X-STREAM-INF" or not uri.startswith('"'):
            raise ValueError
        init = tag == "#EXT-X-MAP"
        attrs["URI"] = '"' + child(uri[1:-1], playlist=not init, init=init) + '"'
    elif tag not in ("#EXT-X-MEDIA", "#EXT-X-STREAM-INF"):
        raise ValueError
    return ",".join(f"{key}={value}" for key, value in attrs.items())


def _extension(url):
    return urlsplit(url).path.rpartition(".")[-1].lower()


def _key(ext):
    return secrets.token_hex(16) + "." + ext


def _requested(request, limit):
    values = request.headers.getlist("range")
    if not values:
        return ""
    if len(values) == 1:
        match = re.fullmatch(r"bytes=([0-9]{0,12})-([0-9]{0,12})", values[0])
        if match and (match[1] or match[2]):
            # The containing file may be a full-length movie. Only the bytes
            # transferred for a single HLS fragment must fit the segment cap.
            if not match[1]:
                if 0 < int(match[2]) <= limit:
                    return values[0]
            else:
                start = int(match[1])
                if not match[2] and start < _MAX_VIDEO:
                    return values[0]  # The length of an open range is checked on receipt.
                if match[2] and start <= int(match[2]) < min(start + limit, _MAX_VIDEO):
                    return values[0]
    raise HTTPException(416, "不支持此播放范围")


def _response_range(response, requested, limit):
    headers = dict(_HEADERS)
    start = 0
    length = response.headers.get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,12}", length) or not 0 < int(length) <= limit:
            raise ValueError
        length = int(length)
    if response.status_code == 206:
        match = re.fullmatch(r"bytes ([0-9]{1,12})-([0-9]{1,12})/([0-9]{1,12})",
                             response.headers.get("content-range", ""))
        if not match or not requested:
            raise ValueError
        start, end, size = map(int, match.groups())
        left, right = requested[6:].split("-")
        if (not 0 <= start <= end < size <= _MAX_VIDEO or end - start + 1 > limit
                or start != (int(left) if left else max(0, size - int(right)))
                or (left and right and end > int(right)) or (length and length != end - start + 1)):
            raise ValueError
        length = end - start + 1
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    elif response.status_code == 416:
        raise HTTPException(416, "播放位置超出文件范围")
    elif response.status_code != 200 or "content-range" in response.headers:
        raise ValueError
    if length:
        headers["Content-Length"] = str(length)
    if response.status_code == 206 or response.headers.get("accept-ranges") == "bytes":
        headers["Accept-Ranges"] = "bytes"
    return headers, start, length


async def _open(stack, relay, entry, requested, current):
    stack = await stack.enter_async_context(AsyncExitStack())
    url = entry.url
    for _ in range(4):
        origin = urlsplit(url)
        host = origin.hostname
        port = origin.port or (443 if origin.scheme == "https" else 80)
        ip = await fnos_sites._resolve(host, port, public_dns=entry.public_dns)
        if not current():
            raise ValueError
        target = httpx.URL(url).copy_with(host=ip)
        headers = {"Host": origin.netloc, "Accept-Encoding": "identity"}
        if requested:
            headers["Range"] = requested
        # Each hop uses a new cookie jar. No inbound credentials, headers or proxy
        # environment can reach an origin. HTTPS CONNECT targets the checked IP.
        proxy = fnos_proxy.proxy() if origin.scheme == "https" else ""
        client = await stack.enter_async_context(httpx.AsyncClient(
            timeout=httpx.Timeout(15, connect=4), proxy=proxy or None, trust_env=False,
            headers=headers, follow_redirects=False,
        ))
        response = await stack.enter_async_context(client.stream(
            "GET", target, extensions={"sni_hostname": host},
        ))
        if response.status_code not in (301, 302, 303, 307, 308):
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError
            return url, response
        await stack.aclose()
        url = relay._resolve(url, response.headers.get("location", ""), origin.scheme == "http")
    raise ValueError


def _media_header(prefix, ext, partial):
    # A URL suffix or upstream MIME alone is insufficient. A browser may probe
    # only bytes 0-1, or start a seek halfway through a media segment.
    if len(prefix) < 8:
        return partial and not prefix.lstrip().startswith((b"<", b"{", b"[", b"#"))
    if ext == "vtt":
        return prefix.removeprefix(b"\xef\xbb\xbf").startswith(b"WEBVTT")
    return (prefix[4:8] in (b"ftyp", b"styp", b"moov", b"moof", b"mdat", b"sidx", b"free", b"wide", b"emsg")
            or prefix.startswith((b"\x1a\x45\xdf\xa3", b"ID3", b"\xff\xf1", b"\xff\xf9", b"\xff\xfb"))
            or (prefix[0] == 0x47 and (len(prefix) <= 188 or prefix[188] == 0x47)))


async def _resources():
    # Request-scoped lifetime includes StreamingResponse and client disconnects.
    async with AsyncExitStack() as stack:
        yield stack


@router.get("/relay/{key}")
async def serve(request: Request, key: str, stack: AsyncExitStack = Depends(_resources, scope="request")):
    store = request.app.state.setup
    relay = getattr(store, "online_relay", None)
    entry = relay.entries.get(key) if relay else None
    origin = ("https://" if setup._https(request) else "http://") + request.headers["host"]
    if (request.url.query or request.headers.getlist("origin") not in ([], [origin])
            or request.headers.getlist("sec-fetch-site") not in ([], ["same-origin"], ["none"])):
        raise HTTPException(403, "请从当前影视墙播放")
    if (not entry or not relay.current(store) or entry.session.owner != native.audience(request)
            or entry.session.expires <= monotonic()):
        raise HTTPException(410, "播放地址已过期，请重新搜索影片")
    if relay.active >= _MAX_ACTIVE:
        raise HTTPException(429, "同时播放的请求过多，请稍后重试")
    relay.active += 1
    stack.callback(relay.release)
    relay.entries.move_to_end(key)
    entry.session.renew()
    ext = key.rpartition(".")[-1]
    limit = _MAX_PLAYLIST if ext == "m3u8" else _MAX_SEGMENT if entry.depth else _MAX_VIDEO
    requested = "" if ext == "m3u8" else _requested(request, limit)

    password = store.values.get("FNOS_PASSWORD")

    def current():
        return (relay.current(store) and entry.session.expires > monotonic()
                and password == store.values.get("FNOS_PASSWORD") and entry.session.owner == native.audience(request))

    try:
        async with asyncio.timeout(20):
            url, response = await _open(stack, relay, entry, requested, current)
            headers, start, length = _response_range(response, requested, limit)
            parts = response.aiter_bytes()
            if ext == "m3u8":
                body = bytearray()
                async for part in parts:
                    if len(body) + len(part) > _MAX_PLAYLIST:
                        raise ValueError
                    body.extend(part)
                if not current() or (length and len(body) != length):
                    raise ValueError
                return Response(relay.playlist(entry, url, body), media_type=_TYPES[ext], headers=_HEADERS)
            mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if mime not in _BINARY:
                raise ValueError
            first = bytearray()
            while len(first) < 12:
                part = await anext(parts, None)
                if part is None:
                    break
                first.extend(part)
            if (not first or len(first) > (length or limit) or not current()
                    or (not start and not _media_header(first, ext, response.status_code == 206))):
                raise ValueError
    except providers._FAILURES:
        raise HTTPException(502, "无法读取此线路的媒体，请切换线路") from None

    async def chunks():
        total = len(first)
        yield bytes(first)
        try:
            async for part in parts:
                total += len(part)
                if total > (length or limit) or not current():
                    break
                entry.session.renew()
                yield part
        except providers._FAILURES:
            return

    return StreamingResponse(chunks(), status_code=response.status_code, headers=headers, media_type=_TYPES[ext])
