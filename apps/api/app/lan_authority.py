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
