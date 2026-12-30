"""Request-local HTTPS addresses for the combined, automatically addressed box."""

import os
from ipaddress import IPv4Address, IPv4Network

from fastapi import Request


PRIVATE_IPV4 = tuple(IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def auto_lan_enabled() -> bool:
    if os.getenv("SMART_HOME_AUTO_LAN") != "1":
        return False
    if os.getenv("SMART_HOME_BOX") != "1" or os.getenv("SMART_HOME_COMBINED") != "1":
        raise ValueError("自动局域网地址仅适用于盒子合装模式")
    if (os.getenv("SMART_HOME_LAN_IP") or os.getenv("FNOS_TLS_HOST")
            or os.getenv("SMART_HOME_HTTPS_PORT", "8443") != "8443"
            or os.getenv("CINEMA_LAN_PORT", "18622") != "18622"):
        raise ValueError("自动局域网地址不接受固定 IP 或自定义端口")
    return True


def health_probe(request: Request) -> bool:
    """Only the local product health probes may use a loopback Host."""
    headers = request.headers
    return (request.method == "GET" and request.scope["path"] == "/api/health"
            and headers.getlist("host") in (["127.0.0.1:8000"], ["127.0.0.1:8080"])
            and headers.getlist("x-forwarded-proto") in ([], ["http"]))


def lan_address(request: Request, ports: tuple[str, ...]) -> str | None:
    """The gateway sets the protocol. Never infer a host from the peer or proxy headers."""
    headers = request.headers
    if (len(headers.getlist("host")) != 1 or headers.getlist("x-forwarded-proto") != ["https"]
            or any(key in headers for key in ("forwarded", "x-forwarded-host", "x-forwarded-port"))):
        return None
    address, _, port = headers["host"].partition(":")
    if port not in ports:
        return None
    try:
        ip = IPv4Address(address)
    except ValueError:
        return None
    if str(ip) != address or not any(ip in network for network in PRIVATE_IPV4):
        return None
    return address
