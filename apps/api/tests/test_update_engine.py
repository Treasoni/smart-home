"""Managed installs. Engine tests use an in-memory CLI, never a running Docker daemon."""
import asyncio
import base64
import json
import os
import shutil
import subprocess
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from app import maintenance
from deploy.updater import channel, engine, install


REPO = "docker.io/test-team/smart-home"
PROJECT = "test-managed"
OWNER = "a" * 32
RELEASE = {
    "schema": channel.ARTIFACT, "repository": REPO, "version": "v2.0.0", "min_version": "v2.0.0",
    "images": {s: channel.digest(s.encode()) for s in ("hub", "cinema")}, "notes": "首次安装",
}
UPDATER = channel.digest(b"updater")
LIBRETV_REF = "ghcr.io/librespark/libretv@" + channel.digest(b"libretv")


def test_installer_rejects_untrusted_input():
    private = Ed25519PrivateKey.generate()
    data, public = channel.sign(RELEASE, private), channel.public_key(private)
    for change in ({"project": "other\nservices: {}"}, {"repository": "docker.io/other/smart-home"},
                   {"updater_digest": RELEASE["images"]["hub"]}, {"updater_digest": "latest"},
                   {"data": data + b"{}"}, {"public_key": channel.public_key(Ed25519PrivateKey.generate())}):
        args = dict(data=data, public_key=public, updater_digest=UPDATER, project=PROJECT, repository=REPO)
        with pytest.raises(ValueError):
            install.render(**(args | change))


@pytest.mark.skipif(not shutil.which("docker"), reason="Docker CLI is not installed")
def test_self_contained_installer_only_gives_updater_docker_access(tmp_path):
    private = Ed25519PrivateKey.generate()
    data, public = channel.sign(RELEASE, private), channel.public_key(private)
    text = install.render(data, public, UPDATER, project=PROJECT, repository=REPO)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "DOCKER_"))}
    env["DOCKER_HOST"] = "unix://" + str(tmp_path / "nonexistent.sock")
    raw = subprocess.check_output(["docker", "compose", "-f", "-", "config", "--format", "json"],
                                  input=text.encode(), cwd=tmp_path, env=env, timeout=20)
    config = json.loads(raw)
    assert config["name"] == PROJECT and set(config["services"]) == {"updater"}
    updater = config["services"]["updater"]
    assert updater["image"] == REPO + "@" + UPDATER
    assert updater["read_only"] and not updater.get("ports") and not updater.get("privileged")
    assert updater["cap_drop"] == ["ALL"]
    assert set(updater["cap_add"]) == {"CHOWN", "FOWNER", "DAC_OVERRIDE"}
    assert set(config["volumes"]) == {"state", "gate", "socket"}
    assert all(v["name"] == PROJECT + "_" + k for k, v in config["volumes"].items())
    binds = [v for v in updater["volumes"] if v["type"] == "bind"]
    assert len(binds) == 1 and binds[0]["source"] == binds[0]["target"] == "/var/run/docker.sock"
    assert base64.b64decode(updater["environment"]["INITIAL_RELEASE"]) == data
    assert updater["environment"]["PUBLIC_KEY"] == public


def _values(args, flag):
    return [args[i + 1] for i, value in enumerate(args) if value == flag]


