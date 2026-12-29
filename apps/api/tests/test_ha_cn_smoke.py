"""Offline laboratory safety checks. No test below requires a Docker daemon."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SCRIPTS = Path(__file__).resolve().parents[3] / "tests/ha_cn"
PLATFORM = "linux/arm64"


@pytest.fixture
def smoke(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("cn_smoke", SCRIPTS / "smoke.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def packed(smoke, tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    folder = tmp_path / "a"
    release = smoke.Release("hub", "ha", "2026.12.3", "1.0.0")

    def export(*args, **kwargs):
        assert args[:3] == ("image", "save", "-o")
        Path(args[3]).write_bytes(b"local docker image")

    monkeypatch.setattr(smoke, "docker", export)
    smoke.package(folder, release, PLATFORM, key)
    monkeypatch.setattr(smoke, "docker", lambda *a, **kw: pytest.fail("Docker touched before validation"))
    return folder, release, key.public_key()


@pytest.mark.parametrize("name", ["manifest.json", "manifest.sig", "images.tar",
                                   "cn_probe/catalog.sig", "cn_probe/light.py"])
def test_tampering_blocks_load(smoke, packed, name):
    folder, _, public = packed
    path = folder / name
    path.write_bytes(path.read_bytes() + b"!")
    with pytest.raises((InvalidSignature, ValueError)):
        smoke.load(folder, PLATFORM, public)


def test_corrupt_sample_restored_and_wrong_platform_rejected(smoke, packed):
    folder, release, public = packed
    smoke.reject_corrupt(folder, PLATFORM, public)
    assert smoke.verify(folder, PLATFORM, public) == release
    with pytest.raises(ValueError, match="platform"):
        smoke.load(folder, "linux/amd64", public)
    with pytest.raises(InvalidSignature):
        smoke.load(folder, PLATFORM, Ed25519PrivateKey.generate().public_key())


def test_imported_image_identity_must_match(smoke, packed, monkeypatch):
    folder, _, public = packed
    monkeypatch.setattr(smoke, "docker", lambda *args, **kwargs: "")
    monkeypatch.setattr(smoke, "image_id", lambda *args: "different")
    with pytest.raises(RuntimeError, match="manifest"):
        smoke.load(folder, PLATFORM, public)


@pytest.mark.parametrize("reply", ['{"version":"1.1.0","consent":false}', '{"version":"1.0.0","consent":true}',
                                   '{"version":"1.1.0","consent":1}'])
def test_mobile_decision_must_match(smoke, monkeypatch, reply):
    monkeypatch.setattr(smoke.subprocess, "run", lambda *args, **kw: SimpleNamespace(stdout=reply))
    with pytest.raises(PermissionError):
        smoke.mobile_consent("1.1.0")


def test_real_upgrade_error_restores_old_then_propagates(smoke, tmp_path, monkeypatch):
    old = smoke.Release("hub1", "ha1", "2026.12.3", "1.0.0")
    new = smoke.Release("hub2", "ha2", "2026.12.4", "1.1.0")
    events = []
    monkeypatch.setattr(smoke, "mobile_consent", lambda _: True)

    class Trial:
        def start(self, release, volumes, *, fault=False):
            events.append(("start", volumes))
            if fault:
                raise smoke.BootFailure("ha", 1)

        def stop(self):
            events.append(("stop",))

        def volumes(self, suffix, source=None):
            return suffix

        def install(self, *args):
            pass

        def restart(self, *args):
            pass

        def guest(self, action, release):
            events.append((action, release.hub))
            if action == "check" and release == new:
                raise RuntimeError("new version unhealthy")
            return ("same-room", "same-binding")

    with pytest.raises(RuntimeError, match="unhealthy"):
        smoke.exercise(Trial(), old, new, tmp_path, PLATFORM, None, True)
    assert events[-3:] == [("stop",), ("start", "old"), ("check", "hub1")]
    assert events.count(("start", "old")) == 3


@pytest.mark.parametrize("occupied", ["image", "ps", "volume"])
def test_cold_import_refuses_an_occupied_daemon(smoke, monkeypatch, occupied):
    def simulated(*args):
        if args[0] == "context":
            return '[{"Endpoints":{"docker":{"Host":"unix:///test"}}}]'
        if args[0] == "version":
            return PLATFORM
        return "occupied" if args[0] == occupied else ""

    monkeypatch.setattr(smoke, "docker", simulated)
    monkeypatch.setenv("DOCKER_CONTEXT", "publisher")
    with pytest.raises(ValueError, match="empty disposable"):
        smoke.select_empty_context("cold", PLATFORM)


def test_cold_import_does_not_use_remote_hosts(smoke, monkeypatch):
    monkeypatch.setattr(smoke, "docker", lambda *args: '[{"Endpoints":{"docker":{"Host":"ssh://remote"}}}]')
    with pytest.raises(ValueError, match="local Unix"):
        smoke.select_empty_context("cold", PLATFORM)


@pytest.mark.parametrize("context", ["", "remote"])
def test_never_contact_remote_engine(smoke, monkeypatch, context):
    monkeypatch.setenv("DOCKER_HOST", "tcp://remote" if not context else "unix:///local")
    monkeypatch.setenv("DOCKER_CONTEXT", context)

    def inspect(*args):
        assert args[:2] == ("context", "inspect")
        return "ssh://remote"
    monkeypatch.setattr(smoke, "docker", inspect)
    with pytest.raises(ValueError, match="local Docker engine"):
        smoke.require_local_engine()


def test_unavailable_diagnostics_do_not_block_cleanup(smoke, monkeypatch):
    lab = object.__new__(smoke.Lab)
    lab.ha = "ha"
    lab.running = ["ha", "hub"]
    calls = []

    def fail(*args, **kwargs):
        raise smoke.subprocess.TimeoutExpired("logs", 15)
    monkeypatch.setattr(smoke.subprocess, "run", fail)
    monkeypatch.setattr(smoke, "docker", lambda *a, **kw: calls.append((a[0], a[-1])))
    lab.stop()
    assert not lab.running
    assert calls == [("stop", "hub"), ("rm", "hub"), ("stop", "ha"), ("rm", "ha")]


@pytest.mark.parametrize("service,code", [("hub", 3), ("ha", 1)])
def test_normal_startup_detects_exited_service(smoke, monkeypatch, service, code):
    lab = object.__new__(smoke.Lab)
    lab.ha, lab.hub = "ha", "hub"

    def status(*args):
        assert args[0] == "inspect"
        return f"exited {code}" if args[-1] == service else "running 0"
    monkeypatch.setattr(smoke, "docker", status)
    with pytest.raises(smoke.BootFailure) as failure:
        lab.wait()
    assert (failure.value.service, failure.value.code) == (service, code)


def test_running_but_unready_is_distinct_from_container_exit(smoke, monkeypatch):
    lab = object.__new__(smoke.Lab)
    lab.ha, lab.hub = "ha", "hub"
    monkeypatch.setattr(smoke, "docker", lambda *a: "running 0")
    lab.execute = lambda *a: "ha:8123"
    with pytest.raises(smoke.NotReady) as failed:
        lab.wait(timeout=0)
    assert failed.value.args == (("ha:8123",),)
    lab.execute = lambda *a: ""
    lab.wait(timeout=0)


def test_copy_budget_is_checked_on_read_only_volumes(smoke):
    lab = object.__new__(smoke.Lab)

    def measure(*mounts, script):
        assert mounts == ("a:/src/config:ro", "b:/src/components:ro", "c:/src/data:ro")
        return "[100, 200]"

    lab.once = measure
    source = dict(config="a", components="b", data="c")
    with pytest.raises(smoke.InsufficientSpace):
        lab.check_space(source, limit=99)
    lab.check_space(source, limit=100)
    lab.once = lambda *args, **kw: "[300, 200]"
    with pytest.raises(smoke.InsufficientSpace):
        lab.check_space(source, limit=400)
