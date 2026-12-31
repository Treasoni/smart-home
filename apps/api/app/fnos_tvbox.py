"""Read TVBox data without executing subscription code or following arbitrary play parsers."""
import asyncio
import base64
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice, zip_longest
from urllib.parse import parse_qsl, urljoin, urlsplit

import httpx2

from . import fnos_sites, providers

MAX_INPUT = 32
_MAX_NODES = 96
_MAX_PER_SOURCE = 24
_MAX_DEPTH = 3
_IMPORT_SECONDS = 14
# Labels are generated here. Subscription-supplied labels, URLs and tokens must
# not be echoed in diagnostics or in the household search results.
_LABELS = {"cms": "点播", "xml": "点播 · XML", "t4": "点播 · T4", "app": "点播 · App V2", "live": "直播"}
_MEDIA = providers.VIDEO_EXTENSIONS
_UNSAFE = (".js", ".jar", ".py", ".zip", ".apk", ".dex", ".wasm", ".so", ".exe", ".dll")


def _url(address: str, *, allow_http: bool = False) -> str:
    raw = providers.ascii_host(address)
    if not providers._link(raw) or "#" in raw or urlsplit(raw).path.lower().endswith(_UNSAFE):
        raise ValueError
    base, query, value = raw.partition("?")
    return fnos_sites.public_url(base, allow_http=allow_http) + query + value


def input_line(line: str) -> bool:
    text = line.strip().lstrip("\ufeff")
    return bool(text and not text.startswith("#") and
                not re.fullmatch(r"""[“”"']?(?:单仓|多仓)\s*[:：]?[“”"']?""", text))


def _pasted(line: str) -> str:
    """Accept a plain URL, a labelled line or a Markdown link, never join two addresses."""
    text = re.split(r"\s+#", line.strip().lstrip("\ufeff"), 1)[0].strip()
    link = re.fullmatch(r"\[[^\]]+\]\(([^()]+)\)", text)
    if link:
        return link.group(1)
    urls = re.findall(r"(?:^|[\s：:,，])((?:http|https)://\S+)", text, re.I)
    if len(urls) != 1 or not text.endswith(urls[0]):
        raise ValueError
    return urls[0]


def _jsonc(text: str):
    # A small scanner, not a JavaScript evaluator. Do not split URLs or
    # comment-like content inside quoted strings.
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError:
        pass
    out = []
    bare = re.compile(r'\s*:\s*([\w.-]{1,64})\s*(?=[,}])')
    i = 0
    while i < len(text):
        if text[i] == '"':
            # Some feeds wrap long display labels over multiple lines. Keep
            # the control characters in the value so URL validation rejects them.
            value, end = json.decoder.scanstring(text, i + 1, False)
            out.append(text[i:end])
            i = end
            # Some boxes use unquoted identifiers in display-only fields.
            if value in ("key", "name") and (match := bare.match(text, i)):
                out += [":", json.dumps(match[1])]
                i = match.end()
        elif text[i] == "<" and re.match(r"<[a-zA-Z]", text[i:i + 2]):
            # A few hosts append an HTML footer. Only accept a complete
            # document above it, never parse the footer for links.
            if "\n" not in text[:i] or text[text.rfind("\n", 0, i) + 1:i].strip():
                raise ValueError
            break
        elif text.startswith("//", i) or text[i] == "#":
            if text[i] == "#" and text[text.rfind("\n", 0, i) + 1:i].strip():
                raise ValueError
            end = text.find("\n", i + 1)
            i = end if end >= 0 else len(text)
            out.append(" ")
        elif text.startswith("/*", i):
            i = text.index("*/", i + 2) + 2
            out.append(" ")
        else:
            if text[i] in "]}":
                while out and out[-1].isspace():
                    out.pop()
                if out and out[-1] == ",":
                    out.pop()
            out.append(text[i])
            i += 1
    return json.loads("".join(out), strict=False)