class Docker:
    def __init__(self):
        self.calls = []
        self.objects = {"image": {}, "volume": {}, "network": {}, "container": {}}
        self.running = set()
        self.busy = None
        self.late_busy = None
        self.near_rotation = False
        self.number = 0
        for name in ("state", "gate", "socket"):
            self.objects["volume"][PROJECT + "_" + name] = {"Driver": "local"}
        self.objects["container"]["updater"] = {"Mounts": [
            {"Destination": "/" + n, "Type": "volume", "Name": PROJECT + "_" + n, "RW": True}
            for n in ("state", "gate", "socket")
        ]}
        for service, digest in RELEASE["images"].items():
            self.add_image(service, digest)

    def add_image(self, service, digest):
        ident = channel.digest(digest.encode())
        item = {"Id": ident, "Os": "linux", "Architecture": "arm64",
                "Config": {"Labels": {engine.MANAGED: service + "-v1"}}}
        self.objects["image"][REPO + "@" + digest] = self.objects["image"][ident] = item
        return item

    def add_libretv(self):
        ident = channel.digest(b"libretv-local-id")
        item = {"Id": ident, "Os": "linux", "Architecture": "arm64", "RepoDigests": [LIBRETV_REF]}
        self.objects["image"][LIBRETV_REF] = self.objects["image"][ident] = item
        return item

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        kind, op = args[:2]
        if op == "inspect":
            item = self.objects[kind].get(args[2])
            if not item:
                raise RuntimeError("not found")
            return json.dumps([item])
        if kind == "info":
            return {"{{.OSType}}": "linux", "{{.Architecture}}": "aarch64"}[args[-1]]
        if kind == "pull":
            assert args[-1] in self.objects["image"] and "@sha256:" in args[-1]
        elif kind in ("network", "volume") and op == "ls":
            return "\n".join(self.objects[kind])
        elif kind in ("network", "volume") and op == "create":
            self.objects[kind].setdefault(args[-1], {
                "Name": args[-1], "Driver": "bridge" if kind == "network" else "local",
                "Labels": dict(value.split("=", 1) for value in _values(args, "--label")),
            })
        elif kind == "container" and op == "ls":
            return next((i for i, c in self.objects[kind].items()
                         if "Name" in c and args[-1] == "name=^" + c["Name"] + "$"), "")
        elif kind == "create":
            self.number += 1
            ident = f"{self.number:064x}"
            image = next(arg for arg in args if arg in self.objects["image"])
            command = list(args[args.index(image) + 1:])
            network = _values(args, "--network")[0]
            labels = dict(value.split("=", 1) for value in _values(args, "--label"))
            mounts = []
            for value in _values(args, "--mount"):
                spec = dict(pair.split("=", 1) for pair in value.split(",") if "=" in pair)
                mounts.append({"Destination": spec["target"], "Type": spec["type"],
                               "Name": spec["source"], "RW": "readonly" not in value})
            ports = {}
            for value in _values(args, "--publish"):
                ip, published, target = value.split(":")
                ports[target + "/tcp"] = [{"HostIp": ip, "HostPort": published}]
            self.objects["container"][ident] = {
                "Id": ident, "Name": "/" + _values(args, "--name")[0], "Image": image,
                "Config": {"Labels": labels, "Env": _values(args, "--env"),
                           "Entrypoint": _values(args, "--entrypoint"), "Cmd": command,
                           "User": next(iter(_values(args, "--user")), None),
                           "WorkingDir": next(iter(_values(args, "--workdir")), None),
                           "Healthcheck": {"Test": ["CMD-SHELL", *_values(args, "--health-cmd")]}},
                "Mounts": mounts, "HostConfig": {
                    "Privileged": False, "NetworkMode": network,
                    "SecurityOpt": _values(args, "--security-opt"), "PortBindings": ports,
                    "GroupAdd": _values(args, "--group-add"), "CapDrop": _values(args, "--cap-drop"),
                },
                "NetworkSettings": {"Networks": {network: {"Aliases": _values(args, "--network-alias")}}},
                "State": {"Running": False, "Restarting": False},
            }
        elif kind == "container" and op == "rm":
            assert args[-1] not in self.running
            del self.objects["container"][args[-1]]
        elif kind in ("start", "stop"):
            self.objects["container"][args[-1]]["State"].update(
                Running=kind == "start", Health={"Status": "healthy" if kind == "start" else "stopped"})
            if kind == "start":
                self.running.add(args[-1])
            else:
                self.running.remove(args[-1])
        elif kind == "ps":
            volumes = {s.removeprefix("volume=") for s in _values(args, "--filter") if s.startswith("volume=")}
            assert volumes
            ids = [i for i in self.running if any(m.get("Name") in volumes
                   for m in self.objects["container"][i]["Mounts"])]
            if self.busy in volumes or (not self.running and self.late_busy in volumes):
                ids.append("e" * 64)
            return "\n".join(i if "--no-trunc" in args else i[:12] for i in ids)
        elif kind == "exec":
            if args[2:4] == ("python", "-c"):
                assert "/tls/server.crt" in args[4]
                if self.near_rotation:
                    raise RuntimeError("TLS rotation pending")
                return ""
            assert args[2:4] == ("du", "-sb")
            return "\n".join("1024\t" + path for path in args[4:])
        else:
            pytest.fail(f"Unexpected command {args}")
        return ""


@pytest.fixture
def machine(monkeypatch):
    docker = Docker()
    monkeypatch.setenv("HOSTNAME", "updater")
    monkeypatch.setattr(engine, "docker", docker)
    monkeypatch.setattr(engine.time, "sleep", lambda _: None)
    host = engine.Engine(PROJECT, REPO)
    host.bind(OWNER)
    return host, docker


