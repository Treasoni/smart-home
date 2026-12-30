"""Certificate helpers for the offline wall initializer. Never print keys, pairing codes or PEM data."""
import ipaddress
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization as pem
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def write(path: Path, data: bytes):
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def issue(host: str, now: datetime):
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if host not in ("", "localhost", "0.0.0.0", "127.0.0.1"):
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            if any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-." for c in host.lower()):
                raise ValueError("Invalid certificate host")
            names.append(x509.DNSName(host))
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Smart Home Cinema")])
    cert = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(pem.Encoding.PEM), key.private_bytes(
        pem.Encoding.PEM, pem.PrivateFormat.PKCS8, pem.NoEncryption()
    )


def _certificate(tls: Path, custom: Path, host: str, *, require_custom=False):
    now = datetime.now(timezone.utc)
    crt, key = custom / "server.crt", custom / "server.key"
    active, private, marker = tls / "server.crt", tls / "server.key", tls / "source"
    if crt.is_symlink() or key.is_symlink():
        raise ValueError("Link in certificate directory")
    if require_custom or crt.exists() or key.exists():
        chain, secret = crt.read_bytes(), key.read_bytes()
        source = b"custom"
    else:
        previous = marker.read_bytes() if marker.exists() else b""
        if previous == b"custom":
            raise ValueError("Missing user certificate")
        source = b"local:" + host.encode("ascii")
        if previous == source and active.exists() and private.exists():
            chain, secret = active.read_bytes(), private.read_bytes()
            if x509.load_pem_x509_certificate(chain).not_valid_after_utc < now + timedelta(days=14):
                chain, secret = issue(host, now)
        else:
            chain, secret = issue(host, now)

    cert = x509.load_pem_x509_certificate(chain)
    public_key = pem.load_pem_private_key(secret, password=None).public_key()
    if public_key != cert.public_key() or not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
        raise ValueError("Invalid certificate")
    fingerprint = cert.fingerprint(hashes.SHA256()).hex(":").upper()
    return {"server.key": secret, "server.crt": chain, "source": source,
            "tls.sha256": (fingerprint + "\n").encode("ascii")}


def prepare_tls(tls: Path, custom: Path, setup: Path, host: str):
    for name, data in _certificate(tls, custom, host).items():
        write((setup if name == "tls.sha256" else tls) / name, data)


def _active(tls: Path) -> Path:
    """Read the managed pointer once so the wall never mixes generations."""
    link = tls / ".active"
    if not link.is_symlink():
        return tls  # First boot or an existing flat directory.
    slot = os.readlink(link)
    if slot not in (".cert-a", ".cert-b") or (tls / slot).is_symlink() or not (tls / slot).is_dir():
        raise ValueError("Invalid TLS directory")
    return tls / slot


def prepare_auto_tls(product: str, tls: Path, custom: Path, setup: Path) -> str:
    """One hub issuer, one read-only consumer. Keep at most two complete generations."""
    current = _active(tls)
    wall = product == "wall"
    if wall:
        custom = _active(custom)
    try:
        files = _certificate(current, custom, "smart-home.local", require_custom=wall)
    except (TypeError, UnsupportedAlgorithm) as exc:
        raise ValueError("Unsupported certificate or key") from exc
    if current == tls or any((current / name).read_bytes() != data for name, data in files.items()):
        # Only an inactive directory is ever written. Publish one relative
        # pointer, which works from both /tls and the wall's /certs mount.
        inactive = tls / (".cert-b" if current.name == ".cert-a" else ".cert-a")
        if inactive.is_symlink():
            raise ValueError("Invalid TLS directory")
        inactive.mkdir(mode=0o700, exist_ok=True)
        for name, data in files.items():
            write(inactive / name, data)
        with TemporaryDirectory(dir=tls) as staging:
            pointer = Path(staging) / ".active"
            pointer.symlink_to(inactive.name)
            os.replace(pointer, tls / ".active")
    # Keep the original nginx paths and the public fingerprint diagnostic.
    for name in files:
        alias = tls / name
        if alias.is_symlink() and os.readlink(alias) == ".active/" + name:
            continue
        with TemporaryDirectory(dir=tls) as staging:
            link = Path(staging) / name
            link.symlink_to(".active/" + name)
            os.replace(link, alias)
    if wall:
        shown = setup / "tls.sha256"
        if shown.is_symlink() or not shown.exists() or shown.read_bytes() != files["tls.sha256"]:
            write(shown, files["tls.sha256"])
            if os.geteuid() == 0:
                os.chown(shown, 10001, 10001, follow_symlinks=False)
    return files["tls.sha256"].decode("ascii").strip()
