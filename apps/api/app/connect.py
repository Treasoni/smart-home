"""Administrator view of the LAN login address, certificate pin and QR code."""

import base64
import io
from ipaddress import IPv4Address
from pathlib import Path
import re

import qrcode
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from qrcode.image.pure import PyPNGImage

from .lan_authority import LAN_HOST, PRIVATE_IPV4
from .security import authorized

router = APIRouter(prefix="/api/connect", tags=["connect"])
FINGERPRINT = re.compile(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}")


class ConnectInfo(BaseModel):
    available: bool = True
    host: str
    url: str
    fingerprint: str
    qr: str


def qr_image(text: str) -> str:
    stream = io.BytesIO()
    qrcode.make(text, image_factory=PyPNGImage, box_size=6, border=4).save(stream)
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


@router.get("")
def connection(request: Request) -> ConnectInfo:
    with authorized(request, admin=True):
        if not request.app.state.auto_lan:
            raise HTTPException(404, "当前部署不支持扫码连接")
        # start.py publishes only the public name and certificate pin here.
        data = Path(request.app.state.db_path).parent
        try:
            host = (data / "lan-host").read_text(encoding="ascii").strip()
            fingerprint = (data / "tls.sha256").read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            raise HTTPException(503, "连接信息尚未准备好，请稍后重试") from None
        if not LAN_HOST.fullmatch(host) or not FINGERPRINT.fullmatch(fingerprint):
            raise HTTPException(503, "连接信息尚未准备好，请稍后重试")
        address, _, port = request.headers.get("host", "").partition(":")
        try:
            ip = IPv4Address(address)
        except ValueError:
            pass
        else:
            if port == "8443" and any(ip in block for block in PRIVATE_IPV4):
                host = str(ip)
        url = f"https://{host}:8443/"
        return ConnectInfo(host=host, url=url, fingerprint=fingerprint, qr=qr_image(url))
