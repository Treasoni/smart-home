"""Read-only public search adapters. A saved rule can issue only one GET per lookup."""
import asyncio
import ipaddress
import json
import re
import socket
import ssl
from time import monotonic
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit

import httpx2 as httpx

from . import fnos_sources as sources, fnos_proxy, providers
from .fnos_catalog import Card

_PARAMETER = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SEARCH = {"q", "kw", "wd", "s", "word", "query", "keyword", "keywords", "search", "searchword", "search_query"}
_CODE = re.compile(r"(?:提取码|访问码|接收码|密码|pwd)\s*[:：=]?\s*([A-Za-z0-9]{1,16})\b", re.I)
_URL = re.compile(r"https://[a-zA-Z0-9./_?&=%-]{1,2048}")
_ROW_CLASSES = {"item", "result", "result-item", "search-item", "resource-item", "search-result"}


def public_url(url: str, *, allow_http: bool = False) -> str:
    """Validate saved endpoints separately from the generated search query."""
    link = providers._link(url) if isinstance(url, str) else None
    if not link or (link.scheme != "https" and not allow_http) or "?" in url or "#" in url or len(url) > 1024 or not url.isprintable():
        raise ValueError("请使用不含凭据和参数的 HTTPS 网址")
    host = link.hostname
    labels = host.split(".")
    allowed = (host, host + ":443") if link.scheme == "https" else (host, host + ":80", host + ":81")
    if (link.netloc.lower() not in allowed or len(host) > 253 or len(labels) < 2
            or not all(_LABEL.fullmatch(label) for label in labels)
            or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
            or labels[-1] in ("localhost", "local", "internal", "lan", "arpa", "onion", "localdomain")
            or link.path.startswith("//")):
        raise ValueError("仅支持使用默认端口的公开域名")
    port = ":81" if link.port == 81 else ""
    return f"{link.scheme}://{host}{port}{link.path}"


def _public(address):
    if not address.is_global or address.is_multicast or address.is_reserved or address.is_loopback:
        return False
    if address.version == 4:
        return (str(address) != "168.63.129.16"  # Azure platform address
                and address not in ipaddress.ip_network("192.88.99.0/24")
                and address not in ipaddress.ip_network("192.0.0.0/24"))
    # Only native global unicast. Exclude translation and tunneling prefixes.
    return (address in ipaddress.ip_network("2000::/3") and not address.scope_id
            and address.sixtofour is None and address not in ipaddress.ip_network("2001::/23")
            and address not in ipaddress.ip_network("3fff::/20"))


class NonPublicHost(ValueError):
    """Identifies a blocked origin without leaking addresses or credentials."""


class MissingPage(ValueError):
    """Distinguish an unavailable public endpoint from an unreadable body."""


class VirtualHost(NonPublicHost):
    """A virtual DNS pool is not a destination. Require a separate opt-in lookup."""


_VIRTUAL = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),
)
_dns_cache = {}


async def _public_lookup(host):
    # Only the already validated, ASCII public name goes to this fixed TLS endpoint.
    # The local resolver is still checked before every hop, including cache hits.
    now = monotonic()
    cached = _dns_cache.get(host)
    if cached and cached[0] > now:
        return cached[1]
    try:
        async with asyncio.timeout(3), providers._client() as client:
            reply = await providers._json(client, "GET", httpx.URL("https://1.1.1.1/dns-query"),
                                          params={"name": host, "type": "A"}, headers={"Accept": "application/dns-json"})
        question, = reply["Question"]
        records = reply["Answer"]
        if (reply.get("Status") != 0 or reply.get("TC") or question["type"] != 1
                or question["name"].rstrip(".").lower() != host or not isinstance(records, list) or len(records) > 64):
            raise ValueError
        # Follow only a bounded CNAME chain for this exact question.
        name = host
        ttl = 60
        for _ in range(9):
            matches = [r for r in records if r["name"].lower().rstrip(".") == name]
            if not matches:
                raise ValueError
            ttl = min(ttl, *(int(r.get("TTL", 0)) for r in matches))
            if len(matches) == 1 and matches[0]["type"] == 5:
                name = matches[0]["data"].lower().rstrip(".")
                continue
            if not all(r["type"] == 1 and isinstance(r["data"], str) for r in matches):
                raise ValueError
            answers = [ipaddress.IPv4Address(r["data"]) for r in matches]
            if not all(map(_public, answers)):
                raise ValueError
            if ttl > 0:
                if len(_dns_cache) >= 256:
                    _dns_cache.pop(next(iter(_dns_cache)))
                _dns_cache[host] = now + ttl, answers
            return answers
    except (*providers._FAILURES, KeyError, TypeError, AttributeError, OverflowError):
        pass
    raise NonPublicHost("备用解析未得到公网地址")


