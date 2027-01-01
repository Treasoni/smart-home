import asyncio
import importlib.util
import json
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
IP = "192.168.30.5"


@pytest.fixture
def mac(monkeypatch):
    if sys.platform == "win32":
        pytest.skip("macOS service needs POSIX file locking")
    monkeypatch.syspath_prepend(str(DEPLOY))
    spec = importlib.util.spec_from_file_location("test_mac_access_runtime", DEPLOY / "mac_lan.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def home(mac, tmp_path):
    directory = tmp_path / "home"
    certs = runpy.run_path(str(DEPLOY / "lan_cert.py"))
    certs["issue"](directory, IP)
    (directory / "access.json").write_text(json.dumps({"ip": IP, "port": 8443}))
    mac.initialize(directory)
    return directory


def test_mobile_directory_never_exports_a_key(mac, home):
    public = home / "mobile"
    assert {f.name for f in public.iterdir()} == {"ca.crt", "authority.inc", "status.json"}
    assert (public / "ca.crt").read_bytes() == (home / "ca.crt").read_bytes()
    assert all(b"PRIVATE KEY" not in f.read_bytes() for f in public.iterdir())
    assert mac.authority(IP) == (public / "authority.inc").read_bytes()
    assert all(f.stat().st_mode & 0o022 == 0 for f in public.iterdir())
    (home / "ca.crt").write_bytes((home / "ca.crt").read_bytes() + (home / "ca.key").read_bytes())
    with pytest.raises(ValueError):
        mac.initialize(home)
    assert b"PRIVATE KEY" not in (public / "ca.crt").read_bytes()
    for value in ["203.0.113.9", "127.0.0.1", "0.0.0.0", "::1", IP + ";", IP + ":8443", IP + "\n"]:
        with pytest.raises(ValueError):
            mac.authority(value)


def test_network_uses_verified_interface_and_gateway_not_current_ip(mac, monkeypatch):
    def read(ip, gateway="8:0:12:aa:b:cc", interface="en0"):
        monkeypatch.setattr(mac, "run", Mock(side_effect=[ip, "192.168.30.1", f"? at {gateway} on {interface}"]))
        return mac.network()

    first = read(IP)
    moved = read("192.168.30.17", "08:00:12:AA:0B:CC")
    assert first.ip != moved.ip and first.identity == moved.identity
    assert read(IP, "8:0:12:aa:b:cd").identity != first.identity
    assert read(IP, "ff:ff:ff:ff:ff:ff") is None
    assert read(IP, "00:00:00:00:00:00") is None
    assert read(IP, "(incomplete)") is None
    assert read(IP, interface="utun1") is None
    assert read("1.1.1.1") is None


def test_identity_change_requires_fresh_confirmation_even_at_same_ip(mac, home, monkeypatch):
    net = mac.Network(IP, "one")
    received = ""
    gateway = mac.Gateway(home, "sample", "image")
    gateway.relay = AsyncMock()
    gateway.configure = Mock()
    monkeypatch.setattr(mac, "network", lambda: net)
    monkeypatch.setattr(mac, "granted", lambda port, value: value == received)
    monkeypatch.setattr(mac.lan, "check_service", Mock())

    def status():
        data = json.loads((home / "mobile/status.json").read_text())
        assert "identity" not in data
        return data

    async def sequence():
        nonlocal net, received
        mac.approve_current(home, IP)
        await gateway.tick()
        assert status()["state"] == "ready"
        await gateway.tick()
        gateway.relay.start.assert_awaited_once_with(IP)
        net = mac.Network("192.168.30.16", "one")
        await gateway.tick()
        assert status()["ip"] == net.ip and status()["state"] == "ready"
        gateway.relay.close.assert_awaited_once()
        assert gateway.configure.call_count == 2
        net = mac.Network(net.ip, "two")
        await gateway.tick()
        assert status()["state"] == "confirm" and gateway.active is None
        first = status()["challenge"]
        await gateway.tick()
        assert first == status()["challenge"] and gateway.configure.call_count == 2
        net = mac.Network("192.168.30.17", "two")
        received = first
        await gateway.tick()
        await gateway.tick()
        assert status()["state"] == "confirm" and first != status()["challenge"]
        received = status()["challenge"]
        await gateway.tick()
        assert status()["state"] == "ready" and gateway.trusted(net)
        assert gateway.configure.call_count == 3
        net = None
        await gateway.tick()
        assert status()["state"] == "offline" and not status()["ip"] and gateway.active is None

    asyncio.run(sequence())


def test_changing_during_activation_does_not_publish_old_url(mac, home, monkeypatch):
    net = mac.Network(IP, "one")
    (home / "home-network").write_text(net.identity)
    gateway = mac.Gateway(home, "test", "image")
    gateway.relay = AsyncMock()
    gateway.configure = Mock()
    monkeypatch.setattr(mac, "network", Mock(side_effect=[net, net, mac.Network("10.1.0.12", "one")]))
    monkeypatch.setattr(mac.lan, "check_service", Mock())
    asyncio.run(gateway.tick())
    assert gateway.active is None and gateway.state == "offline"
    gateway.relay.close.assert_awaited_once()
    assert IP not in (home / "mobile/status.json").read_text()


def test_only_reissue_on_actual_address_change_and_reload_exact_web(mac, home, monkeypatch):
    gateway = mac.Gateway(home, "sample", "immutable")
    signer = Mock()
    commands = Mock(side_effect=["123456abcdef", "", ""])
    monkeypatch.setattr(mac.lan, "certificates", signer)
    monkeypatch.setattr(mac, "run", commands)
    gateway.configure(IP)
    commands.assert_not_called()
    signer.assert_not_called()
    gateway.configure("10.0.8.4")
    signer.assert_called_once_with("renew", "10.0.8.4", home, image="immutable")
    assert json.loads((home / "access.json").read_text()) == {"ip": "10.0.8.4", "port": 8443}
    assert (home / "mobile/authority.inc").read_bytes() == mac.authority("10.0.8.4")
    assert "label=com.docker.compose.project=sample" in commands.call_args_list[0].args
    assert commands.call_args_list[-2].args == ("docker", "exec", "123456abcdef", "nginx", "-t")
    assert commands.call_args_list[-1].args == ("docker", "exec", "123456abcdef", "nginx", "-s", "reload")
    gateway.configure("10.0.8.4")
    assert commands.call_count == 3
    signer.side_effect = ValueError("offline signing failed")
    with pytest.raises(ValueError):
        gateway.configure(IP)
    assert json.loads((home / "access.json").read_text())["ip"] == "10.0.8.4"


def test_fresh_heartbeat_preserves_the_shared_file_and_revokes_old_address(mac, home):
    from app.lan_authority import mobile_state

    public = home / "mobile"
    path = public / "status.json"
    mac.publish(home, "ready", IP)
    with path.open("rb") as original:
        os.utime(path, (0, 0))
        assert mobile_state(public).state == "stopped"
        mac.publish(home, "ready", IP)
        assert os.fstat(original.fileno()).st_ino == path.stat().st_ino
        assert mobile_state(public).host == IP + ":8443"
        mac.publish(home, "confirm", IP, "a" * 32)
        assert os.fstat(original.fileno()).st_ino != path.stat().st_ino
        assert mobile_state(public).host is None


def test_normal_quit_offers_restart_immediately(mac, home):
    async def example():
        gateway = mac.Gateway(home, "test", "image")
        gateway.status("ready", IP)
        end = asyncio.Event()
        end.set()
        await gateway.serve(end)
        state = json.loads((home / "mobile/status.json").read_text())
        assert state["state"] == "stopped" and not state["ip"]
        assert not gateway.relay.listener

    asyncio.run(example())


def test_stopping_relay_disconnects_clients(mac, monkeypatch):
    async def example():
        async def echo(reader, writer):
            try:
                while data := await reader.read(4096):
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()

        async with await asyncio.start_server(echo, "127.0.0.1", 0) as echo_server:
            relay = mac.Relay(echo_server.sockets[0].getsockname()[1])
            monkeypatch.setattr(mac, "private_ip", lambda value: "127.0.0.1")
            monkeypatch.setattr(mac, "PORT", 0)
            await relay.start(IP)
            client, writer = await asyncio.open_connection("127.0.0.1", relay.listener.sockets[0].getsockname()[1])
            writer.write(b"opaque bytes")
            await writer.drain()
            assert await client.readexactly(12) == b"opaque bytes"
            await relay.close()
            assert await client.read(1) == b""
            assert not relay.clients
            writer.close()
            await writer.wait_closed()

    asyncio.run(asyncio.wait_for(example(), 6))
