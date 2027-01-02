"""Validate addresses selected by the gateway or the opt-in Mac network service."""

import json
import math
import os
import re
import time
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

from fastapi import Request


PRIVATE_IPV4 = tuple(IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
LAN_HOST = re.compile(r"smart-home-[0-9a-f]{8}\.local")
PUBLIC_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
PUBLIC_HOST = re.compile(rf"(?:{PUBLIC_LABEL}\.)+{PUBLIC_LABEL}")
HOME_COOKIE = "smart_home_session"
PUBLIC_HOME_COOKIE = "__Host-" + HOME_COOKIE


@dataclass(frozen=True)
class MobileState:
    state: str
    ip: str = ""
    challenge: str = ""

    @property
    def host(self) -> str | None:
        return f"{self.ip}:8443" if self.ip and self.state in ("ready", "checking") else None


def mobile_state(directory: Path) -> MobileState:
    """An expired heartbeat must not authorize requests to a previous address."""
    try:
        # Read the heartbeat and the address from the same inode even if the
        # Mac replaces the file during a network transition.
        with (directory / "status.json").open("rb") as status:
            modified = os.fstat(status.fileno()).st_mtime
            data = json.load(status)
        age = time.time() - modified
        if not math.isfinite(age) or not -4 <= age < 15:
            return MobileState("stopped")
        state = data["state"]
        if state in ("offline", "error", "stopped"):
            return MobileState(state)
        if state not in ("checking", "ready", "confirm"):
            raise ValueError
        ip = IPv4Address(data["ip"])
        if str(ip) != data["ip"] or not any(ip in block for block in PRIVATE_IPV4):
            raise ValueError
        nonce = data["challenge"] if state == "confirm" else ""
        if state == "confirm" and not re.fullmatch(r"[0-9a-f]{32}", nonce):
            raise ValueError
        return MobileState(state, str(ip), nonce)
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return MobileState("stopped")


def lan_hostname() -> str | None:
    host = os.getenv("SMART_HOME_LAN_HOST")
    if host is not None and not LAN_HOST.fullmatch(host):
        raise ValueError("局域网名称配置无效")
    return host


def auto_lan_enabled(*, require_hostname: bool = True) -> bool:
    if os.getenv("SMART_HOME_AUTO_LAN") != "1":
        return False
    if os.getenv("SMART_HOME_BOX") != "1" or os.getenv("SMART_HOME_COMBINED") != "1":
        raise ValueError("自动局域网地址仅适用于盒子合装模式")
    if (os.getenv("SMART_HOME_LAN_IP") or os.getenv("FNOS_TLS_HOST")
            or os.getenv("SMART_HOME_HTTPS_PORT", "8443") != "8443"
            or os.getenv("CINEMA_LAN_PORT", "18622") != "18622"):
        raise ValueError("自动局域网地址不接受固定 IP 或自定义端口")
    if lan_hostname() is None and require_hostname:
        raise ValueError("局域网名称配置无效")
    return True


def health_probe(request: Request) -> bool:
    """Only the local product health probes may use a loopback Host."""
    headers = request.headers
    return (request.method == "GET" and request.scope["path"] == "/api/health"
            and headers.getlist("host") in (["127.0.0.1:8000"], ["127.0.0.1:8080"])
            and headers.getlist("x-forwarded-proto") in ([], ["http"]))


def https_host(request: Request) -> str | None:
    """Read the validated protocol and original host from the product gateway."""
    headers = request.headers
    if (len(headers.getlist("host")) != 1 or headers.getlist("x-forwarded-proto") != ["https"]
            or any(key in headers for key in ("forwarded", "x-forwarded-host", "x-forwarded-port"))):
        return None
    return headers["host"]


def public_address(request: Request, ingress: str = "1") -> str | None:
    """Only accept the current registered host on the dedicated ingress."""
    if request.headers.getlist("x-smart-home-public") != [ingress]:
        return None
    host = https_host(request)
    if host is None or len(host) > 253 or not PUBLIC_HOST.fullmatch(host):
        return None
    path = Path(os.getenv("SMART_HOME_PUBLIC_HOST_FILE", "/run/bridge/public-host"))
    try:
        with path.open("rb") as source:
            bound_host = source.read(255)
    except OSError:
        return None
    return host if bound_host == host.encode("ascii") + b"\n" else None


def lan_address(request: Request, ports: tuple[str, ...]) -> str | None:
    """The gateway sets the protocol. Never infer a host from the peer or proxy headers."""
    host = https_host(request)
    if host is None or "x-smart-home-public" in request.headers:
        return None
    authority, _, port = host.partition(":")
    if port not in ports:
        return None
    if authority == lan_hostname():
        return authority
    try:
        ip = IPv4Address(authority)
    except ValueError:
        return None
    if str(ip) != authority or not any(ip in network for network in PRIVATE_IPV4):
        return None
    return authority