def _xml(text: str) -> dict:
    # Standard MacCMS XML. No entities, external declarations or stylesheets.
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I):
        raise ValueError
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise ValueError from error
    entries = root.find("list")
    if entries is None or root.tag != "rss":
        raise ValueError
    rows = []
    for entry in entries.findall("video")[:50]:
        row = {"vod_" + field: entry.findtext(field) for field in ("name", "year", "id")}
        lines = entry.findall("dl/dd")[:8]
        row["vod_play_from"] = "$$$".join(line.get("flag", "") for line in lines)
        row["vod_play_url"] = "$$$".join(line.text or "" for line in lines)
        rows.append(row)
    return {"list": rows, "_xml": True}


def _lines(text: str):
    """M3U channel lists and TVBox's name,URL format. Never walk HLS segments."""
    if "#EXT-X-" in text:
        return
    title = ""
    for line in text.splitlines()[:10000]:
        line = line.strip()
        if line.startswith("#EXTINF:"):
            title = line.partition(",")[2].strip()
        elif line and not line.startswith("#"):
            if title:
                yield title, line
                title = ""
            elif "," in line:
                name, _, addresses = line.partition(",")
                for address in addresses.split("#")[:8]:
                    yield name, address.strip()


class _WebPage(ValueError):
    """A browser landing page is not a subscription or a CMS response."""


class _UnknownFormat(ValueError):
    """Plain text that is neither a known subscription nor a playlist."""


def _decode(body: bytes) -> dict:
    # A JPEG may carry an ordinary Base64 subscription after its end marker.
    # Ignore the binary part entirely. Never run a decoder from the source.
    if body.startswith(b"\xff\xd8"):
        _, end, tail = body.rpartition(b"\xff\xd9")
        if not end or b"**" not in tail:
            raise ValueError
        body = tail.partition(b"**")[2].strip()
        if not body.startswith((b"ey", b"ew", b"e0")) or not re.fullmatch(rb"[A-Za-z0-9+/=\s]+", body):
            raise ValueError
    try:
        text = body.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        # Some legacy Chinese text and XML feeds predate UTF-8.
        text = body.decode("gb18030").strip()
    if not text:
        raise ValueError
    if re.match(r"<(?:!doctype\s+html|html|head|body)\b", text, re.I):
        raise _WebPage
    if text.startswith("<"):
        return _xml(text)
    if not text.startswith(("{", "[", "//", "/*")) and not re.match(r"(?:#[^\n]*\n\s*)+[\[{]", text):
        encoded = text.partition("**")[2] or text
        if encoded.startswith(("ey", "ew", "e0")) and re.fullmatch(r"[0-9a-zA-Z+/=\s]+", encoded):
            text = base64.b64decode(encoded).decode("utf-8-sig").strip()
        else:
            channels = ({"name": name, "urls": [url]} for name, url in _lines(text)
                        if url.startswith(("https://", "http://", "/", "./", "../")))
            found = list(islice(channels, 2000))
            if not found and not text.startswith("#EXTM3U") and "," not in text:
                raise _UnknownFormat
            if not text.startswith("#EXTM3U"):
                # Plain multiline stores may also use "label,URL". Do not
                # mistake unknown streams or arbitrary web links for stores.
                stores = [row["urls"][0] for row in found
                          if re.fullmatch(r"[^?#]+\.(?:json|txt|m3u)(?:\?[^#]*)?", row["urls"][0], re.I)]
                if stores:
                    return {"urls": stores[:100], "channels": found}
            return {"channels": found}
    data = _jsonc(text)
    if isinstance(data, list):
        data = {"urls": data}
    if not isinstance(data, dict):
        raise ValueError
    return data


def _array(data, field, limit=100):
    value = data.get(field)
    return value[:limit] if isinstance(value, list) else []


def _media(address: str, origin: str, allow_http: bool) -> str:
    if not isinstance(address, str) or address.startswith("//") or not address.isprintable() or "#" in address or "\\" in address:
        return ""
    try:
        if address.startswith(("/", "./", "../")):
            address = urljoin(origin, address)
        if not address.startswith("https://") and not (allow_http and address.startswith("http://")):
            return ""
        address = providers.ascii_host(address)
        if providers._direct(address, httpx2.URL()):
            return address
    except ValueError:
        pass
    return ""


