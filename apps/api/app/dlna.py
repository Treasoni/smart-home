"""Bounded UPnP MediaRenderer discovery and AVTransport control."""
import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

import httpx2

_PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_RENDERER = re.compile(r"urn:schemas-upnp-org:device:MediaRenderer:[1-3]")
_TRANSPORT = re.compile(r"urn:schemas-upnp-org:service:AVTransport:[1-3]")
_SEARCH = (
    'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\n'
    'MX: 2\r\nST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n'
    'USER-AGENT: SmartHome/1.0 UPnP/1.1 Cinema/1.0\r\n\r\n'
).encode("ascii")
_DEVICE = "{urn:schemas-upnp-org:device-1-0}"
_SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
_MAX_DEVICES = 12
_MAX_XML = 256 * 1024
_ACTION_SECONDS = 2.5


class DLNAError(Exception):
    """No URLs, raw device output or internal addresses in the error message."""


@dataclass(frozen=True)
class Renderer:
    name: str
    control: str
    service: str


def _private(host: str) -> bool:
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return str(address) == host and any(address in network for network in _PRIVATE)


def _endpoint(value: str, expected: str = "") -> str:
    if (not isinstance(value, str) or len(value) > 2048
            or not re.fullmatch(r"http://[0-9.]+(?::[0-9]{1,5})?(?:[/?][!-~]*)?", value)
            or "#" in value or "\\" in value):
        raise DLNAError()
    parsed = urlsplit(value)
    try:
        if (not _private(parsed.hostname) or (expected and parsed.hostname != expected)
                or parsed.port == 0):
            raise DLNAError()
    except ValueError:
        raise DLNAError() from None
    return value


def _location(packet: bytes, source: str) -> str | None:
    if len(packet) > 8192 or not _private(source):
        return None
    lines = packet.decode("latin1").replace("\r\n", "\n").split("\n")
    if not re.fullmatch(r"HTTP/1\.1 200(?: OK)?", lines[0].strip(), re.I):
        return None
    headers = {}
    for line in lines[1:]:
        if not line:
            break
        key, sep, value = line.partition(":")
        key = key.strip().lower()
        if not sep or key in headers:
            return None
        headers[key] = value.strip()
    if not _RENDERER.fullmatch(headers.get("st", "")):
        return None
    try:
        return _endpoint(headers.get("location", ""), source)
    except DLNAError:
        return None