@pytest.fixture
def active(machine):
    host, docker = machine
    host.controls()
    host.fresh()
    volumes = host.volume_names("1" * 32)
    host.provision(volumes, first=True)
    current = host.prepare(RELEASE, volumes)
    host.boot(current)
    return host, docker, current


def test_libretv_migration_and_rollback_preserve_owned_layout(active, monkeypatch):
    host, docker, initial = active
    digest = channel.digest(b"wall with libretv")
    cinema = docker.add_image("cinema", digest)
    cinema["Config"]["Labels"][engine.LIBRETV_IMAGE] = LIBRETV_REF
    upstream = docker.add_libretv()
    release = {**RELEASE, "version": "v2.1.0", "images": {**RELEASE["images"], "cinema": digest}}
    candidate = host.prepare(release, initial["volumes"], initial)
    assert candidate["ids"]["libretv"] == upstream["Id"]
    assert candidate["ids"]["libretv-gateway"] == candidate["ids"]["cinema"] == cinema["Id"]
    credential_volume = candidate["volumes"]["libretv_auth"]
    assert credential_volume == initial["volumes"]["cinema_data"].replace("cinema_data", "libretv_auth")
    assert credential_volume not in docker.objects["volume"]
    host.stop(initial)
    host.provision_companion(candidate, initial)
    host.provision_companion(candidate, initial)
    host.boot(candidate, initial)
    player = host.container("libretv")
    gateway = host.container("libretv-gateway")
    assert player["Config"]["User"] == "100:101"
    assert player["HostConfig"]["GroupAdd"] == ["10001"]
    assert player["HostConfig"]["PortBindings"] == {}
    assert player["Mounts"] == [{"Destination": "/run/libretv-auth", "Type": "volume",
                                 "Name": credential_volume, "RW": False}]
    assert gateway["HostConfig"]["NetworkMode"] == player["HostConfig"]["NetworkMode"] == host.libretv_network
    assert gateway["HostConfig"]["PortBindings"] == {"8443/tcp": [{"HostIp": "0.0.0.0", "HostPort": "18623"}]}
    assert {m["Destination"]: m["RW"] for m in gateway["Mounts"]} == {"/run/upgrade-gate": False, "/tls": False}
    assert host.container("cinema")["HostConfig"]["NetworkMode"] == host.network
    assert "FNOS_LIBRETV_PORT=18623" in host.container("cinema")["Config"]["Env"]
    updated = {**RELEASE, "version": "v2.2.0"}
    with pytest.raises(RuntimeError):
        host.prepare(updated, candidate["volumes"], candidate)

    docker.busy = credential_volume
    with pytest.raises(RuntimeError):
        host.stop(candidate, initial)
    docker.busy = None
    # During a crash loop Docker can report a transient endpoint without
    # the owning container ID. Restore is safe after that container stops.
    network = docker.objects["network"][host.libretv_network]
    network["Containers"] = {"ep-transient": {}}
    original_docker = docker

    def during_restart(*args, **kwargs):
        result = original_docker(*args, **kwargs)
        if args[0] == "stop" and args[-1] == gateway["Id"]:
            network["Containers"].pop("ep-transient")
        return result

    monkeypatch.setattr(engine, "docker", during_restart)
    host.stop(candidate, initial)
    network["Containers"] = {"foreign-container": {}}
    with pytest.raises(RuntimeError):
        host.boot(candidate)
    network["Containers"].clear()
    restored = {**initial, "volumes": host.volume_names("2" * 32, initial["volumes"]["hub_bridge"])}
    host.provision(restored["volumes"], first=False)
    host.boot(restored, initial, candidate)
    assert all(host.container(service) is None for service in engine.LIBRETV)
    assert credential_volume in docker.objects["volume"]


@pytest.mark.parametrize("reference", [
    "librespark/libretv:2.24.6",
    "ghcr.io/librespark/libretv:latest",
    "ghcr.io/other/libretv@" + channel.digest(b"foreign"),
])
def test_libretv_rejects_non_digest_or_external_image_before_provision(active, reference):
    host, docker, initial = active
    cinema = docker.objects["image"][initial["ids"]["cinema"]]
    cinema["Config"]["Labels"][engine.LIBRETV_IMAGE] = reference
    docker.calls.clear()
    with pytest.raises(RuntimeError):
        host.prepare({**RELEASE, "version": "v2.1.0"}, initial["volumes"], initial)
    assert all(args[0] != "pull" and args[1] != "create" for args in docker.calls)