def _channels(data: dict, origin: str, allow_http: bool):
    count = 0
    for group in [data, *_array(data, "lives")]:
        if not isinstance(group, dict):
            continue
        for channel in _array(group, "channels", 2000):
            if not isinstance(channel, dict):
                continue
            name = providers._label(channel.get("name"))
            if not name:
                continue
            for address in _array(channel, "urls", 8) or [channel.get("url")]:
                if url := _media(address, origin, allow_http):
                    yield name, url
                    count += 1
                    if count >= 2000:
                        return


def _rows(data):
    if data.get("code", 1) not in (1, "1", 200, "200") or not isinstance(data.get("list"), list):
        raise ValueError
    rows = [item for item in data["list"][:50] if isinstance(item, dict)
            and ("vod_id" in item or "vod_name" in item)]
    if data["list"] and not rows:
        raise ValueError
    return rows


def _private(url):
    return tuple(value for key, value in parse_qsl(urlsplit(url).query)
                 if value and (len(value) >= 8 or re.search("key|token|auth|secret|pass|pwd|sign|cookie", key, re.I)))


@dataclass(frozen=True)
class Source:
    url: str
    kind: str = "cms"
    # A child station could echo a subscription credential even though its
    # own endpoint omits it. These values stay in encrypted settings only.
    inherited: tuple[str, ...] = field(default=(), repr=False)
    allow_http: bool = False
    public_dns: bool = False

    def private(self):
        return tuple(dict.fromkeys(self.inherited + _private(self.url)))

    def encode(self):
        # Existing encrypted installations store MacCMS endpoints as strings.
        if self.kind == "cms" and not self.inherited and not self.allow_http and not self.public_dns:
            return self.url
        data = {"url": self.url, "kind": self.kind, "inherited": self.inherited}
        if self.allow_http:
            data["allow_http"] = True
        if self.public_dns:
            data["public_dns"] = True
        return data

    @classmethod
    def decode(cls, value):
        if isinstance(value, str):
            return cls(value)
        return cls(value["url"], value["kind"], tuple(value.get("inherited", ())), value.get("allow_http") is True,
                   value.get("public_dns") is True)


@dataclass
class Report:
    line: int
    sources: list[Source] = field(default_factory=list)
    notes: Counter = field(default_factory=Counter)
    visited: set = field(default_factory=set)

    def note(self, reason):
        self.notes[reason] += 1

    def public(self):
        return {"line": self.line, "count": len(self.sources), "notes": [
            reason + (f"（{count} 项）" if count > 1 else "") for reason, count in self.notes.items()
        ]}


def _site(site):
    """Only known data contracts, including CMS endpoints wrapped by a spider."""
    kind = str(site.get("type", 1))
    api = site.get("api")
    if kind in ("0", "1", "4"):
        return api, {"0": "xml", "1": "cms", "4": "t4"}[kind]
    if kind == "3" and isinstance(api, str) and api.startswith("csp_"):
        ext = site.get("ext")
        address = ext.get("api") if isinstance(ext, dict) else ext
        if isinstance(address, str):
            address = address.strip()
            if re.search(r"/api\.php/provide/vod(?:/|\?|$)", address, re.I):
                return address, "cms"
            if api == "csp_AppYsV2" and re.fullmatch(r"https?://[^/?#]+/api\.php/app/?", address):
                return address.rstrip("/") + "/", "app"
    return None, "plugin"


def _mac_sites(site):
    # A declarative MacCMS service list may point at regular web frontends.
    # Accept a station only when the conventional CMS API actually answers.
    if site.get("api") != "csp_MacCMS" or str(site.get("type")) != "3":
        return []
    ext = site.get("ext")
    if not isinstance(ext, dict):
        return []
    return [(origin.rstrip("/") + "/api.php/provide/vod/", "cms")
            for origin in _array(ext, "site", 3)
            if isinstance(origin, str) and re.fullmatch(r"https?://[^/?#]+/?", origin)]


