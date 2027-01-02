"""Administrator view of the LAN login address, certificate pin and QR code."""

import argparse
import base64
import hashlib
import io
import os
import re
import sys
from datetime import UTC, datetime
from ipaddress import IPv4Address
from pathlib import Path

import qrcode
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from qrcode.image.pure import PyPNGImage

from .lan_authority import LAN_HOST, PRIVATE_IPV4
from .security import authorized

router = APIRouter(prefix="/api/connect", tags=["connect"])
FINGERPRINT = re.compile(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}")
PUBLIC_LEAF = Path("/run/home-lan.der")


class PhoneCard(BaseModel):
    host: str
    link: str
    qr: str


class ConnectInfo(BaseModel):
    available: bool = True
    host: str
    url: str
    fingerprint: str
    qr: str
    phone: PhoneCard | None = Field(default=None, exclude_if=lambda value: value is None)


def qr_image(text: str) -> str:
    stream = io.BytesIO()
    qrcode.make(text, image_factory=PyPNGImage, box_size=6, border=4).save(stream)
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def lan_identity(data: Path) -> tuple[str, str] | None:
    """The administrator page and printed card use the same public files."""
    try:
        host = (data / "lan-host").read_text(encoding="ascii").strip()
        fingerprint = (data / "tls.sha256").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    if not LAN_HOST.fullmatch(host) or not FINGERPRINT.fullmatch(fingerprint):
        return None
    return host, fingerprint


def phone_card(host: str, fingerprint: str) -> PhoneCard | None:
    """Bind the printed name to the actual leaf. A DNS answer alone is never trusted."""
    if not LAN_HOST.fullmatch(host) or not FINGERPRINT.fullmatch(fingerprint):
        return None
    try:
        if PUBLIC_LEAF.is_symlink() or PUBLIC_LEAF.stat().st_size > 16384:
            return None
        cert = x509.load_der_x509_certificate(PUBLIC_LEAF.read_bytes())
        key = cert.public_key()
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        purposes = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        constraints = cert.extensions.get_extension_for_class(x509.BasicConstraints).value
        now = datetime.now(UTC)
        if (not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1)
                or constraints.ca or ExtendedKeyUsageOID.SERVER_AUTH not in purposes
                or cert.fingerprint(hashes.SHA256()).hex(":").upper() != fingerprint
                or host not in names.get_values_for_type(x509.DNSName)
                or not cert.not_valid_before_utc <= now < cert.not_valid_after_utc):
            return None
        spki = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    except (OSError, ValueError, UnsupportedAlgorithm, x509.ExtensionNotFound, x509.DuplicateExtension):
        return None
    link = f"smarthome-lan://pair/v1/{host}/{hashlib.sha256(spki).hexdigest()}"
    return PhoneCard(host=host, link=link, qr=qr_image(link))


@router.get("")
def connection(request: Request) -> ConnectInfo:
    with authorized(request, admin=True):
        if not request.app.state.auto_lan:
            raise HTTPException(404, "当前部署不支持扫码连接")
        # The API never opens the private TLS volume.
        identity = lan_identity(Path(request.app.state.db_path).parent)
        if not identity:
            raise HTTPException(503, "连接信息尚未准备好，请稍后重试")
        host, fingerprint = identity
        phone = None if request.state.remote else phone_card(host, fingerprint)
        address, _, port = request.headers.get("host", "").partition(":")
        try:
            ip = IPv4Address(address)
        except ValueError:
            pass
        else:
            if port == "8443" and any(ip in block for block in PRIVATE_IPV4):
                host = str(ip)
        url = f"https://{host}:8443/"
        return ConnectInfo(host=host, url=url, fingerprint=fingerprint, qr=qr_image(url), phone=phone)


def main():
    parser = argparse.ArgumentParser(description="在可信安装端生成不含 IP 和登录凭据的 Home 手机连接卡")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--host", action="store_true", help="只输出可用于局域网发现的公开中枢名称")
    output.add_argument("--png", action="store_true", help="将二维码 PNG 写入标准输出")
    args = parser.parse_args()
    data = Path(os.environ.get("SMART_HOME_DB", "/data/smart-home.sqlite3")).parent
    identity = lan_identity(data)
    card = phone_card(*identity) if identity else None
    if not card:
        parser.exit(1, "手机连接卡尚不可用。请检查中枢启动状态、专属本地名称和证书有效期。\n")
    if args.host:
        print(card.host)
    elif args.png:
        sys.stdout.buffer.write(base64.b64decode(card.qr.split(",", 1)[1]))
    else:
        print("在 Home 手机端扫描连接卡。启用认领保护的安装另需认领卡。")
        print(card.link)
        code = qrcode.QRCode(border=4)
        code.add_data(card.link)
        code.print_ascii(invert=True)


if __name__ == "__main__":
    main()
