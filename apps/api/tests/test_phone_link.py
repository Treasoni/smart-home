"""Offline pairing: address changes, certificate renewals, authorization and malformed discovery."""

import hashlib
import ipaddress
import struct
import sys
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

from app import connect
from deploy import init
from deploy.product import mdns

HOST = "smart-home-12ab34cd.local"
IP = "192.168.7.9"
INSTANCE = HOST.split(".")[0] + "." + mdns.SERVICE


def query(*pairs, qclass=1):
    return mdns.HEADER.pack(42, 0, len(pairs), 0, 0, 0) + b"".join(
        mdns.wire(name) + mdns.QUESTION.pack(kind, qclass) for name, kind in pairs
    )


def decode(packet):
    _, flags, questions, answers, _, extra = mdns.HEADER.unpack_from(packet)
    assert not questions and flags == 0x8400
    offset = 12
    data = {}
    for _ in range(answers + extra):
        name, offset = mdns.decode_name(packet, offset)
        kind, cls, ttl, length = mdns.ANSWER.unpack_from(packet, offset)
        assert cls == (1 if kind == 12 else 0x8001) and 0 < ttl <= 60
        offset += mdns.ANSWER.size
        data[name, kind] = packet[offset : offset + length]
        offset += length
    assert offset == len(packet)
    return data


@pytest.mark.parametrize("ip", [IP, "10.12.42.2", "172.22.6.1"])
def test_phone_browses_service_and_resolves_new_address_without_secrets(ip):
    browse = query((mdns.SERVICE, 12), ("other.local", 1))
    answer, unicast = mdns.response_for(browse, HOST, ip)
    assert not unicast
    expected = {
        (mdns.SERVICE, 12): mdns.wire(INSTANCE),
        (INSTANCE, 33): struct.pack("!HHH", 0, 0, 8443) + mdns.wire(HOST),
        (INSTANCE, 16): b"\x03v=1",
        (HOST, 1): ipaddress.IPv4Address(ip).packed,
    }
    assert decode(answer) == expected
    packet = query((INSTANCE, 33), qclass=0x8001)
    # A second question sharing the service name via compression.
    packet = packet[:4] + b"\0\2" + packet[6:] + b"\xc0\x0c\x00\x10\x80\x01"
    reply, unicast = mdns.response_for(packet, HOST, ip)
    assert unicast and decode(reply) == {k: v for k, v in expected.items() if k[1] != 12}
    a_request = query((HOST.upper(), 1))
    reply, _ = mdns.response_for(a_request, HOST, ip)
    assert decode(reply) == {(HOST, 1): expected[HOST, 1]}
    legacy, unicast = mdns.response_for(a_request, HOST, ip, legacy=True)
    assert unicast and legacy[:2] == a_request[:2] and legacy[12:].startswith(a_request[12:])


def test_ignore_invalid_questions():
    packet = query((mdns.SERVICE, 12))
    for invalid in [packet[:i] for i in range(len(packet))] + [
        packet[:12] + b"\xc0\x0c" + packet[-4:],
        packet[:2] + b"\x84" + packet[3:],
        query((mdns.SERVICE, 1)),
        query(("fake.local", 255)),
        query((HOST, 1), qclass=5),
    ]:
        assert mdns.response_for(invalid, HOST, IP) is None
    for address in ["169.254.1.2", "127.0.0.1", "224.0.0.251", "bogus", "172.32.0.1", "192.168.2.066"]:
        assert mdns.response_for(packet, HOST, address) is None


def publish(path, pem):
    cert = x509.load_pem_x509_certificate(pem)
    path.write_bytes(cert.public_bytes(serialization.Encoding.DER))
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()


@pytest.fixture
def leaf(tmp_path, monkeypatch):
    path = tmp_path / "public.der"
    monkeypatch.setattr(connect, "PUBLIC_LEAF", path)
    return path


def test_normal_renewal_preserves_card_but_new_installation_does_not(leaf, tmp_path):
    active, custom = tmp_path / "tls", tmp_path / "custom"
    active.mkdir()
    custom.mkdir()
    chain, secret = init.issue(HOST, datetime.now(UTC) - timedelta(days=360))
    fingerprint = publish(leaf, chain)
    original = connect.phone_card(HOST, fingerprint)
    assert original and original.qr.startswith("data:image/png;base64,")
    key = x509.load_pem_x509_certificate(chain).public_key()
    spki = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert original.link == f"smarthome-lan://pair/v1/{HOST}/{hashlib.sha256(spki).hexdigest()}"
    (active / "server.crt").write_bytes(chain)
    (active / "server.key").write_bytes(secret)
    (active / "source").write_text("local:" + HOST)
    new = init.prepare_auto_tls("home", active, custom, active, HOST)
    assert new != fingerprint and new == publish(leaf, (active / "server.crt").read_bytes())
    assert connect.phone_card(HOST, new) == original
    assert connect.phone_card(HOST, fingerprint) is None
    other, _ = init.issue(HOST, datetime.now(UTC))
    replacement = connect.phone_card(HOST, publish(leaf, other))
    assert replacement.link != original.link