async def _read(url, *, allow_http=False, public_dns=False, **params):
    options = {"public_dns": True} if public_dns else {}
    target = str(httpx2.URL(url).copy_merge_params(params)) if params else url
    if allow_http and url.startswith("http://"):
        # Only saved/probed HTTP stations get this transport. Query parameters
        # for these stations must come from the built-in adapter itself.
        if "?" in url:
            raise ValueError
        return _decode(await fnos_sites.fetch(target, tvbox_http=True, **options))
    return _decode(await fnos_sites.fetch(target, **options))


async def inspect(lines: list[str], upgrade: bool = False, *, allow_http: bool = False, public_dns: bool = False):
    """Share one time, connection and request budget across an entire paste."""
    slots = asyncio.Semaphore(8)
    available = _MAX_NODES

    async def fetch(url, **params):
        nonlocal available
        async with slots:
            if not available:
                raise OverflowError
            available -= 1
            async with asyncio.timeout(4):
                return await _read(url, allow_http=allow_http, public_dns=public_dns, **params)

    async def visit(report, parent, raw, kind, depth, inherited=()):
        if not isinstance(raw, str) or not raw.strip() or raw.startswith("//") or not raw.strip().isprintable():
            return report.note("缺少有效地址")
        raw = raw.strip()
        if raw.startswith("//") or "\\" in raw:
            return report.note("缺少有效地址")
        try:
            if raw.lower().startswith("http://"):
                if upgrade:
                    raw = "https://" + raw[7:]
                elif not allow_http:
                    return report.note("含 HTTP 地址，可选择按原址读取或检查 HTTPS 版本")
                else:
                    raw = "http://" + raw[7:]
            if parent and not raw.startswith(("https://", "http://", "./", "../", "/")):
                if not (kind in ("box", "live") and re.fullmatch(r"[\w./-]+\.(json|txt|m3u)", raw, re.I)):
                    return report.note("需要专用插件或不支持的地址格式")
            url = _url(urljoin(parent, raw) if parent else raw, allow_http=allow_http)
            if url.startswith("http://") and ("?" in url or inherited):
                return report.note("含参数或凭据的订阅请使用 HTTPS")
            if urlsplit(url).path.lower().endswith(_MEDIA):
                return report.note("这是播放地址，请使用订阅或频道清单")
        except ValueError:
            return report.note("请使用公网域名，HTTPS 仅限 443，HTTP 仅限 80 或 81")
        if url in report.visited:
            return report.note("跳过重复地址")
        if depth > _MAX_DEPTH or len(report.visited) >= _MAX_PER_SOURCE:
            return report.note("已到检查上限，可单独添加子订阅")
        report.visited.add(url)
        def station(adapter):
            return Source(url, adapter, inherited, allow_http, public_dns)

        private = station(kind).private()
        if len(private) > 32:
            return report.note("订阅参数过多，请核对地址")
        try:
            if kind == "app":
                data = await fetch(url + "nav")
                if not any(isinstance(row, dict) and "type_id" in row for row in _array(data, "list")):
                    raise ValueError
                report.sources.append(station(kind))
                return
            if kind in ("cms", "xml", "t4"):
                data = await fetch(url, ac="list")
                _rows(data)
                report.sources.append(station("xml" if data.get("_xml") else kind))
                return
            try:
                data = await fetch(url)
            except fnos_sites.Moved as moved:
                # Preserve relative child paths at the final subscription URL.
                # A redirect never inherits query credentials or weakens HTTPS.
                if (not moved.location.startswith(("https://", "http://", "/", "./", "../"))
                        or not moved.location.isprintable() or moved.location.startswith("//") or len(moved.location) > 4096):
                    return report.note("订阅跳转地址不受支持")
                target = urljoin(url, moved.location)
                if target.startswith("http://") and not url.startswith("http://"):
                    return report.note("已阻止 HTTPS 跳转至 HTTP")
                if urlsplit(url).query and urlsplit(url).netloc != urlsplit(target).netloc:
                    return report.note("含参数的订阅不能跨站跳转")
                return await visit(report, url, target, kind, depth + 1, private)
            except fnos_sites.NonPublicHost:
                raise
            except (_WebPage, fnos_sites.MissingPage):
                if not re.search(r"/api\.php/provide/vod/?$", urlsplit(url).path, re.I):
                    raise
                data = {}
            except ValueError:
                data = {}
            if "list" in data:
                _rows(data)
                report.sources.append(station("xml" if data.get("_xml") else "cms"))
                return
            channels = next(_channels(data, url, allow_http), None)
            if channels:
                report.sources.append(station("live"))
            if kind == "live" or "channels" in data and not any(k in data for k in ("sites", "urls", "lives")):
                if not channels:
                    if not allow_http and next(_channels(data, url, True), None):
                        report.note("频道使用 HTTP，请确认风险后选择按原址读取")
                    else:
                        report.note("未识别到可直放的频道")
                return
            if not any(key in data for key in ("sites", "urls", "lives", "storeHouse")):
                details = await fetch(url, ac="list")
                _rows(details)
                report.sources.append(station("xml" if details.get("_xml") else "cms"))
                return
            children, wrapped = [], []
            for entry in _array(data, "urls") + _array(data, "storeHouse"):
                address = entry.get("url") or entry.get("sourceUrl") if isinstance(entry, dict) else entry
                children.append((address, "box"))
            for site in _array(data, "sites", 300):
                if not isinstance(site, dict):
                    continue
                address, adapter = _site(site)
                if adapter == "plugin":
                    if endpoints := _mac_sites(site):
                        wrapped.extend(endpoints)
                    else:
                        report.note("需要专用插件，已跳过")
                elif adapter == "app":
                    wrapped.append((address, adapter))
                else:
                    children.append((address, adapter))
            for group in _array(data, "lives"):
                if isinstance(group, dict) and group.get("url"):
                    children.append((group["url"], "live"))
            children.extend(wrapped)
            if not children and not report.sources and not report.notes:
                report.note("没有可用站点")
            # Schedule each level cooperatively. The visit counter is checked
            # before network I/O so a cyclic or wide store stays bounded.
            for offset in range(0, len(children), 8):
                if len(report.visited) >= _MAX_PER_SOURCE:
                    report.note("已到检查上限，可单独添加子订阅")
                    break
                await asyncio.gather(*(visit(report, url, value, adapter, depth + 1, private)
                                       for value, adapter in children[offset:offset + 8]))
        except OverflowError:
            report.note("已到本次检查上限，请分批添加")
        except TimeoutError:
            report.note("连接超时")
        except fnos_sites.VirtualHost:
            report.note("DNS 返回代理虚拟地址，可启用备用 DNS 后重新检查")
        except fnos_sites.NonPublicHost:
            report.note("域名解析到非公网地址，出于安全原因已拦截。请检查部署机或容器 DNS；备用 DNS 仅适用于代理虚拟地址")
        except fnos_sites.MissingPage:
            report.note("地址不存在或已下线（404）")
        except _WebPage:
            report.note("返回了网页，请检查订阅地址或客户端要求")
        except _UnknownFormat:
            report.note("无法识别配置，可能需要专用客户端")
        except providers._FAILURES:
            report.note("无法读取订阅或接口格式不兼容")

    async def root(report, line):
        try:
            address = _pasted(line)
        except ValueError:
            if re.search(r"https?:/[^/]", line, re.I):
                report.note("地址缺少斜杠，请使用 https:// 或 http:// 开头")
            else:
                report.note("请核对地址，每行粘贴一条完整链接")
            return
        try:
            await visit(report, "", address, "box", 0)
        except asyncio.CancelledError:
            report.note("检查超时，仅保留已验证的站点")
            raise

    reports = [Report(i) for i, line in enumerate(lines, 1) if input_line(line)]
    try:
        async with asyncio.timeout(_IMPORT_SECONDS):
            await asyncio.gather(*(root(report, lines[report.line - 1]) for report in reports))
    except TimeoutError:
        pass
    return reports