def test_libretv_enables_existing_labeled_cinema_after_updater_refresh(active):
    host, docker, initial = active
    cinema = docker.objects["image"][initial["ids"]["cinema"]]
    cinema["Config"]["Labels"][engine.LIBRETV_IMAGE] = LIBRETV_REF
    docker.add_libretv()
    docker.calls.clear()
    candidate = host.prepare({**RELEASE, "version": "v2.1.0"}, initial["volumes"], initial)
    assert candidate["ids"]["cinema"] == initial["ids"]["cinema"]
    assert "libretv_auth" in candidate["volumes"]
    assert [args[-1] for args in docker.calls if args[0] == "pull"] == [LIBRETV_REF]


@pytest.fixture
def legacy(machine):
    host, docker = machine
    volumes = host.volume_names("1" * 32)
    del volumes["wall_bridge"]
    host.provision(volumes, first=True)
    current = host.prepare(RELEASE, volumes)
    host.boot(current)
    return host, docker, current


def offer(docker, previous, service, version):
    digest = channel.digest(f"{service} {version}".encode())
    item = docker.add_image(service, digest)
    item["Config"]["Labels"][engine.WALL_BRIDGE] = "1"
    return {**previous, "version": version, "images": {**previous["images"], service: digest}}


def test_legacy_upgrade_adds_wall_bridge_and_libretv_together_and_can_roll_back(legacy):
    host, docker, old = legacy
    release = offer(docker, offer(docker, RELEASE, "hub", "v2.1.0"), "cinema", "v2.1.0")
    cinema = docker.objects["image"][REPO + "@" + release["images"]["cinema"]]
    cinema["Config"]["Labels"][engine.LIBRETV_IMAGE] = LIBRETV_REF
    docker.add_libretv()
    target = host.prepare(release, old["volumes"], old)
    assert set(target["volumes"]) - set(old["volumes"]) == {"wall_bridge", "libretv_auth"}
    host.stop(old)
    host.provision_companion(target, old)
    host.boot(target, old)
    for service in engine.LIBRETV:
        assert "/run/wall-bridge" not in host.mounts(service, target["volumes"])
    host.stop(target, old)
    host.boot(old, target)
    assert all(host.container(service) is None for service in engine.LIBRETV)
    assert all("/run/wall-bridge" not in host.mounts(s, old["volumes"]) for s in engine.PRODUCTS)


def test_legacy_managed_build_adds_wall_bridge_only_when_both_images_support_it(legacy):
    host, docker, old = legacy
    before = host.container("hub")["Id"]
    wall_release = offer(docker, RELEASE, "cinema", "v2.1.0")
    wall_only = host.prepare(wall_release, old["volumes"], old)
    assert wall_only["volumes"] == old["volumes"]
    host.stop(old)
    host.boot(wall_only, old)
    assert host.container("hub")["Id"] == before
    hub_release = offer(docker, wall_release, "hub", "v2.2.0")
    target = host.prepare(hub_release, wall_only["volumes"], wall_only)
    bridge = target["volumes"]["wall_bridge"]
    assert target["volumes"] == {**old["volumes"], "wall_bridge": bridge}
    assert bridge == host.volume_names("1" * 32)["wall_bridge"]
    assert "wall_bridge" not in wall_only["volumes"] and "wall_bridge" not in old["volumes"]
    docker.calls.clear()
    assert host.prepare(hub_release, wall_only["volumes"], wall_only) == target
    assert not any(cmd[:2] == ("volume", "create") for cmd in docker.calls)
    host.stop(wall_only)
    host.boot(target, wall_only)
    for service in engine.PRODUCTS:
        assert host.mounts(service, target["volumes"])["/run/wall-bridge"] == (bridge, service == "cinema")
    docker.busy = bridge
    with pytest.raises(RuntimeError):
        host.audit(target)
    docker.busy = None
    host.stop(target)
    host.boot(wall_only, target)
    assert all("/run/wall-bridge" not in host.mounts(s, wall_only["volumes"]) for s in engine.PRODUCTS)


