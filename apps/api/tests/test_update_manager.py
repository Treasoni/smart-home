"""Restart the actual journal at every side-effect boundary, without accessing Docker."""
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from threading import Event

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy.updater import channel, engine, snapshot
from deploy.updater.engine import Engine
from deploy.updater.manager import Conflict, Manager, encode


class PowerLoss(BaseException):
    pass


class Local(Engine):
    def __init__(self, root):
        super().__init__("paired-test", "docker.io/test-team/smart-home")
        self.root = root
        self.key = Ed25519PrivateKey.generate()
        self.pub = channel.public_key(self.key)
        self.events = []
        self.initial = self.release("v1.0.0")
        self.latest = self.release("v1.2.0", "new home", "new cinema")
        self.available = True
        self.break_at = {}
        self.waiting = None
        self.calls = 0

    def release(self, version, hub="home", cinema="wall", minimum="v1.0.0"):
        raw = channel.sign(dict(schema=channel.ARTIFACT, version=version, repository=self.repository,
                                notes="改善播放", min_version=minimum,
                                images={"hub": channel.digest(hub.encode()), "cinema": channel.digest(cinema.encode())}),
                           self.key)
        return channel.verify(raw, self.pub, self.repository)

    def fetch(self, repo, key):
        assert (repo, key) == (self.repository, self.pub)
        if not self.available:
            raise TimeoutError()
        return self.latest

    def start(self):
        m = Manager(self, self.pub, encode(self.initial), self.root, self.root / "gate")
        m.startup()
        return m

    def event(self, name):
        self.events.append(name)
        if name in self.break_at:
            raise self.break_at.pop(name)

    def controls(self):
        self.event("controls")

    def fresh(self):
        self.event("fresh")

    def provision(self, volumes, *, first):
        self.event("create" if first else "new volumes")

    def provision_companion(self, target, old):
        assert set(target["volumes"]) - set(old["volumes"]) == {"libretv_auth"}
        self.event("create companion")

    def resolve_libretv(self, reference, pull=True):
        return channel.digest(reference.encode())

    def validate(self, volumes):
        assert volumes == self.active["volumes"]

    def resolve(self, service, digest, pull=True):
        if pull:
            self.event("pull " + service)
        return digest

    def audit(self, deployment):
        self.event("audit")

    def space(self, deployment, directory):
        self.event("space")

    def boot(self, deployment, *others):
        self.event("boot " + deployment["release"]["version"])
        self.active = deployment

    def stop(self, *deployments):
        assert not (self.root / "gate/ready").exists()
        self.event("stop")

    def capture(self, volumes, image, destination, *, claimed):
        self.event("capture")
        self.captured = volumes, image
        if self.waiting:
            self.waiting[0].set()
            assert self.waiting[1].wait(5)
        destination.mkdir()
        self.calls += 1
        return {"claimed": True, "size": 1024}

    def restore(self, volumes, image, directory, manifest):
        original_volumes, original_image = self.captured
        assert set(volumes) == set(original_volumes)
        bridges = {value for key, value in original_volumes.items() if key in {"hub_bridge", "wall_bridge"}}
        assert set(volumes.values()) & set(original_volumes.values()) == bridges
        assert image == original_image
        assert (directory / "backup.json").is_file()
        assert not (self.root / "gate/ready").exists()
        self.event("restore")

    def verify(self, volumes, image, manifest):
        assert not (self.root / "gate/ready").exists()
        self.event("verify")


@pytest.fixture
def device(tmp_path, monkeypatch):
    (tmp_path / "gate").mkdir()
    host = Local(tmp_path)
    monkeypatch.setattr(channel, "fetch", host.fetch)
    monkeypatch.setattr(engine, "_libretv_reference", lambda _: None)
    for name in ("capture", "verify", "restore"):
        monkeypatch.setattr(snapshot, name, getattr(host, name))
    manager = host.start()
    host.first = manager.state["active"]["volumes"]
    host.events.clear()
    return host, manager


def wait(m, version=None, automatic=False):
    m.request(version, automatic=automatic)
    m.thread.join(timeout=8)
    assert not m.thread.is_alive()
    return m.status()


@pytest.mark.parametrize("hub,wall,expected", [
    ("new", "wall", ["hub"]), ("home", "new", ["cinema"]), ("new", "new wall", ["hub", "cinema"]),
])
def test_skipped_release_only_pulls_changed_services_and_commits_once(device, hub, wall, expected):
    host, m = device
    host.latest = host.release("v1.4.1", hub, wall)
    status = wait(m, automatic=True)
    assert status["changes"] == expected and status["available"] and status["checkedAt"]
    assert not host.events
    result = wait(m, status["latest"])
    assert result["phase"] == "success" and result["current"] == "v1.4.1" and not result["available"]
    assert [x[5:] for x in host.events if x.startswith("pull ")] == expected
    assert host.events.index("stop") < host.events.index("capture") < host.events.index("boot v1.4.1")
    assert host.events.index("boot v1.4.1") < host.events.index("verify")
    host.events.clear()
    assert host.start().status() == result
    assert host.events == ["controls", "boot v1.4.1"]
    with pytest.raises(Conflict):
        m.request(status["latest"])