async def _ssdp(interface: str) -> list[str]:
    if not _private(interface):
        raise DLNAError()
    found = {}
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.bind((interface, 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.setblocking(False)
        async with asyncio.timeout(0.5):
            await loop.sock_sendto(sock, _SEARCH, ("239.255.255.250", 1900))
        try:
            async with asyncio.timeout(2):
                for _ in range(64):
                    data, peer = await loop.sock_recvfrom(sock, 8193)
                    location = _location(data, peer[0])
                    if location:
                        found[location] = None
                        if len(found) >= _MAX_DEVICES:
                            break
        except TimeoutError:
            pass
    return list(found)


class _Tree(ET.TreeBuilder):
    depth = 0
    nodes = 0

    def doctype(self, *args):
        raise DLNAError()

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 32 or self.nodes > 4096:
            raise DLNAError()
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _client() -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        trust_env=False, follow_redirects=False, timeout=httpx2.Timeout(2.5, connect=1.5),
        headers={"Accept-Encoding": "identity", "User-Agent": "SmartHome/1.0 UPnP/1.1 Cinema/1.0"},
    )


async def _xml(client: httpx2.AsyncClient, method: str, endpoint: str, **kwargs) -> ET.Element:
    try:
        async with asyncio.timeout(_ACTION_SECONDS), client.stream(method, endpoint, **kwargs) as result:
            if result.status_code != 200 or result.headers.get("Content-Encoding", "identity") != "identity":
                raise DLNAError()
            body = bytearray()
            async for chunk in result.aiter_bytes():
                if len(body) + len(chunk) > _MAX_XML:
                    raise DLNAError()
                body.extend(chunk)
        return ET.fromstring(body, parser=ET.XMLParser(target=_Tree()))
    except (OSError, ValueError, LookupError, ET.ParseError, httpx2.HTTPError, httpx2.InvalidURL):
        raise DLNAError() from None


async def _describe(client: httpx2.AsyncClient, location: str) -> list[Renderer]:
    try:
        root = await _xml(client, "GET", location)
        if root.tag != _DEVICE + "root" or len(root.findall(_DEVICE + "URLBase")) > 1:
            return []
        host = urlsplit(location).hostname
        base = _endpoint(root.findtext(_DEVICE + "URLBase", "").strip() or location, host)
        devices = []
        stack = root.findall(_DEVICE + "device")
        while stack:
            device = stack.pop()
            stack.extend(device.findall(f"{_DEVICE}deviceList/{_DEVICE}device"))
            if not _RENDERER.fullmatch(device.findtext(_DEVICE + "deviceType", "").strip()):
                continue
            name = " ".join(device.findtext(_DEVICE + "friendlyName", "").split())[:100]
            if not name or not name.isprintable():
                continue
            for service in device.findall(f"{_DEVICE}serviceList/{_DEVICE}service"):
                kind = service.findtext(_DEVICE + "serviceType", "").strip()
                path = service.findtext(_DEVICE + "controlURL", "").strip()
                if not _TRANSPORT.fullmatch(kind) or not path or not path.isprintable() or path.startswith("//"):
                    continue
                control = _endpoint(urljoin(base, path), host)
                devices.append(Renderer(name, control, kind))
                break
            if len(devices) >= _MAX_DEVICES:
                break
        return devices
    except (DLNAError, ValueError):
        # Ignore an unreachable or malformed renderer without hiding healthy peers.
        return []


async def discover(interface: str, locations: list[str]) -> list[Renderer]:
    if len(locations) > _MAX_DEVICES:
        raise DLNAError()
    urls = dict.fromkeys(_endpoint(url) for url in locations)
    if interface:
        try:
            for url in await _ssdp(interface):
                if len(urls) < _MAX_DEVICES:
                    urls[url] = None
        except OSError:
            raise DLNAError() from None
    if not urls:
        return []
    async with _client() as client:
        groups = await asyncio.gather(*(_describe(client, url) for url in urls))
    devices = {}
    for group in groups:
        for renderer in group:
            devices.setdefault(renderer.control, renderer)
    return list(devices.values())[:_MAX_DEVICES]


def _metadata(url: str, title: str, mime: str) -> str:
    if (len(url) > 4096 or not url.isprintable() or re.search(r"[\s\\]", url)
            or len(title) > 512 or not title.isprintable()
            or (mime and not re.fullmatch(r"[A-Za-z0-9.+_-]+/[A-Za-z0-9.+_-]+", mime))):
        raise DLNAError()
    try:
        link = urlsplit(url)
        if link.scheme not in ("http", "https") or not link.hostname or "@" in link.netloc or link.port == 0:
            raise DLNAError()
    except ValueError:
        raise DLNAError() from None
    root = ET.Element("DIDL-Lite", {
        "xmlns": "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/",
        "xmlns:dc": "http://purl.org/dc/elements/1.1/",
        "xmlns:upnp": "urn:schemas-upnp-org:metadata-1-0/upnp/",
    })
    item = ET.SubElement(root, "item", id="0", parentID="-1", restricted="1")
    ET.SubElement(item, "dc:title").text = title or "Video"
    ET.SubElement(item, "upnp:class").text = "object.item.videoItem"
    ET.SubElement(item, "res", protocolInfo=f"http-get:*:{mime or 'video/mp4'}:*").text = url
    return ET.tostring(root, encoding="unicode")


async def _soap(client: httpx2.AsyncClient, device: Renderer, action: str, **params: str) -> dict:
    envelope = ET.Element("s:Envelope", {
        "xmlns:s": _SOAP, "s:encodingStyle": "http://schemas.xmlsoap.org/soap/encoding/",
    })
    request = ET.SubElement(ET.SubElement(envelope, "s:Body"), f"u:{action}", {"xmlns:u": device.service})
    ET.SubElement(request, "InstanceID").text = "0"
    for key, value in params.items():
        ET.SubElement(request, key).text = value
    response = await _xml(
        client, "POST", device.control,
        headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{device.service}#{action}"'},
        content=ET.tostring(envelope, encoding="utf-8", xml_declaration=True, short_empty_elements=False),
    )
    bodies = response.findall(f"{{{_SOAP}}}Body")
    ns = f"{{{device.service}}}"
    if (response.tag != f"{{{_SOAP}}}Envelope" or len(bodies) != 1 or len(bodies[0]) != 1
            or bodies[0][0].tag != f"{ns}{action}Response"):
        raise DLNAError()
    values = {}
    for element in bodies[0][0]:
        key = element.tag.removeprefix(ns)
        if key.startswith("{") or key in values or len(element):
            raise DLNAError()
        values[key] = (element.text or "").strip()
    return values


def _seconds(value: str) -> float:
    if value in ("", "NOT_IMPLEMENTED"):
        return 0.0
    match = re.fullmatch(r"([0-9]{1,5}):([0-5][0-9]):([0-5][0-9](?:\.[0-9]+)?)", value)
    if not match:
        raise DLNAError()
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


async def _state(client: httpx2.AsyncClient, renderer: Renderer) -> dict:
    info = await _soap(client, renderer, "GetTransportInfo")
    track = await _soap(client, renderer, "GetPositionInfo")
    uri = track.get("TrackURI", "")
    if uri == "NOT_IMPLEMENTED":
        uri = ""
    if not info.get("CurrentTransportState") or len(uri) > 4096:
        raise DLNAError()
    phase = {
        "PLAYING": "playing", "TRANSITIONING": "loading", "PAUSED_PLAYBACK": "paused",
        "NO_MEDIA_PRESENT": "idle", "STOPPED": "ended" if uri else "idle",
    }.get(info["CurrentTransportState"], "error")
    if info.get("CurrentTransportStatus") == "ERROR_OCCURRED":
        phase = "error"
    return {"phase": phase, "position": _seconds(track.get("RelTime", "")),
            "duration": _seconds(track.get("TrackDuration", "")), "url": uri}


async def send(renderer: Renderer, action: str, *, url: str = "", title: str = "",
               mime: str = "", position: float = 0) -> dict:
    _endpoint(renderer.control)
    if not isinstance(renderer.service, str) or not _TRANSPORT.fullmatch(renderer.service):
        raise DLNAError()
    if type(position) not in (int, float) or not 0 <= position <= 7 * 86400:
        raise DLNAError()
    hours, remainder = divmod(int(position), 3600)
    target = f"{hours:02}:{remainder // 60:02}:{remainder % 60:02}"
    async with _client() as client:
        if action == "state":
            return await _state(client, renderer)
        if action == "load":
            await _soap(client, renderer, "SetAVTransportURI", CurrentURI=url,
                        CurrentURIMetaData=_metadata(url, title, mime))
        if action in ("play", "load"):
            await _soap(client, renderer, "Play", Speed="1")
            if action == "load" and position >= 1:
                try:
                    await _soap(client, renderer, "Seek", Unit="REL_TIME", Target=target)
                except DLNAError:
                    return {"resumed": False}
                return {"resumed": True}
        elif action in ("pause", "stop"):
            await _soap(client, renderer, action.title())
        elif action == "seek":
            await _soap(client, renderer, "Seek", Unit="REL_TIME", Target=target)
        else:
            raise DLNAError()
    return {}
