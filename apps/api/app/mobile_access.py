"""The connection card contains only the public HTTPS address, never a session."""
import base64
import io
import os
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal

import qrcode
from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from qrcode.image.pure import PyPNGImage

from .database import connect
from .lan_authority import mobile_state
from .security import authorized, current_user

router = APIRouter(prefix="/api/mobile-access", tags=["mobile access"])


@lru_cache(maxsize=8)
def qr_code(url: str) -> str:
    output = io.BytesIO()
    qrcode.make(url, image_factory=PyPNGImage, box_size=12, border=4,
                error_correction=qrcode.constants.ERROR_CORRECT_Q).save(output)
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def public_ca(request: Request) -> x509.Certificate | None:
    directory = request.app.state.mobile_dir
    configured = os.getenv("SMART_HOME_PUBLIC_CA")
    if not directory and not configured:
        return None
    path = directory / "ca.crt" if directory else Path(configured)
    try:
        if path.is_symlink() or path.stat().st_size > 16384:
            return None
        pem = path.read_bytes()
        cert = x509.load_pem_x509_certificate(pem)
        # Reject bundles, keys and end-entity certificates even after a mount mistake.
        if cert.public_bytes(serialization.Encoding.PEM).strip() != pem.strip():
            return None
        if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            return None
        cert.verify_directly_issued_by(cert)
        if cert.not_valid_before_utc <= datetime.now(UTC) < cert.not_valid_after_utc:
            return cert
    except (OSError, ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm, x509.ExtensionNotFound):
        pass
    return None


def local_only(request: Request) -> None:
    if request.state.lan:
        raise HTTPException(403, "请在中控主机的本机入口操作")


@router.get("")
def connection(request: Request) -> dict:
    # The Mac login screen can display public setup information. LAN visitors
    # must sign in first, and may not obtain the trust anchor from a new device.
    if request.state.lan:
        with authorized(request):
            pass
    directory = request.app.state.mobile_dir
    host = request.state.lan_host or request.app.state.lan_host
    mode = "box" if request.app.state.box else "fixed"
    if directory:
        mode = "mac"
        current = mobile_state(directory)
        if current.state != "ready":
            result = {"mode": mode, "state": current.state}
            if current.state == "confirm" and not request.state.lan:
                result["candidate"] = current.ip
                with connect(request.app.state.db_path) as db:
                    user = current_user(db, request)
                    if user and user.role == "admin":
                        result["challenge"] = current.challenge
            return result
        host = current.host
        if request.state.lan and request.state.lan_host != host:
            raise HTTPException(409, "家庭地址已更改，请在中控主机上重新扫码")
    if not host:
        return {"mode": mode, "state": "local"}
    cert = public_ca(request)
    if (directory or os.getenv("SMART_HOME_PUBLIC_CA")) and not cert:
        return {"mode": mode, "state": "error"}
    url = f"https://{host}/"
    return {"mode": mode, "state": "ready", "url": url, "qr": qr_code(url),
            "fingerprint": cert.fingerprint(hashes.SHA256()).hex(":").upper() if cert else None,
            "download": cert is not None and not request.state.lan}


@router.get("/ca.{kind}")
def certificate(request: Request, kind: Literal["crt", "cer"]) -> Response:
    local_only(request)
    cert = public_ca(request)
    if not cert:
        raise HTTPException(404, "家庭公开证书暂不可用")
    encoding = serialization.Encoding.DER if kind == "cer" else serialization.Encoding.PEM
    return Response(cert.public_bytes(encoding), media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": f'attachment; filename="Smart-Home-CA.{kind}"',
                             "X-Content-Type-Options": "nosniff"})


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge: str = Field(pattern=r"^[0-9a-f]{32}$")


@router.post("/approve", status_code=204)
def approve_network(request: Request, data: Approval) -> Response:
    local_only(request)
    if request.headers.getlist("origin") != [f"{request.url.scheme}://{request.headers['host']}"]:
        raise HTTPException(403, "请在本机入口确认家庭网络")
    with authorized(request, admin=True):
        directory = request.app.state.mobile_dir
        current = mobile_state(directory) if directory else None
        if not current or current.state != "confirm" or data.challenge != current.challenge:
            raise HTTPException(409, "网络已变化，请核对当前地址后重试")
        request.app.state.mobile_grant = data.challenge
    return Response(status_code=204)


@router.get("/grant")
def network_grant(request: Request) -> dict:
    """Only acknowledge a pending, approved host nonce. Accept no IP or command."""
    local_only(request)
    directory = request.app.state.mobile_dir
    current = mobile_state(directory) if directory else None
    if current and current.state == "confirm" and current.challenge == request.app.state.mobile_grant:
        return {"grant": current.challenge}
    return {"grant": None}