def test_concurrent_requests_share_one_job(device):
    host, m = device
    version = wait(m)["latest"]
    host.waiting = Event(), Event()
    first = m.request(version)
    try:
        assert host.waiting[0].wait(3)
        for _ in range(3):
            assert m.request(version)["taskId"] == first["taskId"]
        assert m.request()["phase"] == "backup"
        with pytest.raises(Conflict):
            m.request("v2.0.0")
    finally:
        host.waiting[1].set()
        m.thread.join(5)
    assert host.calls == 1 and m.status()["phase"] == "success"


@pytest.mark.parametrize("fault", ["offline", "replay", "changed", "signature", "incompatible"])
def test_refuse_stale_and_invalid_metadata(device, fault):
    host, m = device
    before = wait(m)
    if fault == "offline":
        host.available = False
    elif fault == "replay":
        host.latest = host.initial
    elif fault == "changed":
        host.latest = host.release("v1.2.0", "different")
    elif fault == "signature":
        host.latest["notes"] = "replacement"
    else:
        host.latest = host.release("v2.0.0", minimum="v1.5.0")
    status = wait(host.start())
    assert status["phase"] == "failed" and not status["available"]
    if fault != "incompatible":
        assert status["checkedAt"] == before["checkedAt"]
    assert not host.calls


@pytest.mark.parametrize("stage", ["space", "pull hub", "stop", "capture"])
def test_preparation_failures_never_switch_or_restore(device, stage):
    host, m = device
    host.break_at[stage] = OSError()
    result = wait(m, wait(m)["latest"])
    assert result["phase"] == "failed" and m.ready.exists()
    assert host.active["volumes"] == host.first and "restore" not in host.events
    assert "boot v1.2.0" not in host.events
    if stage in ("space", "pull hub"):
        assert "stop" not in host.events


@pytest.mark.parametrize("stage", ["boot v1.2.0", "verify"])
def test_recover_to_different_volumes_and_preserve_result(device, stage):
    host, m = device
    host.break_at[stage] = RuntimeError()
    result = wait(m, wait(m)["latest"])
    assert result["phase"] == "restored" and m.ready.exists()
    assert result["current"] == host.initial["version"]
    m = host.start()
    assert m.state["active"] == host.active and host.active["volumes"] != host.first
    assert not wait(m, automatic=True)["available"]
    host.available = False
    assert wait(m, automatic=True)["phase"] == "restored"
    assert host.events.count("restore") == 1


@pytest.mark.parametrize("crash", [False, True])
def test_adding_libretv_preserves_legacy_archive_and_recovers_on_interruption(device, monkeypatch, crash):
    host, m = device
    monkeypatch.setattr(
        engine, "_libretv_reference",
        lambda image: "ghcr.io/librespark/libretv@" + channel.digest(b"libretv")
        if image == host.latest["images"]["cinema"] else None,
    )
    version = wait(m)["latest"]
    if crash:
        host.break_at["create companion"] = PowerLoss()
        m._save(phase="downloading", taskId="a" * 32, job={"version": version})
        with pytest.raises(PowerLoss):
            m._upgrade()
        assert m.state["phase"] == "installing" and not m.ready.exists()
        m = host.start()
        assert m.status()["phase"] == "restored" and m.ready.exists()
        assert "libretv_auth" not in m.state["active"]["volumes"]
    else:
        assert wait(m, version)["phase"] == "success"
        assert "libretv_auth" in m.state["active"]["volumes"]
    assert "libretv_auth" not in host.captured[0]
    assert host.events.index("capture") < host.events.index("create companion")


def test_libretv_failure_restores_a_separate_credential_volume(device, monkeypatch):
    host, m = device
    monkeypatch.setattr(engine, "_libretv_reference",
                        lambda _: "ghcr.io/librespark/libretv@" + channel.digest(b"libretv"))
    assert wait(m, wait(m)["latest"])["phase"] == "success"
    original = m.state["active"]["volumes"]["libretv_auth"]
    host.latest = host.release("v1.4.0", "new home", "bundled cinema")
    host.break_at["boot v1.4.0"] = RuntimeError()
    assert wait(m, wait(m)["latest"])["phase"] == "restored"
    assert host.captured[0]["libretv_auth"] == original
    assert m.state["active"]["volumes"]["libretv_auth"] != original


