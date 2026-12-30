"""Validate the deploy CLI without changing interfaces or any running stack."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, Mock

import pytest

SPEC = importlib.util.spec_from_file_location("lan", Path(__file__).resolve().parents[3] / "deploy/lan.py")
lan = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lan)


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "HOME", tmp_path)
    monkeypatch.setattr(lan, "CONFIG", tmp_path / "access.json")
    monkeypatch.setattr(lan, "certificates", Mock())
    monkeypatch.setattr(lan, "check_service", Mock())
    monkeypatch.setattr(lan.subprocess, "run", Mock())
    monkeypatch.setattr(lan.socket, "socket", MagicMock())

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["lan.py", *args])
        lan.run()
    return invoke


@pytest.mark.parametrize("ip, port", [
    ("0.0.0.0", "8443"), ("::", "8443"), ("127.0.0.1", "8443"),
    ("192.0.2.4", "8443"), ("192.168.1.20", "0"), ("10.0.0.2", "65536"),
])
def test_invalid_address_does_not_issue_keys_or_start_compose(cli, ip, port):
    with pytest.raises(ValueError):
        cli("init", ip, "--port", port)
    assert not lan.CONFIG.exists()
    lan.certificates.assert_not_called()
    lan.subprocess.run.assert_not_called()


def test_initialization_does_not_publish_and_renew_keeps_port(cli):
    cli("init", "10.0.0.5", "--port", "443")
    cli("renew")
    lan.certificates.assert_called_with("renew", "10.0.0.5", lan.HOME)
    cli("renew", "10.0.0.6")
    assert json.loads(lan.CONFIG.read_text()) == {"ip": "10.0.0.6", "port": 443}
    lan.subprocess.run.assert_not_called()
    cli("enable")
    args, kwargs = lan.subprocess.run.call_args
    assert args[0][:len(lan.LAN)] == lan.LAN
    assert kwargs["env"]["SMART_HOME_LAN_IP"] == "10.0.0.6"
    assert kwargs["env"]["SMART_HOME_HTTPS_PORT"] == "443"
    lan.check_service.assert_called_once_with("10.0.0.6", 443, lan.HOME, wait=True)


def test_port_conflict_attempts_local_recovery(cli):
    cli("init", "172.16.0.3")
    lan.subprocess.run.side_effect = [subprocess.CalledProcessError(1, "up"), None]
    with pytest.raises(subprocess.CalledProcessError):
        cli("enable")
    assert lan.subprocess.run.call_count == 2
    assert lan.subprocess.run.call_args.args[0] == [*lan.BASE, "up", "-d", "--wait", "--force-recreate"]


def test_disable_does_not_require_lan_files(cli):
    cli("disable")
    lan.certificates.assert_not_called()
    lan.subprocess.run.assert_called_once_with(
        ["docker", "compose", "-f", "compose.dev.yaml", "up", "-d", "--wait", "--force-recreate"],
        cwd=lan.ROOT, check=True,
    )
