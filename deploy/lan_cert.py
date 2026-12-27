"""签发或检查仅供本机部署使用的家庭 HTTPS 证书，不修改系统信任库。"""

import argparse
import os
import tempfile
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError


NETWORKS = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
PEM = serialization.Encoding.PEM


def _ip(value: str) -> x509.IPAddress:
    address = IPv4Address(value)
    if not any(address in network for network in NETWORKS):
        raise ValueError("请指定家庭局域网的 RFC 1918 IPv4 地址")
    return x509.IPAddress(address)


def _certificate(path: Path) -> x509.Certificate:
    data = path.read_bytes()
    cert = x509.load_pem_x509_certificate(data)
    # ca.crt can leave the server. Refuse bundles or accidentally appended keys.
    if cert.public_bytes(PEM).strip() != data.strip():
        raise ValueError(f"{path.name} 应仅包含一张 PEM 证书")
    return cert


def _key(path: Path, cert: x509.Certificate) -> ec.EllipticCurvePrivateKey:
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError(f"{path.name} 权限过宽，请将权限设为 0600")
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.public_key() != cert.public_key():
        raise ValueError(f"{path.name} 与证书不匹配")
    return key


def _root(directory: Path) -> x509.Certificate:
    root = _certificate(directory / "ca.crt")
    root.verify_directly_issued_by(root)
    if not root.not_valid_before_utc <= datetime.now(UTC) < root.not_valid_after_utc:
        raise ValueError("根证书不在有效期内")
    if not root.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
        raise ValueError("根证书缺少 CA 标记")
    return root


def _verify(root: x509.Certificate, leaf: x509.Certificate, ip: x509.IPAddress) -> None:
    try:
        verifier = PolicyBuilder().store(Store([root])).build_server_verifier(ip)
        verifier.verify(leaf, [])
    except VerificationError as exc:
        raise ValueError("服务证书校验失败，请核对地址、证书链和有效期") from exc


def check(directory: Path, ip: str) -> str:
    """检查部署文件并返回根证书指纹。日常运行不需要根私钥。"""
    address = _ip(ip)
    root = _root(directory)
    if (directory / "ca.key").exists():
        _key(directory / "ca.key", root)
    server = directory / "server"
    leaf = _certificate(server / "tls.crt")
    _verify(root, leaf, address)
    _key(server / "tls.key", leaf)
    return root.fingerprint(hashes.SHA256()).hex(":").upper()


def _builder(name: x509.Name, key: ec.EllipticCurvePrivateKey, root: x509.Certificate | None = None):
    now = datetime.now(UTC)
    public = key.public_key()
    ca = root is None
    expiry = now + timedelta(days=3650) if ca else min(root.not_valid_after_utc, now + timedelta(days=365))
    return (
        x509.CertificateBuilder().subject_name(name).public_key(public)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(expiry)
        .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=not ca, key_cert_sign=ca, crl_sign=ca, content_commitment=False,
            key_encipherment=False, data_encipherment=False, key_agreement=False,
            encipher_only=False, decipher_only=False,
        ), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False)
    )


def _write_key(path: Path, key: ec.EllipticCurvePrivateKey) -> None:
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
        output.write(key.private_bytes(PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def issue(directory: Path, ip: str, *, renew: bool = False) -> str:
    """初始化时拒绝覆盖任何证书或密钥，续签时保留原始信任链。"""
    address = _ip(ip)
    server = directory / "server"
    root_cert, root_key = directory / "ca.crt", directory / "ca.key"
    tls_cert, tls_key = server / "tls.crt", server / "tls.key"
    paths = (root_cert, root_key, tls_cert, tls_key)
    if any(path.is_symlink() for path in (directory, server, *paths)):
        raise ValueError("证书目录和文件不能使用符号链接")

    if renew:
        root = _root(directory)
        ca_key = _key(root_key, root)
        old = _certificate(tls_cert)
        old.verify_directly_issued_by(root)  # Renewal must also work after leaf expiry.
        key = _key(tls_key, old)
    else:
        if any(path.exists() for path in paths):
            raise FileExistsError("已有证书或密钥，拒绝覆盖。请用 check 检查或用 renew 续签")
        ca_key = ec.generate_private_key(ec.SECP256R1())
        key = ec.generate_private_key(ec.SECP256R1())
        ca_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Smart Home Local CA")])
        root = _builder(ca_name, ca_key).issuer_name(ca_name).sign(ca_key, hashes.SHA256())

    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, ip)])
    leaf = (
        _builder(name, key, root).issuer_name(root.subject)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName([address]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    _verify(root, leaf, address)
    if renew:
        # Only replace one file. A failed renewal leaves the old pair usable.
        with tempfile.NamedTemporaryFile(dir=server, delete=False) as output:
            temporary = Path(output.name)
            output.write(leaf.public_bytes(PEM))
        try:
            temporary.replace(tls_cert)
        finally:
            temporary.unlink(missing_ok=True)
    else:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        server.mkdir(mode=0o700, exist_ok=True)
        _write_key(root_key, ca_key)
        _write_key(tls_key, key)
        with root_cert.open("xb") as output:
            output.write(root.public_bytes(PEM))
        with tls_cert.open("xb") as output:
            output.write(leaf.public_bytes(PEM))
    return check(directory, ip)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "renew", "check"])
    parser.add_argument("ip")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "check":
            fingerprint = check(args.directory, args.ip)
        else:
            fingerprint = issue(args.directory, args.ip, renew=args.action == "renew")
        print("根证书 SHA-256", fingerprint)
        print("根证书有效期至", _certificate(args.directory / "ca.crt").not_valid_after_utc)
        print("服务证书有效期至", _certificate(args.directory / "server/tls.crt").not_valid_after_utc)
    except (OSError, TypeError, ValueError, InvalidSignature, UnsupportedAlgorithm, x509.ExtensionNotFound) as exc:
        parser.exit(1, f"证书操作失败，请检查密钥、证书和目录。{exc}\n")