@pytest.mark.parametrize("fail", [False, True])
def test_legacy_wall_bridge_is_only_added_to_committed_upgrade(device, monkeypatch, fail):
    host, m = device
    old = m.state["active"]
    volumes = {key: name for key, name in old["volumes"].items() if key != "wall_bridge"}
    legacy = {**old, "volumes": volumes}
    m._save(active=legacy)
    m = host.start()
    host.first = volumes
    wall_bridge = old["volumes"]["wall_bridge"]
    monkeypatch.setattr(engine, "inspect", lambda *_: {"Config": {"Labels": {engine.WALL_BRIDGE: "1"}}})
    monkeypatch.setattr(host, "_ensure_wall_bridge", lambda values: {**values, "wall_bridge": wall_bridge})
    if fail:
        host.break_at["verify"] = OSError()
    result = wait(m, wait(m)["latest"])
    assert result["phase"] == ("restored" if fail else "success")
    assert ("wall_bridge" in m.state["active"]["volumes"]) == (not fail)
    backup = json.loads((host.root / result["taskId"] / "backup.json").read_bytes())
    assert backup["active"] == legacy


def test_failed_recovery_stays_closed_through_restart(device):
    host, m = device
    host.break_at = {"verify": ValueError(), "restore": OSError()}
    result = wait(m, wait(m)["latest"])
    assert result["phase"] == "attention" and not m.ready.exists()
    assert (host.root / result["taskId"] / "backup.json").exists()
    host.events.clear()
    with pytest.raises(Conflict):
        host.start().request()
    assert host.events == ["controls"]


@pytest.mark.parametrize("stage,phase", [
    ("pull hub", "failed"), ("capture", "failed"), ("boot v1.2.0", "restored"), ("verify", "restored"),
    ("restore", "restored"), ("commit", "success"),
])
def test_crash_recovery_from_durable_record(device, stage, phase, monkeypatch):
    host, m = device
    version = wait(m)["latest"]
    if stage == "commit":
        original = m._gate

        def interrupt(opened):
            if opened:
                raise PowerLoss()
            original(False)
        monkeypatch.setattr(m, "_gate", interrupt)
    else:
        host.break_at[stage] = PowerLoss()
        if stage == "restore":
            host.break_at["verify"] = ValueError()
    m._save(job={"version": version}, taskId="a" * 32, phase="downloading")
    with pytest.raises(Conflict):
        m.request(automatic=True)
    with pytest.raises(PowerLoss):
        m._upgrade()
    if stage == "restore":
        partial = m.state["job"]["recovery"]["volumes"]
    m = host.start()
    assert m.status()["phase"] == phase and m.ready.exists()
    assert host.calls <= 1 and m.state["job"] is None
    if stage == "restore":
        assert partial != m.state["active"]["volumes"]
    if stage == "commit":
        assert m.status()["current"] == version and "restore" not in host.events


def test_installed_product_refuses_lost_files(tmp_path, monkeypatch):
    spec = spec_from_file_location("managed_start", Path(__file__).resolve().parents[3] / "deploy/product/start.py")
    product = module_from_spec(spec)
    spec.loader.exec_module(product)
    monkeypatch.setenv("SMART_HOME_UPDATES", "1")
    monkeypatch.setenv("SMART_HOME_DB", str(tmp_path / "missing.db"))
    for name in ("home", "wall"):
        with pytest.raises(SystemExit):
            product.check_managed_data(name, tmp_path)
    (tmp_path / "initializing").touch()
    product.check_managed_data("home", tmp_path)


def test_no_apply_after_withdrawal(device):
    host, m = device
    offer = wait(m)
    host.latest = host.initial
    assert wait(m, offer["latest"])["phase"] == "failed"
    assert "stop" not in host.events and host.calls == 0


def test_interrupted_rollback_does_not_retry_forever(device):
    host, m = device
    version = wait(m)["latest"]
    m._save(job={"version": version}, taskId="a" * 32, phase="downloading")
    host.break_at = {"verify": ValueError(), "restore": PowerLoss()}
    with pytest.raises(PowerLoss):
        m._upgrade()
    host.break_at["restore"] = PowerLoss()
    with pytest.raises(PowerLoss):
        host.start()
    assert host.start().status()["phase"] == "attention"
    assert host.events.count("restore") == 2 and not m.ready.exists()


@pytest.mark.parametrize("path,body", [
    ("/apply", b'{"version":"v1.2.0","image":"untrusted"}'),
    ("/apply", b'{"version":"v1.2.0","version":"v1.2.0"}'),
    ("/apply", b'{"version":"latest"}'), ("/apply", b"x" * 150),
    ("/check", b"{}"), ("/apply?force", b'{"version":"v1.2.0"}'), ("/exec", b""),
])
def test_socket_rejects_unknown_actions_and_fields(device, path, body):
    import socket
    from types import SimpleNamespace
    pytest.importorskip("fcntl")
    from deploy.updater.service import Handler

    host, m = device
    wait(m)
    client, server = socket.socketpair()
    with client, server:
        client.sendall(f"POST {path} HTTP/1.0\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
        Handler(server, None, SimpleNamespace(manager=m))
        assert b" 400 " in client.recv(2048)
    assert not host.events and not m.state["job"]