@pytest.mark.parametrize("problem", ["owner", "role", "options", "writer"])
def test_legacy_migration_rejects_untrusted_wall_bridge(legacy, problem):
    host, docker, old = legacy
    bridge = host.volume_names("1" * 32)["wall_bridge"]
    labels = {engine.OWNER: OWNER, engine.ROLE: "wall_bridge"}
    item = {"Name": bridge, "Driver": "local", "Labels": labels}
    if problem == "owner":
        labels[engine.OWNER] = "another-install"
    elif problem == "role":
        labels[engine.ROLE] = "unexpected"
    elif problem == "options":
        item["Options"] = {"type": "bind"}
    else:
        docker.busy = bridge
    docker.objects["volume"][bridge] = item
    release = offer(docker, offer(docker, RELEASE, "hub", "v2.1.0"), "cinema", "v2.1.0")
    docker.calls.clear()
    with pytest.raises(RuntimeError):
        host.prepare(release, old["volumes"], old)
    host.audit(old)
    assert not any(cmd[:2] == ("volume", "create") or cmd[0] == "stop" for cmd in docker.calls)


@pytest.mark.parametrize("problem", ["read-only", "bind", "wrong-state", "external-driver"])
def test_refuse_incorrect_updater_mounts(machine, problem):
    host, docker = machine
    mount = docker.objects["container"]["updater"]["Mounts"][0]
    if problem == "read-only":
        mount["RW"] = False
    elif problem == "bind":
        mount["Type"] = "bind"
    elif problem == "wrong-state":
        mount["Name"] = "another-installation_state"
    else:
        docker.objects["volume"][mount["Name"]]["Options"] = {"device": "foreign"}
    with pytest.raises(RuntimeError):
        host.controls()
    assert all(cmd[1] == "inspect" for cmd in docker.calls)


def test_order_permissions_partial_upgrade_and_recovery(active):
    host, docker, old = active
    before = {s: host.container(s)["Id"] for s in engine.PRODUCTS}
    commands = [args for args in docker.calls if args[0] == "create"]
    assert [args[-1] for args in commands] == [old["ids"]["hub"], old["ids"]["cinema"]]
    for args in commands:
        assert {"--pull=never", "no-new-privileges:true", "SMART_HOME_UPDATES=1"} <= set(args)
        assert "docker.sock" not in " ".join(args) and "--privileged" not in args
    for name in engine.PRODUCTS:
        mounts = {m["Destination"]: m for m in host.container(name)["Mounts"]}
        assert mounts["/run/upgrade-gate"]["RW"] is False
        assert "/state" not in mounts
        if name == "hub":
            assert mounts["/run/updater"]["RW"] is False
        else:
            assert "/run/updater" not in mounts and not mounts["/certs"]["RW"] and not mounts["/run/bridge"]["RW"]
    assert _values(commands[0], "--publish") == ["0.0.0.0:8443:8443"]
    assert _values(commands[1], "--publish") == ["0.0.0.0:18621:8443", "0.0.0.0:18622:8444"]
    digest = channel.digest(b"new wall")
    docker.add_image("cinema", digest)
    docker.calls.clear()
    release = {**RELEASE, "version": "v2.1.0", "images": {**RELEASE["images"], "cinema": digest}}
    target = host.prepare(release, old["volumes"], old)
    assert [cmd[-1] for cmd in docker.calls if cmd[0] == "pull"] == [REPO + "@" + digest]
    host.stop(old)
    assert [cmd[-1] for cmd in docker.calls if cmd[0] == "stop"] == [before["cinema"], before["hub"]]
    host.boot(target, old)
    assert host.container("hub")["Id"] == before["hub"]
    assert host.container("cinema")["Id"] != before["cinema"]
    host.stop(target)
    fresh = host.volume_names("2" * 32, old["volumes"]["hub_bridge"])
    host.provision(fresh, first=False)
    restored = {**old, "volumes": fresh}
    host.boot(restored, target)
    host.audit(restored)
    assert set(old["volumes"].values()) <= docker.objects["volume"].keys()
    assert all(fresh[k] != old["volumes"][k] for k in engine.DATA)