async def _resolve(host: str, port: int = 443, *, public_dns: bool = False) -> str:
    answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(answer[4][0]) for answer in answers]
    if addresses and all(any(ip in network for network in _VIRTUAL) for ip in addresses):
        if not public_dns:
            raise VirtualHost("域名解析到代理虚拟地址")
        addresses = await _public_lookup(host)
    if not addresses or not all(map(_public, addresses)):
        raise NonPublicHost("域名解析到非公网地址")
    return str(min(addresses, key=lambda ip: ip.version))


class Moved(ValueError):
    """Report a GET redirect as a failure. Only TVBox revalidates destinations."""
    def __init__(self, location: str):
        super().__init__("公开服务已跳转")
        self.location = location


class _MissingParameter(ValueError):
    """Some GET APIs reject an unknown search parameter before returning a list."""


class ModelTransportError(ValueError):
    def __init__(self, kind: str, status: int | None = None):
        super().__init__(kind)
        self.kind = kind
        self.status = status


async def fetch(url: str, *, payload: dict | None = None, token: str = "", batch: bool = False,
                tvbox_http: bool = False, public_dns: bool = False, model_listing: bool = False) -> bytes:
    """Pin the checked IP for TCP while retaining the DNS name for TLS and HTTP."""
    model = payload is not None or model_listing
    try:
        base, separator, query = url.partition("?")
        # Only TVBox data reads opt into cleartext. In particular a model
        # request must never be able to send POST data or tokens over HTTP.
        if (tvbox_http or public_dns) and (model or token or batch):
            raise ValueError
        endpoint = public_url(base, allow_http=tvbox_http)
        origin = urlsplit(endpoint)
        host = origin.hostname
        # Never attach a token to a search request or a redirected destination.
        if model_listing and (not token or payload is not None or batch or not origin.path.endswith("/models")):
            raise ValueError
        if (separator and (model or "#" in query or not providers._link(url))) or (
            token and (not model or not token.isascii() or not token.isprintable() or len(token) > 4096)
        ):
            raise ValueError
        headers = {"Host": origin.netloc, "Accept": "application/json" if model else "application/json, text/html"}
        if token:
            headers["Authorization"] = "Bearer " + token
        deadline = 45 if batch else 12 if model_listing else 30 if model else 6
        async with asyncio.timeout(deadline):
            address = await _resolve(host, origin.port or (80 if origin.scheme == "http" else 443), public_dns=public_dns)
            target = httpx.URL(endpoint + separator + query).copy_with(host=address)
            proxy = fnos_proxy.proxy()
            transport = httpx.AsyncClient(proxy=proxy, trust_env=False, follow_redirects=False,
                                          headers={"Accept-Encoding": "identity"}) if proxy else providers._client()
            if model:
                transport.timeout = httpx.Timeout(deadline - 2, connect=5)
            async with transport as client, client.stream(
                "POST" if payload is not None else "GET", target, headers=headers, json=payload,
                extensions={"sni_hostname": host},
            ) as response:
                if model and response.status_code != 200:
                    raise ModelTransportError("http", response.status_code)
                if model and response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ModelTransportError("encoding")
                if payload is None and response.status_code in (301, 302, 303, 307, 308):
                    raise Moved(response.headers.get("location", ""))
                if payload is None and response.status_code == 404:
                    raise MissingPage("找不到公开地址")
                if separator and response.status_code in (400, 422):
                    raise _MissingParameter("请核对搜索参数")
                if response.status_code != 200 or response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError
                body = bytearray()
                async for part in response.aiter_bytes():
                    if len(body) + len(part) > providers.MAX_BYTES:
                        if model:
                            raise ModelTransportError("size")
                        raise ValueError
                    body.extend(part)
                return bytes(body)
    except (TimeoutError, httpx.TimeoutException):
        raise TimeoutError("公开服务请求超时") from None
    except (_MissingParameter, Moved, NonPublicHost, MissingPage, ModelTransportError):
        raise
    except providers._FAILURES as exc:
        if model and isinstance(exc, (httpx.HTTPError, OSError)):
            cause = exc
            for _ in range(5):
                if isinstance(cause, socket.gaierror):
                    raise ModelTransportError("dns") from None
                if isinstance(cause, ssl.SSLError):
                    raise ModelTransportError("tls") from None
                if not cause.__cause__:
                    break
                cause = cause.__cause__
            raise ModelTransportError("connection") from None
        raise ValueError("公开服务连接失败，请检查网址和返回格式") from None