def test_reject_mismatched_key_at_renewal(tmp_path):
    (tmp_path / "source").write_text("local:" + HOST)
    (tmp_path / "server.crt").write_bytes(init.issue(HOST, datetime.now(UTC) - timedelta(days=360))[0])
    (tmp_path / "server.key").write_bytes(init.issue(HOST, datetime.now(UTC))[1])
    with pytest.raises(ValueError):
        init.prepare_auto_tls("home", tmp_path, tmp_path / "custom", tmp_path, HOST)


@pytest.mark.parametrize("name,age", [(HOST, -5), (HOST, 366), ("smart-home.local", 0), ("localhost", 0)])
def test_invalid_or_stale_public_files_are_not_pairable(leaf, name, age):
    pem, _ = init.issue(name, datetime.now(UTC) - timedelta(days=age))
    fp = publish(leaf, pem)
    assert connect.phone_card(HOST, fp) is None
    leaf.write_bytes(b"broken")
    assert connect.phone_card(HOST, fp) is None
    leaf.unlink()
    assert connect.phone_card(HOST, fp) is None


def test_cli_and_authenticated_local_admin_convey_same_identity(
    leaf, database, browser, owner, monkeypatch, capsys
):
    for name in ("SMART_HOME_BOX", "SMART_HOME_COMBINED", "SMART_HOME_AUTO_LAN"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SMART_HOME_LAN_HOST", HOST)
    database.parent.mkdir()
    (database.parent / "lan-host").write_text(HOST)
    fingerprint = publish(leaf, init.issue(HOST, datetime.now(UTC))[0])
    (database.parent / "tls.sha256").write_text(fingerprint)
    base = f"https://{IP}:8443"
    with browser(base) as admin, browser(base) as other:
        for client in (admin, other):
            client.headers.update({"X-Forwarded-Proto": "https", "Origin": base})
        assert admin.get("/api/connect").status_code == 401
        assert admin.post("/api/auth/setup", json=owner).status_code == 201
        member = {**owner, "username": "家人"}
        assert admin.post("/api/users", json={**member, "role": "member"}).status_code == 201
        assert other.post("/api/auth/login", json=member).status_code == 200
        assert other.get("/api/connect").status_code == 403
        info = admin.get("/api/connect").json()
        assert info["url"] == base + "/" and info["host"] == IP
        card = info["phone"]
        assert card["host"] == HOST and IP not in card["link"]
        assert card["link"] == connect.phone_card(HOST, fingerprint).link
        monkeypatch.setattr(sys, "argv", ["app.connect"])
        connect.main()
        output = capsys.readouterr().out
        assert card["link"] in output and IP not in output and owner["password"] not in output
        leaf.unlink()
        assert "phone" not in admin.get("/api/connect").json()
        with pytest.raises(SystemExit):
            connect.main()


def installer():
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "deploy" / "connection-card.py"
    spec = spec_from_file_location("phone_installer", path)
    tool = module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def test_export_does_not_install_or_read_ip(tmp_path, monkeypatch):
    tool = installer()
    file = tmp_path / "phone.png"
    calls = []
    monkeypatch.setattr(
        sys, "argv", ["connection-card.py", "--phone", "--container", "test-hub", "--png", str(file)]
    )
    monkeypatch.setattr(tool, "lan_ip", lambda ip: pytest.fail("public identity should not consult an address"))
    monkeypatch.setattr(tool.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(tool.subprocess, "check_output", lambda cmd, **kw: b"\x89PNG\r\n\x1a\ntest")
    tool.main()
    assert file.read_bytes().endswith(b"test")
    assert calls == [["docker", "exec", "--user", "10001:10001", "test-hub", "python", "-m", "app.connect"]]
    with pytest.raises(SystemExit):
        tool.main()
    assert file.read_bytes().endswith(b"test")


def test_discovery_uses_same_image_with_no_mounts_or_engine_access(monkeypatch):
    tool = installer()
    image = "sha256:" + "a" * 64
    calls = []
    monkeypatch.setattr(tool.sys, "platform", "linux")
    monkeypatch.setattr(tool.socket, "if_nameindex", lambda: [(1, "eth0")])
    monkeypatch.setattr(tool, "output", lambda *args: image if args[0] == "inspect" else "")
    monkeypatch.setattr(tool.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    tool.enable_discovery("test-hub", HOST, "eth0")
    assert len(calls) == 1
    cmd = calls[0]
    assert {"--read-only", "--pull=never", "--network=host", "--cap-drop=ALL", "10001:10001"} <= set(cmd)
    assert not {"-v", "--mount", "--privileged", "--volume"} & set(cmd)
    assert cmd[cmd.index(image) :] == [image, "/opt/product/mdns.py", "--host", HOST, "--interface", "eth0"]
    for host, nic in [("wrong.local", None), (HOST, "eth9"), (HOST, "--network"), (HOST, "eth0/..")]:
        with pytest.raises(ValueError):
            tool.enable_discovery("test-hub", host, nic)
    monkeypatch.setattr(tool, "output", lambda *args: image if args[0] == "inspect" else "existing")
    with pytest.raises(ValueError):
        tool.enable_discovery("test-hub", HOST, None)
    assert len(calls) == 1


def test_address_watcher_reannounces_when_ip_changes(monkeypatch):
    from unittest.mock import Mock

    old, new = "10.12.12.1", "10.12.12.8"
    networks = iter([{old}, {new}, set()])

    class Done(Exception):
        pass

    def interfaces(name):
        if not (current := next(networks)):
            raise Done
        return current

    sockets = []

    def open_socket(addresses):
        sock = Mock()
        sock.recvfrom.side_effect = TimeoutError
        sockets.append(sock)
        return sock

    clock = iter([1, 4, 7])
    monkeypatch.setattr(mdns, "time", Mock(monotonic=lambda: next(clock)))
    monkeypatch.setattr(mdns, "interfaces", interfaces)
    monkeypatch.setattr(mdns, "open_socket", open_socket)
    with pytest.raises(Done):
        mdns.serve(fixed_host=HOST)
    assert len(sockets) == 2
    for sock, ip in zip(sockets, [old, new], strict=True):
        packet, peer = sock.sendto.call_args[0]
        assert peer == ("224.0.0.251", 5353)
        assert decode(packet)[HOST, 1] == ipaddress.IPv4Address(ip).packed
        sock.close.assert_called_once()


def test_fresh_phone_lab_requires_separate_owner_card_after_restart(database, browser, owner, monkeypatch):
    from app import claim

    monkeypatch.setenv("SMART_HOME_REQUIRE_CLAIM", "1")
    with browser() as client:
        assert client.get("/api/auth/session").json()["claim"]["issued"] is False
        assert client.post("/api/auth/setup", json=owner).status_code in (400, 403, 409, 422)
        _, code = claim.issue(database)
    monkeypatch.delenv("SMART_HOME_REQUIRE_CLAIM")
    with browser() as client:
        assert client.get("/api/auth/session").json()["claim"]["issued"] is True
        assert client.post("/api/auth/setup", json=owner).status_code in (400, 403, 422)
        assert client.post("/api/auth/setup", json={**owner, "claim_code": code}).status_code == 201
        assert client.post("/api/auth/setup", json={**owner, "claim_code": code}).status_code == 409


def test_multicast_fallback_stays_on_selected_private_interface(monkeypatch):
    from unittest.mock import Mock

    sock = Mock()
    sock.setsockopt.side_effect = OSError(mdns.errno.ENOPROTOOPT, "unavailable")
    monkeypatch.setattr(mdns.sys, "platform", "linux")
    lookup = Mock(return_value={IP: 11})
    monkeypatch.setattr(mdns, "linux_addresses", lookup)
    mdns.broadcast(sock, IP, b"hello", "eth1")
    lookup.assert_called_once_with("eth1")
    chunks, controls, _, target = sock.sendmsg.call_args[0]
    assert chunks == [b"hello"] and target == ("224.0.0.251", 5353)
    assert struct.unpack("=I4s4s", controls[0][2]) == (11, ipaddress.IPv4Address(IP).packed, bytes(4))
    sock.sendto.assert_not_called()
    lookup.return_value = {}
    with pytest.raises(OSError):
        mdns.broadcast(sock, IP, b"no-fallback", "eth1")
    assert sock.sendmsg.call_count == 1
