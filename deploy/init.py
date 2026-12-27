"""Networkless first-start job. Never print keys, pairing codes or PEM data."""
import ipaddress
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as pem
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def write(path: Path, data: bytes):
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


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


def prepare_tls(tls: Path, custom: Path, setup: Path, host: str):
    now = datetime.now(timezone.utc)
    crt, key = custom / "server.crt", custom / "server.key"
    active, private, marker = tls / "server.crt", tls / "server.key", tls / "source"
    if crt.is_symlink() or key.is_symlink():
        raise ValueError("Link in certificate directory")
    if crt.exists() or key.exists():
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
    write(private, secret)
    write(active, chain)
    write(marker, source)
    fingerprint = cert.fingerprint(hashes.SHA256()).hex(":").upper()
    write(setup / "tls.sha256", (fingerprint + "\n").encode("ascii"))


if __name__ == "__main__":
    os.umask(0o077)
    setup = Path("/setup-data")
    try:
        # Only touch each mount root, never recurse into an existing library.
        os.chown(setup, 10001, 10001)
        os.chmod(setup, 0o700)
        os.chown("/catalog", 10001, 10001)
        os.chmod("/catalog", 0o755)
        os.chown("/openlist", 1001, 1001)
        os.chmod("/tls", 0o700)
        prepare_tls(Path("/tls"), Path("/certs"), setup, os.getenv("CINEMA_TLS_HOST", "").strip())
        os.chown(setup / "tls.sha256", 10001, 10001)
    except OSError:
        raise SystemExit("检查 setup-data 和持久卷的写入权限，以及 certs 下的证书与私钥是否齐全。") from None
    except Exception:
        raise SystemExit("检查证书主机名、有效期、配套私钥和 PEM 格式。") from None
