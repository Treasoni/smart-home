"""One reviewed file, one same-origin WebDAV COPY. Never fetch or remove media."""
import asyncio
import ipaddress
import re
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree as ET

import httpx2

from . import fnos_sites, webdav
from .transfer_types import name_key, root_names

_D = webdav.DAV
_FOLDER = webdav.PROPFIND
_MEDIA = (b'<propfind xmlns="DAV:"><prop><resourcetype/><getcontentlength/>'
          b'<getetag/></prop></propfind>')
_PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))
_ETAG = re.compile(r'"[!#-~]{1,512}"')
_INVALID = "请填写专用 WebDAV 文件夹地址、账号和密码。HTTP 仅支持局域网 IP，公网请使用 HTTPS 域名。"
_DENIED = "无法核实网盘目录和文件，请检查 WebDAV 地址、访问权限和服务支持。"
_UNCERTAIN = "未能确认复制完成，请先在网盘核对目标文件，不要重复提交。"


@dataclass(frozen=True)
class Remote:
    name: str
    size: int
    etag: str


class _Refused(ValueError):
    """A fixed message that is safe for the administrator."""


def _segment(name):
    if not isinstance(name, str) or len(name.encode()) > 255:
        raise ValueError
    normal = unicodedata.normalize("NFKC", name)
    if (not root_names([normal]) or normal != normal.strip() or normal.endswith(".")
            or re.search(r"[:?#]|%[0-9a-f]{2}", normal, re.I)):
        raise ValueError


def _config(config):
    try:
        url, user, password = (config[k] for k in ("url", "user", "password"))
        if (not all(isinstance(v, str) and v.strip() and v.isprintable() and len(v) <= 4096
                    for v in (url, user, password)) or ":" in user or "%" in urlsplit(url).netloc):
            raise ValueError
        origin, base = webdav._reference(url)
        if (not origin or not base or len(base) == 1 and base[0].lower() in ("dav", "webdav")):
            raise ValueError
        for segment in base:
            _segment(segment)
        try:
            address = ipaddress.ip_address(origin.host)
        except ValueError:
            if origin.scheme != "https":
                raise ValueError
            fnos_sites.public_url("https://" + origin.host)
        else:
            if not any(address in network for network in _PRIVATE):
                raise ValueError
        return origin, base, user, password
    except (KeyError, ValueError, TypeError, httpx2.InvalidURL):
        raise ValueError(_INVALID) from None


def validate(config):
    """Local checks only. DNS is checked and pinned when opening the session."""
    _config(config)


def _entries(body, origin, path, children):
    root = ET.fromstring(body, parser=ET.XMLParser(target=webdav._Tree()))
    if root.tag != _D + "multistatus":
        raise ValueError
    seen, entries = set(), {}
    for row in root:
        if row.tag == _D + "responsedescription":
            continue
        refs = row.findall(_D + "href")
        if (row.tag != _D + "response" or len(refs) != 1 or len(refs[0])
                or row.find(_D + "status") is not None):
            raise ValueError
        href = refs[0].text or ""
        host, parts = webdav._reference(href)
        if (host and host != origin) or (parts != path and (not children or parts[:-1] != path)):
            raise ValueError
        key = tuple(map(name_key, parts))
        if key in seen:
            raise ValueError
        seen.add(key)
        props = {}
        for stat in row.findall(_D + "propstat"):
            statuses = stat.findall(_D + "status")
            groups = stat.findall(_D + "prop")
            if len(statuses) != 1 or len(groups) != 1:
                raise ValueError
            # Directories commonly return 404 for the requested file-only properties.
            status = (statuses[0].text or "").split()
            if (len(status) < 2 or not re.fullmatch(r"HTTP/\d(?:\.\d)?", status[0])
                    or status[1] not in ("200", "404")):
                raise ValueError
            for prop in groups[0]:
                if prop.tag in props:
                    raise ValueError
                props[prop.tag] = prop if status[1] == "200" else None
        kind = props.get(_D + "resourcetype")
        if kind is None:
            raise ValueError
        folder = kind.find(_D + "collection") is not None
        if len(kind) != int(folder) or (not folder and href.endswith("/")):
            raise ValueError
        entries[parts] = None if folder else props
    if path not in entries:
        raise ValueError
    return entries


def _meta(name, props):
    if props is None:
        raise ValueError
    size = props.get(_D + "getcontentlength")
    tag = props.get(_D + "getetag")
    length = (size.text or "").strip() if size is not None and not len(size) else ""
    etag = (tag.text or "").strip() if tag is not None and not len(tag) else ""
    if not re.fullmatch(r"[1-9][0-9]{0,18}", length):
        raise ValueError
    return Remote(name, int(length), etag)


