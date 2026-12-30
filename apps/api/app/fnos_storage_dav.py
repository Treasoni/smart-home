"""Private LAN WebDAV. No redirects, ambient credentials or paths from playback URLs."""
import re
from contextlib import contextmanager, suppress
from email.utils import parsedate_to_datetime
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree

import httpx2

from . import fnos_cloud_files as dav, webdav
from .fnos_storage import BLOCK, Conflict, Entry, Missing, Reader, Storage, StorageError, _active, _temporary, parts, version

_PROPERTIES = (b'<propfind xmlns="DAV:"><prop><resourcetype/><getcontentlength/><getlastmodified/>'
               b'<getetag/><quota-available-bytes/></prop></propfind>')


def _field(properties, key):
    field = properties.get(webdav.DAV + key)
    return (field.text or "").strip() if field is not None and not len(field) else ""


def _entry(name, properties):
    if properties is None:
        return Entry(name, True, 0, 0, "")
    size = _field(properties, "getcontentlength")
    modified = _field(properties, "getlastmodified")
    tag = _field(properties, "getetag")
    if not re.fullmatch(r"\d{1,19}", size):
        raise StorageError("WebDAV 未提供文件大小，请检查共享设置。")
    mtime = 0.0
    if modified:
        with suppress(ValueError, OSError, OverflowError, TypeError):
            mtime = parsedate_to_datetime(modified).timestamp()
    return Entry(name, False, int(size), mtime, version(name, size, modified, tag))