def options(reports, existing):
    old = {s.url: (index, s) for index, s in enumerate(map(Source.decode, existing))}
    seen = set()
    sources, public = [], []
    # Prefer one station from each submitted line, then their backup sites.
    for i, group in enumerate(zip_longest(*(rep.sources for rep in reports)), 1):
        for report, source in zip(reports, group):
            if not source:
                continue
            option = {"line": report.line, "label": f"站点 {i} · {_LABELS[source.kind]}"}
            if source.url in old:
                index, saved = old[source.url]
                if (source.allow_http, source.public_dns) != (saved.allow_http, saved.public_dns):
                    option["replace"] = index
                else:
                    report.note("已添加或重复的站点")
                    continue
            if source.url in seen:
                report.note("已添加或重复的站点")
                continue
            seen.add(source.url)
            public.append(option)
            sources.append(source.encode())
    return sources, public


async def _app_rows(source, params):
    base = source.url
    if "wd" in params:
        return _rows(await _read(base + "search", allow_http=source.allow_http, public_dns=source.public_dns, text=params["wd"], pg=1))

    async def detail(key):
        data = (await _read(base + "video_detail", allow_http=source.allow_http, public_dns=source.public_dns, id=key)).get("data")
        if not isinstance(data, dict) or str(data.get("vod_id")) != key:
            raise ValueError
        if not data.get("vod_play_url"):
            groups = []
            for line in _array(data, "vod_play_list", 8):
                if isinstance(line, dict):
                    links = [providers._label(item.get("name")).replace("#", "").replace("$", "") + "$" + link
                             for item in _array(line, "urls", 200)
                             if isinstance(item, dict) and (link := _media(item.get("url"), base, source.allow_http))]
                    groups.append("#".join(links))
            data["vod_play_url"] = "$$$".join(groups)
        return data

    # App-style detail endpoints accept one id at a time. Bound the fan-out
    # even for ambiguous titles, and do not discard a successful sibling.
    responses = await asyncio.gather(*(detail(key) for key in params["ids"].split(",")[:3]), return_exceptions=True)
    rows = [item for item in responses if isinstance(item, dict)]
    if not rows:
        raise ValueError
    return rows