@pytest.mark.parametrize("problem", [
    "lost-state", "missing", "owner", "driver", "options", "foreign-network", "mixed", "mixed-generation",
])
def test_missing_or_unowned_resources_do_not_start_fresh(active, problem):
    host, docker, old = active
    volumes = dict(old["volumes"])
    item = docker.objects["volume"][volumes["hub_data"]]
    if problem == "missing":
        del docker.objects["volume"][volumes["hub_data"]]
    elif problem == "owner":
        item["Labels"][engine.OWNER] = "other"
    elif problem == "driver":
        item["Driver"] = "remote"
    elif problem == "options":
        item["Options"] = {"type": "bind"}
    elif problem == "foreign-network":
        docker.objects["network"][host.network]["Labels"][engine.OWNER] = "other"
    elif problem == "mixed":
        volumes["cinema_data"] = volumes["hub_data"]
    elif problem == "mixed-generation":
        recovery = host.volume_names("2" * 32, volumes["hub_bridge"])
        host.provision(recovery, first=False)
        volumes["cinema_data"] = recovery["cinema_data"]
    docker.calls.clear()
    with pytest.raises(RuntimeError):
        if problem == "lost-state":
            host.fresh()
        elif problem == "mixed-generation":
            host.validate(volumes)
        else:
            host.boot({**old, "volumes": volumes})
    assert not any(cmd[0] in ("stop", "start", "create") or cmd[1] == "rm" for cmd in docker.calls)


@pytest.mark.parametrize("service", ["hub", "cinema"])
@pytest.mark.parametrize("problem", ["foreign", "privileged", "wrong-image", "missing-gate", "socket", "bind",
                                     "duplicate-mount", "redirected-port", "no-security"])
def test_never_stops_or_replaces_unrecognized_container(active, service, problem):
    host, docker, old = active
    ident = host.container(service)["Id"]
    item = docker.objects["container"][ident]
    if problem == "foreign":
        item["Config"]["Labels"][engine.OWNER] = "0" * 32
    elif problem == "privileged":
        item["HostConfig"]["Privileged"] = True
    elif problem == "wrong-image":
        item["Image"] = "different"
    elif problem == "missing-gate":
        item["Config"]["Env"].remove("SMART_HOME_UPDATES=1")
    elif problem == "bind":
        item["Mounts"][0]["Type"] = "bind"
    elif problem == "duplicate-mount":
        item["Mounts"].append(dict(item["Mounts"][0]))
    elif problem == "redirected-port":
        item["HostConfig"]["PortBindings"]["8443/tcp"][0]["HostPort"] = "9001"
    elif problem == "no-security":
        item["HostConfig"]["SecurityOpt"] = []
    else:
        item["Mounts"].append({"Destination": "/var/run/docker.sock", "Type": "bind", "RW": True})
    docker.calls.clear()
    for operation in (host.audit, host.stop, host.boot):
        with pytest.raises(RuntimeError):
            operation(old)
    assert not any(cmd[0] == "stop" or cmd[1] == "rm" for cmd in docker.calls)


@pytest.mark.parametrize("source", ["wrong-product", "wrong-platform", "other-cpu", "unpinned", "changed-cache"])
def test_rejects_wrong_image_before_stop(active, source):
    host, docker, old = active
    release = {**RELEASE, "images": dict(RELEASE["images"])}
    image = docker.objects["image"][REPO + "@" + release["images"]["hub"]]
    if source == "wrong-product":
        image["Config"]["Labels"][engine.MANAGED] = "cinema-v1"
    elif source == "wrong-platform":
        image["Architecture"] = "unsupported"
    elif source == "other-cpu":
        image["Architecture"] = "amd64"
    elif source == "unpinned":
        release["images"]["hub"] = "latest"
    else:
        image["Id"] = UPDATER
    docker.calls.clear()
    with pytest.raises(RuntimeError):
        host.prepare(release, old["volumes"], old)
    assert not any(cmd[0] in ("pull", "stop") for cmd in docker.calls)


def test_preflight_requires_space_and_no_pending_certificate_rotation(active, tmp_path, monkeypatch):
    host, docker, old = active
    docker.near_rotation = True
    with pytest.raises(RuntimeError, match="TLS"):
        host.space(old, tmp_path)
    docker.near_rotation = False
    monkeypatch.setattr(engine.shutil, "disk_usage", lambda _: SimpleNamespace(free=1024))
    with pytest.raises(RuntimeError):
        host.space(old, tmp_path)
    assert len(docker.running) == 2


@pytest.mark.parametrize("key", engine.DATA)
def test_external_volume_writer_detected_before_stop(active, key):
    host, docker, old = active
    docker.busy = old["volumes"][key]
    docker.calls.clear()
    for operation in (host.audit, host.boot, host.stop):
        with pytest.raises(RuntimeError):
            operation(old)
        assert len(docker.running) == 2
    assert not any(cmd[0] == "stop" or cmd[1] == "rm" for cmd in docker.calls)