class WebDAV(Storage):
    def __init__(self, config, address):
        super().__init__(config)
        ref = urlsplit(config["url"])
        self.base = parts(unquote(ref.path[1:])) + self.base
        self.origin = httpx2.URL(f"{ref.scheme}://{ref.netloc}")
        self.endpoint = self.origin.copy_with(host=address)
        self.client = httpx2.Client(auth=(config["user"], config["password"]), trust_env=False,
                                    follow_redirects=False, timeout=httpx2.Timeout(30, connect=5),
                                    headers={"Host": self.origin.netloc.decode("ascii"), "Accept-Encoding": "identity"})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.client.close()

    @staticmethod
    def _url(origin, path, folder=False):
        raw = "/" + quote("/".join(path)) + ("/" if folder and path else "")
        return origin.copy_with(raw_path=raw.encode("ascii"))

    @contextmanager
    def _request(self, method, path, ok, *, folder=False, headers=None, content=None):
        self.client.cookies.clear()
        try:
            with self.client.stream(method, self._url(self.endpoint, path, folder), headers=headers,
                                    content=content, extensions={"sni_hostname": self.origin.host}) as response:
                code = response.status_code
                if code in ok and response.headers.get("Content-Encoding", "identity") == "identity":
                    yield response
                elif code == 404:
                    raise Missing("找不到共享文件或目录，请检查路径。")
                elif code in (401, 403):
                    raise StorageError("WebDAV 拒绝访问，请检查账号和文件夹权限。")
                elif code in (409, 412):
                    raise Conflict("源文件变化或目标已存在，未覆盖已有内容。")
                elif code == 507:
                    raise StorageError("NAS 可用空间不足。")
                else:
                    raise StorageError("WebDAV 不支持此操作，请检查共享目录地址和服务权限。")
        except StorageError:
            raise
        except (httpx2.HTTPError, httpx2.InvalidURL, httpx2.StreamError, ValueError, OSError):
            raise StorageError("WebDAV 连接中断，请检查 NAS 网络和证书。") from None

    def _properties(self, path, *, children=False, folder=False):
        headers = {"Depth": "1" if children else "0", "Content-Type": "application/xml"}
        body = bytearray()
        with self._request("PROPFIND", path, (207,), folder=children or folder,
                           headers=headers, content=_PROPERTIES) as response:
            for block in response.iter_bytes(BLOCK):
                if len(body) + len(block) > webdav.MAX_XML_BYTES:
                    raise StorageError("WebDAV 目录过大，请选择较小的子目录。")
                body.extend(block)
        try:
            return dav._entries(body, self.origin, path, children)
        except (ElementTree.ParseError, ValueError, LookupError):
            raise StorageError("无法核实 WebDAV 目录内容，请核对共享目录。") from None

    def _stat(self, path):
        props = self._properties(path, folder=path == self.base)[path]
        return _entry(path[-1] if path else "", props)

    def _list(self, path):
        rows = self._properties(path, children=True)
        if rows[path] is not None:
            raise StorageError("请选择 WebDAV 文件夹。")
        for key, props in rows.items():
            if key != path:
                yield _entry(key[-1], props)

    def _free(self, path):
        # Quota is optional. A directory's PROPFIND need not include file properties.
        with self._request("PROPFIND", path, (207,), folder=True, headers={
                "Depth": "0", "Content-Type": "application/xml"}, content=_PROPERTIES) as response:
            data = bytearray()
            for block in response.iter_bytes(BLOCK):
                data.extend(block)
                if len(data) > webdav.MAX_XML_BYTES:
                    raise StorageError("WebDAV 目录响应过大。")
        try:
            root = ElementTree.fromstring(data, parser=ElementTree.XMLParser(target=webdav._Tree()))
            for stat in root.iter(webdav.DAV + "propstat"):
                if " 200" in stat.findtext(webdav.DAV + "status", ""):
                    value = stat.findtext(f"{webdav.DAV}prop/{webdav.DAV}quota-available-bytes", "")
                    if re.fullmatch(r"\d{1,20}", value):
                        return int(value)
        except (ElementTree.ParseError, ValueError, LookupError):
            pass
        return None

    def _mkdir(self, path):
        with self._request("MKCOL", path, (201, 405), folder=True) as response:
            if response.status_code == 201:
                return
        if self._properties(path, folder=True)[path] is not None:
            raise Conflict("目标位置已经有同名文件。")

    def _reader(self, path):
        properties = self._properties(path)[path]
        record = _entry(path[-1], properties)
        if record.is_dir:
            raise Missing("请选择视频文件。")
        tag = _field(properties, "getetag")
        response, chunks, position, pending = None, None, 0, b""

        def close():
            nonlocal response
            if response is not None:
                response.__exit__(None, None, None)
                response = None

        def read_at(offset, count):
            nonlocal response, chunks, position, pending
            if not response or offset != position:
                close()
                headers = {"Range": f"bytes={offset}-"}
                if dav._ETAG.fullmatch(tag):
                    headers["If-Match"] = tag
                request = self._request("GET", path, (200, 206), headers=headers)
                reply = request.__enter__()
                response = request
                if reply.status_code == 206:
                    expected = f"bytes {offset}-{record.size - 1}/{record.size}"
                    if reply.headers.get("Content-Range") != expected:
                        raise StorageError("WebDAV 返回的视频范围与请求不符。")
                elif offset:
                    raise StorageError("当前 WebDAV 不支持拖动播放进度。")
                chunks = reply.iter_bytes(BLOCK)
                position, pending = offset, b""
            if not pending:
                try:
                    pending = next(chunks, b"")
                except (httpx2.HTTPError, httpx2.StreamError):
                    raise StorageError("WebDAV 视频读取中断。") from None
            result, pending = pending[:count], pending[count:]
            position += len(result)
            return result

        return Reader(record, read_at, close)

    def _put(self, path, chunks, size, *, probe, cancelled=None):
        stage = path[:-1] + (_temporary(),)
        uploaded = False
        tag = ""
        try:
            with self._request("PUT", stage, (201,), content=iter(chunks), headers={
                    "If-None-Match": "*", "Content-Length": str(size)}) as reply:
                uploaded = True
                tag = reply.headers.get("ETag", "")
            properties = self._properties(stage)[stage]
            actual = _field(properties or {}, "getetag")
            # WsgiDAV omits quotes in PROPFIND. Only trust a byte-for-byte
            # match to a quoted strong validator obtained from this PUT.
            if actual and tag == f'"{actual}"':
                actual = tag
            if not dav._ETAG.fullmatch(actual) or (tag and tag != actual):
                raise StorageError("此 WebDAV 无法验证复制内容，请使用只读片库。")
            tag = actual
            if _entry(stage[-1], properties).size != size:
                raise StorageError("WebDAV 临时文件长度不符，已停止复制。")
            _active(cancelled)
            with self._request("MOVE", stage, (201,), headers={
                    "Destination": str(self._url(self.origin, path)), "Overwrite": "F", "If-Match": tag}):
                uploaded = False
            if probe:
                # Only the randomly named capability probe is ever removed.
                with self._request("DELETE", path, (200, 204), headers={"If-Match": tag}):
                    pass
        finally:
            if uploaded and dav._ETAG.fullmatch(tag):
                with suppress(StorageError):
                    with self._request("DELETE", stage, (200, 204), headers={"If-Match": tag}):
                        pass
