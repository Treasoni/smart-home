"""Exercise automatic certificate changes without Docker, network access or real clocks."""

from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import signal
import subprocess
from unittest.mock import MagicMock, Mock

import pytest

from app.lan_authority import auto_lan_enabled


def load(name):
    path = Path(__file__).resolve().parents[3] / "deploy" / f"{name}.py"
    spec = spec_from_file_location(path.stem, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tls = load("init")
start = load("product/start")


@pytest.fixture
def installation(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("Certificate volume permissions and symlinks run in Linux containers")
    hub, wall, custom, setup = (tmp_path / name for name in ("hub", "wall", "custom", "setup"))
    for directory in hub, wall, custom, setup:
        directory.mkdir(mode=0o700)

    def sync(product):
        if product == "home":
            return tls.prepare_auto_tls(product, hub, custom, hub)
        return tls.prepare_auto_tls(product, wall, hub, setup)

    monkeypatch.setattr(start, "sync_certificate", sync)
    return hub, wall, custom, setup


def check_identity(directory, fingerprint):
    cert = tls.x509.load_pem_x509_certificate((directory / "server.crt").read_bytes())
    key = tls.pem.load_pem_private_key((directory / "server.key").read_bytes(), password=None)
    assert cert.public_key() == key.public_key()
    assert cert.fingerprint(tls.hashes.SHA256()).hex(":").upper() == fingerprint
    assert (directory / "tls.sha256").read_text().strip() == fingerprint
    assert (directory / "server.key").stat().st_mode & 0o777 == 0o600


def age(monkeypatch, days):
    instant = datetime.now(timezone.utc) - timedelta(days=days)
    monkeypatch.setattr(tls, "datetime", Mock(now=Mock(return_value=instant)))


def test_auto_renewal_and_wall_sync_only_reload_on_change(installation, monkeypatch):
    hub, wall, _, setup = installation
    with monkeypatch.context() as clock:
        age(clock, 352)
        initial = start.sync_certificate("home")
        assert start.sync_certificate("wall") == initial
    check_identity(hub, initial)
    check_identity(wall, initial)
    config, observed = Mock(), Mock()
    monkeypatch.setattr(start.subprocess, "run", config)
    monkeypatch.setattr(start, "wait_for_certificate", observed)
    home_nginx, wall_nginx = Mock(), Mock()
    # A wall never renews independently, even inside the renewal window.
    assert start.refresh_certificate("wall", wall_nginx, initial) == initial
    wall_nginx.send_signal.assert_not_called()
    renewed = start.refresh_certificate("home", home_nginx, initial)
    assert renewed != initial
    check_identity(hub, renewed)
    check_identity(wall, initial)
    assert start.refresh_certificate("wall", wall_nginx, initial) == renewed
    check_identity(wall, renewed)
    assert (setup / "tls.sha256").read_text().strip() == renewed
    for product, process in (("home", home_nginx), ("wall", wall_nginx)):
        assert start.refresh_certificate(product, process, renewed) == renewed
        process.send_signal.assert_called_once_with(signal.SIGHUP)
    assert config.call_count == observed.call_count == 2
    assert config.call_args.args[0] == [*start.NGINX, "-t", "-q"]


def test_interrupted_write_keeps_complete_pair_and_bounded_storage(installation, monkeypatch):
    hub, wall, _, _ = installation
    with monkeypatch.context() as clock:
        age(clock, 352)
        previous = start.sync_certificate("home")
        assert start.sync_certificate("wall") == previous
    write = tls.write

    def interrupted(path, data):
        if path.name == "server.crt":
            raise OSError("disk full")
        write(path, data)

    nginx = Mock()
    with monkeypatch.context() as failing:
        failing.setattr(tls, "write", interrupted)
        assert start.refresh_certificate("home", nginx, previous) == previous
        nginx.send_signal.assert_not_called()
    check_identity(hub, previous)
    check_identity(wall, previous)
    # The hub alone is recreated. The already-running wall observes the new pin.
    for days in (0, -352, -704):
        with monkeypatch.context() as clock:
            age(clock, days)
            renewed = start.sync_certificate("home")
            assert renewed != previous
            assert start.sync_certificate("wall") == renewed
            for directory in hub, wall:
                check_identity(directory, renewed)
                assert len(list(directory.glob(".cert-*/server.key"))) == 2
            previous = renewed


def test_missing_or_invalid_issuer_never_replaces_active_wall_identity(installation):
    hub, wall, custom, _ = installation
    with pytest.raises(FileNotFoundError):
        start.sync_certificate("wall")
    assert not (wall / "server.key").exists()
    original = start.sync_certificate("home")
    assert start.sync_certificate("wall") == original
    (custom / "server.crt").symlink_to(hub / "server.crt")
    with pytest.raises(ValueError, match="Link"):
        start.sync_certificate("home")
    # A mismatched hub pair must not overwrite even one active wall file.
    _, different = tls.issue("smart-home.local", datetime.now(timezone.utc))
    (hub / "server.key").write_bytes(different)
    nginx = Mock()
    assert start.refresh_certificate("wall", nginx, original) == original
    nginx.send_signal.assert_not_called()
    check_identity(wall, original)


def test_wall_waits_for_matching_der_certificate_on_both_ports(monkeypatch):
    chain, _ = tls.issue("smart-home.local", datetime.now(timezone.utc))
    certificate = tls.x509.load_pem_x509_certificate(chain)
    der = certificate.public_bytes(tls.pem.Encoding.DER)
    fingerprint = certificate.fingerprint(tls.hashes.SHA256()).hex(":").upper()
    context = MagicMock(verify_flags=0)
    peer = context.wrap_socket.return_value.__enter__.return_value.getpeercert
    peer.side_effect = [b"old certificate", der, der]
    connect = MagicMock()
    monkeypatch.setattr(start.ssl, "SSLContext", Mock(return_value=context))
    monkeypatch.setattr(start.socket, "create_connection", connect)
    monkeypatch.setattr(start.time, "sleep", Mock())

    start.wait_for_certificate("wall", fingerprint)

    context.load_verify_locations.assert_called_once_with(cafile="/tls/server.crt")
    assert [call.args[0] for call in connect.call_args_list] == [
        ("127.0.0.1", 8443), ("127.0.0.1", 8443), ("127.0.0.1", 8444),
    ]
    peer.assert_called_with(binary_form=True)


@pytest.mark.skipif(not hasattr(signal, "SIGHUP"), reason="Nginx uses POSIX signals in the product image")
def test_reload_failure_retries_without_announcing_an_unserved_pin(monkeypatch, capsys):
    monkeypatch.setattr(start, "sync_certificate", lambda _: "new")
    config = Mock(side_effect=[subprocess.CalledProcessError(1, "nginx"), None, None])
    monkeypatch.setattr(start.subprocess, "run", config)
    monkeypatch.setattr(start, "wait_for_certificate", Mock(side_effect=[RuntimeError(), None]))
    nginx = Mock()
    assert start.refresh_certificate("home", nginx, "old") == "old"
    nginx.send_signal.assert_not_called()
    assert start.refresh_certificate("home", nginx, "old") == "old"
    assert "new" not in capsys.readouterr().out
    assert start.refresh_certificate("home", nginx, "old") == "new"
    assert "new" in capsys.readouterr().out


@pytest.mark.parametrize(("key", "value"), [
    ("SMART_HOME_BOX", "0"), ("SMART_HOME_COMBINED", "0"), ("SMART_HOME_LAN_IP", "10.0.0.2"),
    ("FNOS_TLS_HOST", "cinema.local"), ("SMART_HOME_HTTPS_PORT", "443"), ("CINEMA_LAN_PORT", "18621"),
])
def test_gateway_and_api_require_the_same_unambiguous_settings(key, value, monkeypatch):
    for name in ("SMART_HOME_LAN_IP", "FNOS_TLS_HOST", "SMART_HOME_HTTPS_PORT", "CINEMA_LAN_PORT"):
        monkeypatch.delenv(name, raising=False)
    for flag in ("SMART_HOME_AUTO_LAN", "SMART_HOME_BOX", "SMART_HOME_COMBINED"):
        monkeypatch.setenv(flag, "1")
    assert start.auto_lan() and auto_lan_enabled()
    monkeypatch.setenv(key, value)
    for validate in (start.auto_lan, auto_lan_enabled):
        with pytest.raises(ValueError):
            validate()
    monkeypatch.delenv("SMART_HOME_AUTO_LAN")
    assert not start.auto_lan() and not auto_lan_enabled()
