"""Test the release-time box renderer without a registry login."""
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import socket
import subprocess
import sys
from zipfile import ZipFile

import pytest


SPEC = spec_from_file_location("box", Path(__file__).resolve().parents[3] / "deploy/box.py")
box = module_from_spec(SPEC)
SPEC.loader.exec_module(box)
TAG = "ghcr-test-0123456789ab"


@pytest.mark.parametrize("tag", [TAG, "v1.0.0", "v0.20.10"])
def test_box_files_are_independent_and_pinned(tmp_path, tag):
    box.render(tag, tmp_path)
    expected = {"home": ["smart-home"], "cinema": ["smart-cinema"], "both": ["smart-home", "smart-cinema"]}
    assert {p.name for p in tmp_path.iterdir()} == {f"compose.{mode}.yaml" for mode in expected}
    for mode, names in expected.items():
        text = (tmp_path / f"compose.{mode}.yaml").read_text()
        images = [line.strip().split('"')[1] for line in text.splitlines() if line.strip().startswith("image:")]
        assert images == [f"{box.SOURCE}/{name}:{tag}" for name in names]
        assert text.count("192.168.1.20") == 1
        assert text.count('SMART_HOME_BOX: "1"') == len(names)
        assert text.count('SMART_HOME_COMBINED: "1"') == (2 if mode == "both" else 0)
        assert not any(value in text for value in ("${", "build:", "env_file:", "include:", "127.0.0.1",
                                                     "0.0.0.0", "docker.sock", "PAIRING_CODE", "password:"))
    with pytest.raises(FileExistsError):
        box.render(tag, tmp_path)


@pytest.mark.parametrize("tag", [
    "latest", "1.0.0", "v01.0.0", "v1.00.0", "v1.0.00", "v1.0", "v1.0.0-rc1", "v1.0.0\n",
    "v" + "1" * 128 + ".0.0", "../v1.0.0", "ghcr-test-foo", "ghcr-test-0123456789ab\n",
])
def test_box_rejects_wrong_build(tag, tmp_path):
    with pytest.raises(ValueError):
        box.render(tag, tmp_path)
    assert not list(tmp_path.iterdir())


def test_repository_must_be_a_ghcr_path(tmp_path):
    with pytest.raises(ValueError):
        box.render(TAG, tmp_path, "example.com/somewhere")
    box.render(TAG, tmp_path, "ghcr.io/example/house")
    assert "ghcr.io/example/house/smart-home:" in (tmp_path / "compose.home.yaml").read_text()


def test_box_rejects_wrong_product_in_template(tmp_path, monkeypatch):
    for path in box.TEMPLATES.glob("compose.*.yaml"):
        text = path.read_text(encoding="utf-8")
        if path.name == "compose.both.yaml":
            text = text.replace("smart-cinema:", "smart-home:")
        (tmp_path / path.name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(box, "TEMPLATES", tmp_path)
    with pytest.raises(ValueError, match="compose.both.yaml"):
        box.render("v1.0.0", tmp_path / "output", bundle=True)
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("tag", ["v1.0.0", TAG])
def test_box_bundle_matches_cli_and_checksum(tmp_path, tag):
    output = tmp_path / "output"
    box.render(tag, output, bundle=True)
    subprocess.run([sys.executable, box.__file__, "--tag", tag, "--output", "cli", "--bundle"],
                   cwd=tmp_path, check=True)
    name = f"smart-box-{tag}.zip"
    installers = {"compose.home.yaml", "compose.cinema.yaml", "compose.both.yaml"}
    assert {p.name for p in output.iterdir()} == installers | {name, name + ".sha256"}
    data = (output / name).read_bytes()
    assert (tmp_path / "cli" / name).read_bytes() == data
    digest = hashlib.sha256(data).hexdigest()
    assert (output / (name + ".sha256")).read_bytes() == f"{digest}  {name}\n".encode("ascii")
    with ZipFile(output / name) as archive:
        assert len(archive.namelist()) == 6
        assert set(archive.namelist()) == installers | {"先读我.txt", "手机图解.html", "新手图解.pdf"}
        for filename in installers:
            assert archive.read(filename) == (output / filename).read_bytes()
            assert f":{tag}".encode() in archive.read(filename)
        intro = archive.read("先读我.txt").decode("utf-8")
        assert tag in intro and "影视访问" in intro and "compose.both.yaml" in intro
        assert "](" not in intro and "../" not in intro
        assert archive.read("手机图解.html") == (box.ROOT / "docs/quick-start.html").read_bytes()
        assert archive.read("新手图解.pdf") == (box.ROOT / "docs/quick-start.pdf").read_bytes()


@pytest.mark.parametrize("existing", [
    "compose.cinema.yaml", "smart-box-v1.0.0.zip", "smart-box-v1.0.0.zip.sha256",
])
def test_bundle_preflights_all_output_paths(tmp_path, existing):
    target = tmp_path / existing
    target.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        box.render("v1.0.0", tmp_path, bundle=True)
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_bytes() == b"original"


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