async def search(source, query, number, timeout):
    """Return both playable matches and whether the title itself was found."""
    matched = False
    if source.kind == "live":
        try:
            async with asyncio.timeout(timeout):
                data = await _read(source.url, allow_http=source.allow_http, public_dns=source.public_dns)
                matches = []
                for name, address in _channels(data, source.url, source.allow_http):
                    score = 1 if query.title == "直播" else providers._score(query, name)
                    if score:
                        matches.append((score, providers.Choice(
                            label=f"{name} · 直播", provider=f"在线源 {number} · 直播", url=address,
                        )))
                return matches, bool(matches)
        except providers._FAILURES:
            return None, False

    # T4 stations may use opaque strings as content identifiers. Translate
    # them only within this request. Always keep the endpoint fixed.
    identifiers = {}

    async def read(_client, url, **params):
        nonlocal matched
        if source.kind == "xml" and params.get("ac") == "detail":
            params["ac"] = "videolist"
        if source.kind == "t4":
            if "wd" in params:
                params.pop("ac")
            elif "ids" in params:
                params["ids"] = ",".join(identifiers[key] for key in params["ids"].split(","))
        rows = (await _app_rows(source, params) if source.kind == "app"
                else _rows(await _read(source.url, allow_http=source.allow_http, public_dns=source.public_dns, **params)))
        for index, row in enumerate(rows, 1):
            if source.kind == "t4":
                raw = str(row.get("vod_id") or "")
                if "wd" in params and re.fullmatch(r"[^,\s\x00-\x1f]{1,256}", raw):
                    identifiers[str(index)] = raw
                row["vod_id"] = next((key for key, value in identifiers.items() if value == raw), "")
            if "wd" in params and providers._score(query, providers._label(row.get("vod_name"))):
                matched = True
        return rows

    results = await providers._cms(source.url, query, number, read_rows=read, timeout=timeout)
    return results, matched