class _DAV:
    def __init__(self, client, origin, endpoint, base):
        self.client, self.origin, self.endpoint = client, origin, endpoint
        self.inbox, self.media = base + ("待整理",), base + ("影视库",)
        self.submitted = False

    async def request(self, method, path, *, content=None, headers=None):
        url = self.endpoint.copy_with(raw_path=quote("/" + "/".join(path)).encode("ascii"))
        self.client.cookies.clear()
        if method == "COPY":
            self.submitted = True
        async with self.client.stream(method, url, content=content, headers=headers,
                                      extensions={"sni_hostname": self.origin.host}) as response:
            if response.status_code == 404 and method == "PROPFIND":
                return None
            if response.status_code in (409, 412) and method == "COPY":
                raise _Refused("源文件已变化或目标已存在，已停止复制。")
            if method != "PROPFIND":
                if response.status_code != 201:
                    raise ValueError
                return True
            if response.status_code != 207 or response.headers.get("Content-Encoding", "identity") != "identity":
                raise ValueError
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > webdav.MAX_XML_BYTES:
                    raise ValueError
                body.extend(chunk)
            return _entries(body, self.origin, path, headers["Depth"] == "1")

    async def stat(self, path, *, folder=False, children=False):
        return await self.request("PROPFIND", path, content=_FOLDER if folder else _MEDIA,
                                  headers={"Content-Type": "application/xml", "Depth": "1" if children else "0"})

    async def directory(self, path, *, create=False):
        data = await self.stat(path, folder=True)
        if data is None and create:
            await self.request("MKCOL", path)
            data = await self.stat(path, folder=True)
        if data is None or data[path] is not None:
            raise _Refused("请确认网盘中的「待整理」和「影视库」目录已创建，且目标路径为文件夹。")


@asynccontextmanager
async def _session(config):
    origin, base, user, password = _config(config)
    dav = None
    try:
        async with asyncio.timeout(35):
            try:
                ipaddress.ip_address(origin.host)
                endpoint = origin
            except ValueError:
                endpoint = origin.copy_with(host=await fnos_sites._resolve(origin.host))
            async with httpx2.AsyncClient(
                auth=(user, password), trust_env=False, follow_redirects=False,
                headers={"Host": origin.netloc.decode("ascii"), "Accept-Encoding": "identity"},
                timeout=httpx2.Timeout(12, connect=4),
            ) as client:
                dav = _DAV(client, origin, endpoint, base)
                yield dav
    except _Refused:
        raise
    except (OSError, LookupError, ValueError, ET.ParseError, httpx2.HTTPError, httpx2.InvalidURL, httpx2.StreamError):
        raise ValueError(_UNCERTAIN if dav and dav.submitted else _DENIED) from None


async def listing(config) -> list[Remote]:
    async with _session(config) as dav:
        await dav.directory(dav.media)
        rows = await dav.stat(dav.inbox, children=True)
        if rows is None or rows[dav.inbox] is not None:
            raise _Refused("请先在专用网盘目录中创建「待整理」文件夹。")
        result = []
        skipped = False
        for path, fields in rows.items():
            name = path[-1]
            if fields is None or name.startswith(".") or not name.lower().endswith(webdav.VIDEO):
                continue
            try:
                _segment(name)
                item = _meta(name, fields)
                if not _ETAG.fullmatch(item.etag):
                    raise ValueError
            except ValueError:
                skipped = True
                continue
            result.append(item)
            if len(result) == 100:
                break
        if not result and skipped:
            raise _Refused("视频缺少有效大小、强 ETag 或安全文件名，暂时无法安全复制。")
        return result


async def copy(config, source: Remote, target: tuple[str, ...]) -> None:
    async with _session(config) as dav:
        if not isinstance(source, Remote) or not isinstance(target, tuple) or not 2 <= len(target) <= 7:
            raise ValueError
        for segment in (source.name, *target):
            _segment(segment)
        if (source.name.startswith(".") or not source.name.lower().endswith(webdav.VIDEO)
                or target[-1].startswith(".") or not target[-1].lower().endswith(webdav.VIDEO)
                or target[-1].lower().rpartition(".")[2] != source.name.lower().rpartition(".")[2]):
            raise ValueError
        src = dav.inbox + (source.name,)
        current = await dav.stat(src)
        if (not current or _meta(source.name, current[src]) != source
                or not _ETAG.fullmatch(source.etag)):
            raise _Refused("源文件已变化，请重新预览。")
        parent = dav.media
        await dav.directory(parent)
        for name in target[:-1]:
            parent += (name,)
            await dav.directory(parent, create=True)
        dst = parent + (target[-1],)
        # A previous copy may have a different extension (or just different case).
        # Always check the exact destination too, even on servers with stale listings.
        siblings = await dav.stat(parent, folder=True, children=True)
        if not siblings or siblings[parent] is not None:
            raise ValueError
        stem = name_key(dst[-1].rsplit(".", 1)[0])
        if any(name_key(p[-1].rsplit(".", 1)[0]) == stem for p in siblings if p != parent):
            raise _Refused("目标已存在同名文件，已停止复制。")
        if await dav.stat(dst) is not None:
            raise _Refused("目标已存在，已停止复制，不会覆盖已有文件。")
        destination = dav.origin.copy_with(raw_path=quote("/" + "/".join(dst)).encode("ascii"))
        await dav.request("COPY", src, headers={"Destination": str(destination), "Overwrite": "F",
                                               "If-Match": source.etag, "Depth": "0"})
        saved = await dav.stat(dst)
        if not saved or _meta(dst[-1], saved[dst]).size != source.size:
            raise ValueError