def test_external_volume_writer_arriving_during_shutdown_prevents_snapshot(active):
    host, docker, old = active
    docker.late_busy = old["volumes"]["cinema_data"]
    with pytest.raises(RuntimeError):
        host.stop(old)
    assert not docker.running
    assert not any(cmd[1] == "rm" for cmd in docker.calls)


def test_restart_uses_new_health_not_stale_stopped_state(active):
    host, docker, old = active
    host.stop(old)
    hub = docker.objects["container"][host.container("hub")["Id"]]
    hub["State"]["Health"]["Status"] = "unhealthy"
    docker.calls.clear()
    restarted = engine.Engine(PROJECT, REPO)
    restarted.bind(OWNER)
    restarted.boot(old)
    assert [cmd[-1] for cmd in docker.calls if cmd[0] == "start"] == [
        host.container("hub")["Id"], host.container("cinema")["Id"],
    ]
    assert not any(cmd[0] in ("create", "pull") for cmd in docker.calls)
    hub["State"]["Health"]["Status"] = "unhealthy"
    with pytest.raises(RuntimeError, match="启动检查"):
        restarted.boot(old)


def test_maintenance_gate_blocks_requests_but_not_health_or_startup(monkeypatch, tmp_path):
    ready = tmp_path / "ready"
    monkeypatch.setattr(maintenance, "READY", ready)
    monkeypatch.setenv("SMART_HOME_UPDATES", "1")

    async def exchange(kind, path="", method="GET"):
        events = []

        async def downstream(scope, receive, send):
            events.append({"type": "passed"})

        async def send(message):
            events.append(message)

        await maintenance.Gate(downstream)({"type": kind, "path": path, "method": method}, None, send)
        return events[0]

    async def run():
        assert await exchange("lifespan") == {"type": "passed"}
        assert await exchange("http", "/api/health") == {"type": "passed"}
        for method, path in (("POST", "/api/health"), ("POST", "/api/auth/setup"), ("GET", "/api/rooms")):
            event = await exchange("http", path, method)
            assert event["status"] == 503 and dict(event["headers"])[b"cache-control"] == b"no-store"
        assert await exchange("websocket") == {"type": "websocket.close", "code": 1013}
        started = []

        async def job():
            started.append(True)

        task = maintenance.worker(job)
        await asyncio.sleep(0)
        assert not started
        ready.touch()
        await asyncio.wait_for(task, 2)
        assert started == [True]
        assert await exchange("http", "/api/rooms") == {"type": "passed"}
        ready.unlink()
        assert (await exchange("http", "/api/rooms"))["status"] == 503
        monkeypatch.delenv("SMART_HOME_UPDATES")
        assert await exchange("http", "/api/rooms") == {"type": "passed"}

    asyncio.run(run())


def offline_images(machine):
    host, docker = machine
    images = docker.objects["image"]
    ids = {s: images[REPO + "@" + digest]["Id"] for s, digest in RELEASE["images"].items()}
    ids["libretv"] = docker.add_libretv()["Id"]
    ids["updater"] = UPDATER
    images[ids["cinema"]]["Config"]["Labels"][engine.LIBRETV_IMAGE] = LIBRETV_REF
    images[ids["hub"]]["Config"]["Labels"]["io.smart-home.claim"] = "v1"
    images[UPDATER] = images[REPO + "@" + UPDATER] = {
        "Id": UPDATER, "Os": "linux", "Architecture": "arm64", "Config": {"Labels": {"io.smart-home.offline": "v1"}}}
    docker.objects["container"]["updater"]["Image"] = UPDATER
    return ids


def test_offline_bootstrap_binds_local_image_ids_to_the_signed_release(machine):
    ids = offline_images(machine)
    key = Ed25519PrivateKey.generate()
    signed = channel.sign(RELEASE, key)
    public = channel.public_key(key)
    release = channel.verify(signed, public, REPO)
    bundle = channel.sign_offline(release, ids, LIBRETV_REF, key)
    source = install.render(signed, public, UPDATER, repository=REPO, offline=bundle)
    assert "pull_policy: never" in source and "image: " + UPDATER in source
    assert 'OFFLINE_BUNDLE: "' + bundle + '"' in source
    assert "pull_policy" not in install.render(signed, public, UPDATER, repository=REPO)
    doc = channel.parse(base64.b64decode(bundle))
    doc["ids"]["hub"] = channel.digest(b"unknown")
    tampered = base64.b64encode(json.dumps(doc).encode()).decode()
    other = channel.sign({**RELEASE, "version": "v2.0.1"}, key)
    for data, updater, manifest in ((signed, UPDATER, tampered), (signed, UPDATER, ""),
                                    (other, UPDATER, bundle), (signed, channel.digest(b"wrong"), bundle)):
        with pytest.raises(ValueError):
            install.render(data, public, updater, repository=REPO, offline=manifest)


