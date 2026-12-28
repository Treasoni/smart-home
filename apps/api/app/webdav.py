"""WebDAV path and XML validation for the cloud organizer."""
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

import httpx2

from .transfer_types import root_names

VIDEO = (".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mov", ".ts", ".m2ts", ".mts",
         ".mpg", ".mpeg", ".wmv", ".flv", ".rmvb", ".3gp")
MAX_XML_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 8192
PROPFIND = b'<propfind xmlns="DAV:"><prop><resourcetype/></prop></propfind>'
DAV = "{DAV:}"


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
