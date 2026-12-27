"""Check the deploy tool in temporary directories, without modifying OS trust."""

import os
import runpy
import ssl
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

SCRIPT = Path(__file__).resolve().parents[3] / "deploy/lan_cert.py"
tool = runpy.run_path(str(SCRIPT))
issue, check = tool["issue"], tool["check"]
IP = "192.168.50.10"


def handshake(directory, host, *, trust):
    """Exercise OpenSSL's normal chain and IP checks through an in-memory TLS connection."""
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(directory / "server/tls.crt", directory / "server/tls.key")
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if trust:
        client.load_verify_locations(cafile=str(directory / "ca.crt"))
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    connection = client.wrap_bio(incoming, outgoing, server_hostname=host)
    peer = server.wrap_bio(outgoing, incoming, server_side=True)
    for _ in range(8):
        try:
            connection.do_handshake()
        except ssl.SSLWantReadError:
            pass
        try:
            peer.do_handshake()
        except ssl.SSLWantReadError:
            continue
        assert connection.getpeercert()["subjectAltName"] == (("IP Address", host),)
        return
    pytest.fail("TLS 握手未完成")


def test_chain_requires_matching_address_and_trust(tmp_path):
    fingerprint = issue(tmp_path, IP)
    root = x509.load_pem_x509_certificate((tmp_path / "ca.crt").read_bytes())
    assert fingerprint == root.fingerprint(hashes.SHA256()).hex(":").upper()
    assert check(tmp_path, IP) == fingerprint
    if os.name == "posix":
        for path in ("ca.key", "server/tls.key"):
            assert (tmp_path / path).stat().st_mode & 0o777 == 0o600
    handshake(tmp_path, IP, trust=True)
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(tmp_path, IP, trust=False)
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(tmp_path, "192.168.50.11", trust=True)
    with pytest.raises(ValueError):
        check(tmp_path, "192.168.50.11")


def test_renew_preserves_trust_and_changes_only_server_certificate(tmp_path):
    fingerprint = issue(tmp_path, IP)
    old = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with pytest.raises(FileExistsError):
        issue(tmp_path, IP)
    assert all(p.read_bytes() == data for p, data in old.items())
    new_ip = "10.5.1.22"
    assert issue(tmp_path, new_ip, renew=True) == fingerprint
    assert [p for p, data in old.items() if p.read_bytes() != data] == [tmp_path / "server/tls.crt"]
    handshake(tmp_path, new_ip, trust=True)
    (tmp_path / "ca.key").rename(tmp_path / "offline")
    assert check(tmp_path, new_ip) == fingerprint
    with pytest.raises(FileNotFoundError):
        issue(tmp_path, IP, renew=True)
    assert check(tmp_path, new_ip) == fingerprint


def test_expired_leaf_can_be_renewed(tmp_path):
    issue(tmp_path, IP)
    ca = serialization.load_pem_private_key((tmp_path / "ca.key").read_bytes(), password=None)
    path = tmp_path / "server/tls.crt"
    leaf = x509.load_pem_x509_certificate(path.read_bytes())
    builder = (
        x509.CertificateBuilder().issuer_name(leaf.issuer).subject_name(leaf.subject)
        .public_key(leaf.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(UTC) - timedelta(days=5))
        .not_valid_after(datetime.now(UTC) - timedelta(days=1))
    )
    for ext in leaf.extensions:
        builder = builder.add_extension(ext.value, ext.critical)
    path.write_bytes(builder.sign(ca, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
    with pytest.raises(ValueError):
        check(tmp_path, IP)
    issue(tmp_path, IP, renew=True)
    handshake(tmp_path, IP, trust=True)


@pytest.mark.parametrize("path", ["ca.key", "server/tls.key", "server/tls.crt"])
def test_reject_mismatched_private_key_or_chain(tmp_path, path):
    first, other = tmp_path / "first", tmp_path / "other"
    issue(first, IP)
    issue(other, IP)
    (first / path).write_bytes((other / path).read_bytes())
    with pytest.raises(ValueError):
        check(first, IP)


@pytest.mark.parametrize("ip", ["localhost", "127.0.0.1", "0.0.0.0", "8.8.8.8", "172.32.0.1",
                                "169.254.1.1", "100.64.1.1", "::1", "192.168.0.1:8443"])
def test_invalid_addresses_never_create_keys(tmp_path, ip):
    with pytest.raises(ValueError):
        issue(tmp_path, ip)
    assert not list(tmp_path.iterdir())


def test_reject_root_bundle_with_private_material(tmp_path):
    issue(tmp_path, IP)
    with (tmp_path / "ca.crt").open("ab") as output:
        output.write((tmp_path / "ca.key").read_bytes())
    with pytest.raises(ValueError, match="PEM"):
        check(tmp_path, IP)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_reject_group_readable_private_key(tmp_path):
    issue(tmp_path, IP)
    (tmp_path / "server/tls.key").chmod(0o640)
    with pytest.raises(ValueError, match="0600"):
        check(tmp_path, IP)


def test_command_line_never_prints_keys(tmp_path):
    for action in ("init", "renew", "check"):
        result = subprocess.run([sys.executable, str(SCRIPT), action, "172.16.5.8", str(tmp_path)],
                                text=True, capture_output=True, check=True)
        assert check(tmp_path, "172.16.5.8") in result.stdout
        assert "PRIVATE KEY" not in result.stdout + result.stderr
