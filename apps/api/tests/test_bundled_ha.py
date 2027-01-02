"""The per-household HA companion never takes over an existing HA installation."""

import base64
import json
import re

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy import pack_offline
from deploy.updater import bundled_ha, channel, engine, install
from test_update_engine import RELEASE, REPO, UPDATER, machine, offline_images
from test_update_manager import device


def image(docker, version="2026.12.4"):
    identity = channel.digest(version.encode())
    reference = bundled_ha.REPOSITORY + "@" + identity
    labels = {"io.hass.type": "core", "io.hass.version": version,
              "org.opencontainers.image.source": "https://github.com/home-assistant/core"}
    images = docker.objects["image"]
    images[identity] = images[reference] = {
        "Id": identity, "Os": "linux", "Architecture": "arm64", "RepoDigests": [reference],
        "Config": {"Labels": labels},
    }
    return identity


@pytest.mark.parametrize("mode", install.HA_MODES)
def test_modes_and_authenticated_image_set(machine, mode, tmp_path, monkeypatch):
    host, docker = machine
    ids = offline_images(machine)
    docker.objects["image"][UPDATER]["Config"]["Labels"]["io.smart-home.ha"] = "v1"
    digest = image(docker) if mode == "bundled" else None
    key = Ed25519PrivateKey.generate()
    signed = channel.sign(RELEASE, key)
    public = channel.public_key(key)
    release = channel.verify(signed, public, REPO)
    output = tmp_path / "installer"

    def save(images, filename):
        expected = set(ids.values()) | ({digest} if digest else set())
        assert set(images) == expected
        filename.write_bytes(b"synthetic")

    monkeypatch.setattr(pack_offline, "save_images", save)
    pack_offline.build(output, signed, key, public, UPDATER, ha_mode=mode, ha_digest=digest, repository=REPO)
    compose = (output / "compose.offline.yaml").read_text()
    assert "${HOME_HA_MODE:-" + mode + "}" in compose
    encoded = re.search('OFFLINE_BUNDLE: "([^"]+)"', compose)[1]
    offline = channel.verify_offline(encoded, release, public)
    assert offline["ids"].get("ha") == digest
    monkeypatch.setenv("HOME_HA_MODE", mode)
    host.ha_mode = bundled_ha.selected_mode(offline)
    assert host._environment("hub", False)["SMART_HOME_HA_MODE"] == mode
    assert "SMART_HOME_HA_MODE" not in host._environment("cinema", False)
    assert not any(call[0] in ("pull", "create", "run", "stop") for call in docker.calls)
    if digest:
        doc = channel.parse(base64.b64decode(encoded))
        doc["ids"]["ha"] = channel.digest(b"other image")
        with pytest.raises(ValueError):
            channel.verify_offline(base64.b64encode(json.dumps(doc).encode()).decode(), release, public)
        docker.objects["image"][digest]["Config"]["Labels"]["io.hass.type"] = "other"
        with pytest.raises(RuntimeError):
            bundled_ha.selected_mode(offline)
    else:
        with pytest.raises(RuntimeError):
            bundled_ha.operate(host, tmp_path, "start")
        with pytest.raises(ValueError):
            install.render(signed, public, UPDATER, repository=REPO, offline=encoded, ha_mode="bundled")


def test_old_install_cannot_silently_enable_ha(device):
    host, _ = device
    host.ha_mode = "bundled"
    with pytest.raises(RuntimeError):
        host.start()
    assert host.events == ["controls"]


