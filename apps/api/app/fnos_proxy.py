"""Explicit HTTP CONNECT proxy for public HTTPS content only."""
import http.client
import ipaddress
import re
from urllib.parse import urlsplit

from .settings import _active


def normalize(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    match = re.fullmatch(r"(?:http://)?([0-9.]+)(?::([0-9]{1,5}))?/?", value)
    if not match:
        raise ValueError
    ip = ipaddress.IPv4Address(match[1])
    port = int(match[2] or 7890)
    if (not 1 <= port <= 65535 or ip.is_loopback or ip.is_multicast or ip.is_link_local
            or ip.is_reserved or str(ip).startswith("0.") or str(ip) == "168.63.129.16"):
        raise ValueError
    return f"http://{ip}:{port}"


def proxy() -> str:
    # Never take a proxy from the host's environment.
    return _active.get().get("FNOS_PROXY", "")


def https(host: str) -> http.client.HTTPSConnection:
    if not (url := proxy()):
        return http.client.HTTPSConnection(host, timeout=4)
    link = urlsplit(url)
    connection = http.client.HTTPSConnection(link.hostname, link.port, timeout=4)
    connection.set_tunnel(host, 443)
    return connection