def _json_rows(data):
    """Read common list envelopes without traversing arbitrary site-specific objects."""
    for _ in range(3):
        if isinstance(data, list):
            return data[:200]
        if not isinstance(data, dict) or data.get("success") is False or data.get("error"):
            break
        if "merged_by_type" in data and isinstance(groups := data["merged_by_type"], dict):
            return [row for drive in providers.DRIVES if isinstance(rows := groups.get(drive), list)
                    for row in rows[:100]]
        data = next((data[key] for key in ("data", "results", "items", "list", "records") if key in data), None)
    raise ValueError("无法识别 JSON 搜索结果")


def _items(card: Card, rows: list) -> list[sources.Candidate]:
    groups = {drive: [] for drive in providers.DRIVES}
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = providers._text(row.get("url") or row.get("link") or row.get("share_url"))
        note = providers._text(row.get("title") or row.get("note") or row.get("name"))
        if not url:
            continue
        code = row.get("password") or row.get("pwd") or row.get("passcode")
        if not code and (match := _CODE.search(note[:512])):
            code = match[1]
        for drive in groups:
            if providers.share_link(url, drive):
                groups[drive].append(row | {"note": note, "url": url, "password": code})
                break
    return sources._collect(card, groups, "")


class _Page(HTMLParser):
    """Extract visible link text, single-result rows and simple GET search forms."""
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.forms = []
        self.rows = []
        self.form = self.hidden = self.row = self.anchor = None
        self.nested = 0
        self.text = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            return
        if tag in ("script", "style", "template", "noscript", "iframe", "textarea", "title"):
            self.hidden = tag
            return
        attr = dict(attrs)
        if tag == "form":
            self.form = None
            if (attr.get("method") or "get").lower() == "get":
                try:
                    action = public_url(urljoin(self.url, attr.get("action") or self.url))
                except ValueError:
                    return
                if urlsplit(action).netloc == urlsplit(self.url).netloc:
                    self.form = action
        if tag == "input" and self.form and len(self.forms) < 4:
            field, kind = attr.get("name") or "", (attr.get("type") or "text").lower()
            if _PARAMETER.fullmatch(field) and (kind == "search" or kind == "text" and field.lower() in _SEARCH):
                self.forms.append((self.form, field))
        if tag in ("li", "tr", "article", "p") or (
            tag == "div" and _ROW_CLASSES.intersection((attr.get("class") or "").lower().split())
        ):
            self.row, self.links, self.text, self.nested = tag, [], [], 0
        elif tag == self.row:
            self.nested += 1
        if tag == "a":
            href = attr.get("href") or ""
            self.anchor = {"url": href, "note": attr.get("data-title") or attr.get("title") or ""}

    def handle_data(self, data):
        if self.hidden:
            return
        if self.anchor is not None and len(self.anchor["note"]) < 512:
            self.anchor["note"] += " " + data[:512]
        if self.row and self.anchor is None and len(self.text) < 32:
            self.text.append(data[:512])

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden:
                self.hidden = None
            return
        if tag == "form":
            self.form = None
        if tag == "a" and self.anchor is not None:
            if len(self.rows) < 200 and len(self.links) < 200:
                (self.links if self.row else self.rows).append(self.anchor)
            self.anchor = None
        if tag == self.row:
            if self.nested:
                self.nested -= 1
                return
            context = " ".join(self.text)[:512]
            if not self.links and len(urls := _URL.findall(context)) == 1:
                self.links.append({"url": urls[0], "note": ""})
            if len(self.links) == 1:
                self.links[0]["note"] += " " + context
            self.rows.extend(self.links[:200 - len(self.rows)])
            self.row, self.links, self.text = None, [], []