@pytest.fixture
def managed(machine, tmp_path, monkeypatch):
    host, docker = machine
    host.ha_mode = "bundled"
    host.offline = {"ids": {"ha": image(docker)}}

    def cli(*args, **kwargs):
        if args[:3] == ("volume", "ls", "-q"):
            return ""
        if args[0] == "exec":
            assert args[-1] in (bundled_ha.READY, bundled_ha.CLAIMED)
            return ""
        if args[0] == "run" and args[-1] == bundled_ha.PORT_FREE:
            assert "host" in args and "--cap-drop=ALL" in args and "--pull=never" in args
            return ""
        if args[0] == "run":
            assert args[-1] == bundled_ha.COPY and "--network" in args and "none" in args
            assert "--pull=never" in args and any("/source,readonly" in val for val in args)
            return ""
        result = docker(*args, **kwargs)
        if args[0] == "stop":
            docker.objects["container"][args[-1]]["State"]["ExitCode"] = 0
        return result

    monkeypatch.setattr(engine, "docker", cli)
    service = bundled_ha.ManagedHA(host, tmp_path / "ha.json")
    service.run("start")
    return service, docker


def test_private_first_boot_and_explicit_activation(managed):
    service, docker = managed
    original = service.host.container("ha")
    assert original["HostConfig"]["PortBindings"]["8123/tcp"][0]["HostIp"] == "127.0.0.1"
    assert original["HostConfig"]["NetworkMode"] != "host"
    assert original["Mounts"][0]["Destination"] == "/config"
    assert len(original["Mounts"]) == 1
    service.run("activate")
    current = service.host.container("ha")
    assert current["HostConfig"]["NetworkMode"] == "host" and current["Mounts"] == original["Mounts"]
    assert service.run("status")["lan"]
    with pytest.raises(RuntimeError):
        service.run("activate")


def test_port_collision_returns_to_private_setup(managed, monkeypatch):
    service, _ = managed
    original = service._read("status")
    docker = engine.docker

    def occupied(*args, **kwargs):
        if args[-1] == bundled_ha.PORT_FREE:
            raise RuntimeError("port busy")
        return docker(*args, **kwargs)

    monkeypatch.setattr(engine, "docker", occupied)
    with pytest.raises(RuntimeError, match="port busy"):
        service.run("activate")
    assert service._read("status") == original
    assert service.run("status")["running"] and not service.run("status")["lan"]


def test_lost_ownership_cannot_stop_or_rebuild_foreign_instance(managed):
    service, docker = managed
    ident = service.host.container("ha")["Id"]
    docker.objects["container"][ident]["Config"]["Labels"][engine.OWNER] = "other"
    for operation in ("activate", "restore", "backup", "rebuild", "start"):
        with pytest.raises(RuntimeError):
            service.run(operation)
    assert ident in docker.running and not any(call[0] == "stop" for call in docker.calls)


def test_failed_upgrade_returns_to_original_volume_and_backup(managed, monkeypatch):
    service, docker = managed
    service.run("backup")
    original = service._read("status")
    service.image = image(docker, "2027.1.1")
    ready = service._ready

    def unhealthy(target):
        if target["image"] == service.image:
            raise RuntimeError("not healthy")
        return ready(target)

    monkeypatch.setattr(service, "_ready", unhealthy)
    with pytest.raises(RuntimeError, match="not healthy"):
        service.run("update")
    assert service._read("status") == original and service.run("status")["running"]
    monkeypatch.setattr(service, "_ready", ready)
    service.run("update")
    current = service._read("status")
    assert current["active"]["volume"] != original["active"]["volume"]
    assert current["backup"] == original["active"]
    assert current["active"]["image"] == service.image
    service.run("restore")
    assert service._read("status")["active"]["image"] == original["active"]["image"]


def test_power_loss_during_switch_and_concurrent_volume_use(managed, monkeypatch):
    service, docker = managed
    original = service._read("status")
    service.image = image(docker, "2027.1.1")
    ready = service._ready

    def power_loss(target):
        ready(target)
        raise KeyboardInterrupt()

    monkeypatch.setattr(service, "_ready", power_loss)
    with pytest.raises(KeyboardInterrupt):
        service.run("update")
    monkeypatch.setattr(service, "_ready", ready)
    service.run("start")
    assert service._read("status") == original
    docker.busy = original["active"]["volume"]
    with pytest.raises(RuntimeError):
        service.run("backup")