@pytest.mark.parametrize("problem", [None, "missing", "platform", "role", "identity", "source", "release", "updater"])
def test_offline_first_boot_has_no_registry_fallback(machine, problem):
    host, docker = machine
    ids = offline_images(machine)
    key = Ed25519PrivateKey.generate()
    public = channel.public_key(key)
    release = channel.verify(channel.sign(RELEASE, key), public, REPO)
    host.offline = channel.verify_offline(channel.sign_offline(release, ids, LIBRETV_REF, key), release, public)
    # Simulate loading by ID into a fresh installation without registry metadata.
    images = docker.objects["image"]
    images[ids["libretv"]].pop("RepoDigests")
    for name in list(images):
        if "@" in name:
            del images[name]
    if problem == "missing":
        del images[ids["cinema"]]
    if problem == "platform":
        images[ids["libretv"]]["Architecture"] = "amd64"
    if problem == "role":
        images[ids["hub"]]["Config"]["Labels"][engine.MANAGED] = "cinema-v1"
    if problem == "identity":
        images[ids["cinema"]]["Id"] = ids["hub"]
    if problem == "source":
        images[ids["cinema"]]["Config"]["Labels"][engine.LIBRETV_IMAGE] = LIBRETV_REF[:-1] + "a"
    if problem == "updater":
        docker.objects["container"]["updater"]["Image"] = channel.digest(b"other")
    if problem == "release":
        release = {**release, "signature": "another"}
    volumes = host.volume_names("1" * 32)
    if problem:
        with pytest.raises(RuntimeError):
            host.controls()
            host.prepare(release, volumes)
        assert not any(call[1] == "create" for call in docker.calls)
    else:
        host.controls()
        deployment = host.prepare(release, volumes)
        host.provision(deployment["volumes"], first=True)
        host.boot(deployment)
        host.audit(deployment)
        assert all(deployment["ids"][s] == ids[s] for s in ("hub", "cinema", "libretv"))
        assert host.prepare(release, deployment["volumes"], deployment) == deployment
    assert not any(call[0] == "pull" for call in docker.calls)


def test_pack_offline_exports_only_approved_ids_and_a_verified_installer(machine, monkeypatch, tmp_path):
    import hashlib
    from deploy import pack_offline

    ids = offline_images(machine)
    key = Ed25519PrivateKey.generate()
    signed = channel.sign(RELEASE, key)
    public = channel.public_key(key)
    output = tmp_path / "package"

    def save(images, path):
        assert sorted(images) == sorted(ids.values())
        path.write_bytes(b"only approved local images")

    monkeypatch.setattr(pack_offline, "save_images", save)
    pack_offline.build(output, signed, key, public, UPDATER, repository=REPO)
    assert set(f.name for f in output.iterdir()) == {"images.tar", "compose.offline.yaml", "SHA256SUMS"}
    sums = (output / "SHA256SUMS").read_text().splitlines()
    for name in ("images.tar", "compose.offline.yaml"):
        assert hashlib.sha256((output / name).read_bytes()).hexdigest() + "  " + name in sums
    yaml = (output / "compose.offline.yaml").read_text()
    assert "pull_policy: never" in yaml and "PRIVATE KEY" not in yaml
    assert not any(call[0] == "pull" for call in machine[1].calls)
    with pytest.raises(FileExistsError):
        pack_offline.build(output, signed, key, public, UPDATER, repository=REPO)
    for service, label in (("updater", "io.smart-home.offline"), ("hub", "io.smart-home.claim")):
        item = machine[1].objects["image"][ids[service]]
        item["Config"]["Labels"].pop(label)
        with pytest.raises(RuntimeError):
            pack_offline.build(tmp_path / service, signed, key, public, UPDATER, repository=REPO)
        item["Config"]["Labels"][label] = "v1"
        assert not (tmp_path / service / "compose.offline.yaml").exists()