def _parse(card, url, kind, body):
    text = body.decode("utf-8-sig").lstrip()
    if kind == "auto":
        kind = "html" if text.startswith("<") else "json"
    try:
        if kind == "json":
            return kind, _items(card, _json_rows(json.loads(text))), []
        if kind == "html" and text.startswith("<"):
            page = _Page(url)
            page.feed(text)
            page.close()
            return kind, _items(card, page.rows), page.forms
    except (ValueError, AssertionError, RecursionError, OverflowError):
        pass
    raise ValueError("无法识别搜索结果，请核对来源类型")


async def _lookup(card, url, kind, parameter):
    if kind not in ("auto", "html", "json") or not isinstance(parameter, str) or not _PARAMETER.fullmatch(parameter):
        raise ValueError("请核对来源类型和搜索参数")
    body = await fetch(url + "?" + urlencode({parameter: card.title}))
    detected, items, forms = _parse(card, url, kind, body)
    return {"url": url, "kind": detected, "parameter": parameter}, items, forms


async def probe(card: Card, url: str, kind: str, parameter: str = "", *, advisor=None) -> tuple[dict, list]:
    """Try up to three read-only queries. An advisor may reorder same-origin forms only."""
    url = public_url(url)
    if parameter:
        rule, items, _ = await _lookup(card, url, kind, parameter)
        return rule, items
    try:
        rule, items, forms = await _lookup(card, url, kind, "q")
        if items:
            return rule, items
    except _MissingParameter:
        forms = []
    choices = list(dict.fromkeys(pair for pair in forms if pair != (url, "q")))
    if choices and advisor:
        try:
            index = await advisor([{"kind": "html", "parameter": name} for _, name in choices])
            if type(index) is int and 0 <= index < len(choices):
                choices.insert(0, choices.pop(index))
        except (TimeoutError, ValueError, OSError):
            pass
    for pair in ((url, "kw"), (url, "keyword")):
        if pair not in choices:
            choices.append(pair)
    try:
        action, field = choices[0]
        rule, items, _ = await _lookup(card, action, kind, field)
        if items:
            return rule, items
    except _MissingParameter:
        pass
    action, field = choices[1]
    rule, items, _ = await _lookup(card, action, kind, field)
    return rule, items


async def search(card: Card, rule: dict) -> list[sources.Candidate]:
    if not isinstance(rule, dict) or rule.get("kind") not in ("json", "html"):
        raise ValueError("请重新试搜该来源")
    _, items, _ = await _lookup(card, public_url(rule.get("url")), rule["kind"], rule.get("parameter"))
    return items
