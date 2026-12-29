"""Test the release-time box renderer without a registry login."""
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import socket

import pytest


SPEC = spec_from_file_location("box", Path(__file__).resolve().parents[3] / "deploy/box.py")
box = module_from_spec(SPEC)
SPEC.loader.exec_module(box)
TAG = "ghcr-test-0123456789ab"


def test_box_files_are_independent_and_pinned(tmp_path):
    box.render(TAG, tmp_path)
    expected = {"home": ["smart-home"], "cinema": ["smart-cinema"], "both": ["smart-home", "smart-cinema"]}
    assert {p.name for p in tmp_path.iterdir()} == {f"compose.{mode}.yaml" for mode in expected}
    for mode, names in expected.items():
        text = (tmp_path / f"compose.{mode}.yaml").read_text()
        images = [line.strip().split('"')[1] for line in text.splitlines() if line.strip().startswith("image:")]
        assert images == [f"{box.SOURCE}/{name}:{TAG}" for name in names]
        assert text.count("192.168.1.20") == 1
        assert text.count('SMART_HOME_BOX: "1"') == len(names)
        assert text.count('SMART_HOME_COMBINED: "1"') == (2 if mode == "both" else 0)
        assert not any(value in text for value in ("${", "build:", "env_file:", "include:", "127.0.0.1",
                                                     "0.0.0.0", "docker.sock", "PAIRING_CODE", "password:"))
    with pytest.raises(FileExistsError):
        box.render(TAG, tmp_path)


@pytest.mark.parametrize("tag", ["latest", "v1.0.0", "ghcr-test-foo", "ghcr-test-0123456789ab\n"])
def test_box_rejects_wrong_build(tag, tmp_path):
    with pytest.raises(ValueError):
        box.render(tag, tmp_path)
    assert not list(tmp_path.iterdir())


def test_repository_must_be_a_ghcr_path(tmp_path):
    with pytest.raises(ValueError):
        box.render(TAG, tmp_path, "example.com/somewhere")
    box.render(TAG, tmp_path, "ghcr.io/example/house")
    assert "ghcr.io/example/house/smart-home:" in (tmp_path / "compose.home.yaml").read_text()


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Docker Unix socket")
def test_only_disconnected_bridge_is_recovered(tmp_path, monkeypatch):
    # Relative paths keep the socket within the macOS path length limit.
    monkeypatch.chdir(tmp_path)
    spec = spec_from_file_location("product_start", box.TEMPLATES.parent / "product/start.py")
    start = module_from_spec(spec)
    spec.loader.exec_module(start)
    path = Path("home.sock")
    start.recover_bridge(path)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        listener.listen()
        with pytest.raises(RuntimeError):
            start.recover_bridge(path)
        assert path.is_socket()
    link = Path("link.sock")
    link.symlink_to(path)
    with pytest.raises(RuntimeError):
        start.recover_bridge(link)
    assert link.is_symlink() and path.is_socket()
    start.recover_bridge(path)
    assert not path.exists()
    path.write_text("unrelated")
    with pytest.raises(RuntimeError):
        start.recover_bridge(path)
    assert path.read_text() == "unrelated"


def test_emulation_probe_retry_requires_repeated_timeouts(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(box.TEMPLATES.parents[1] / "tests"))
    import box_smoke

    stack = object.__new__(box_smoke.Stack)
    monkeypatch.setattr(stack, "compose", lambda *args: "container-id")
    timeout = {"ExitCode": -1, "Output": "Health check exceeded timeout (4s)"}
    health = {"Status": "unhealthy", "Log": [timeout] * 3}
    state = {"Running": True, "Status": "running", "OOMKilled": False, "Health": health}
    item = {"Name": "test", "State": state, "RestartCount": 0}
    monkeypatch.setattr(box_smoke.subprocess, "check_output", lambda *a, **kw: json.dumps([item]))
    assert stack.probe_timeouts()
    item["RestartCount"] = 1
    assert not stack.probe_timeouts()
    item["RestartCount"] = 0
    state["OOMKilled"] = True
    assert not stack.probe_timeouts()
    state["OOMKilled"] = False
    health["Log"].pop()
    assert not stack.probe_timeouts()
    health["Log"].append({"ExitCode": 1, "Output": "sensitive diagnosis"})
    assert not stack.probe_timeouts()
    assert "sensitive diagnosis" not in capsys.readouterr().out
