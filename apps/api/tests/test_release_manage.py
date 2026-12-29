"""Run the customer manager against real packages and a simulated Docker host."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from unittest.mock import Mock, patch

import pytest


ROOT = Path(__file__).resolve().parents[3]
OLD, NEW = "v1.9.0", "v1.10.0"
REPO = "registry.example.invalid/home"
DIGESTS = {name: "sha256:" + digit * 64 for name, digit in zip(("smart-home", "smart-cinema"), "12")}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {name: module}):
        spec.loader.exec_module(module)
    return module


builder = load("release_builder", "deploy/build_release.py")
with patch.dict(sys.modules, snapshot=load("snapshot", "deploy/release/snapshot.py")):
    manage = load("release_manage", "deploy/release/manage.py")


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    """Never use the host Docker socket, even if a future refactor adds a command."""
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=AssertionError("unexpected command")))
    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    def make(version=OLD):
        output = tmp_path / "packages"
        package = builder.build(ROOT, output, version, REPO, DIGESTS)
        with tarfile.open(package) as archive:
            archive.extractall(output, filter="data")
        folder = output / f"smart-home-{version}"
        monkeypatch.setattr(manage, "BUNDLE", folder)
        return folder

    return make


@pytest.fixture
def installed(bundle, tmp_path):
    bundle()
    state = tmp_path / "client-a"
    state.mkdir(mode=0o700)
    version, digest = manage.cache_bundle(state)
    args = manage.arguments(["install", "home", "--state", str(state), "--project", "client-a", "--port", "18080"])
    config = dict(manage.settings(args), version=version, manifest=digest, storage={"room_data": "old-room"})
    manage.save(state / "current.json", config)
    return manage.Deployment(state, config)


def as_wall(home, extras=False):
    env = {"FNOS_BIND_IP": "127.0.0.1"}
    if extras:
        env["CINEMA_DLNA_INTERFACE"] = "192.168.1.3"
    cfg = {**home.config, "app": "wall", "cli": extras, "env": env,
           "storage": {"fnos_data": "client-media", "fnos_tls": "client-tls",
                       "setup": str(home.state / "setup"), "certs": str(home.state / "certs")}}
    return manage.Deployment(home.state, cfg)


@pytest.fixture
def legacy(installed):
    """Simulate an existing customer's intact, split-image deployment archive."""
    path = installed.folder / "manifest.json"
    data = manage.read(path)
    data["schema"] = 1
    data["images"] = {name: f"{REPO}/{name}@sha256:" + digit * 64
                      for name, digit in zip(("api", "web", "api-fnos"), "123")}
    for name in ("deploy/init.py", "deploy/init_fnos.py", "deploy/nginx.fnos.conf"):
        file = installed.folder / name
        file.write_text("archived file")
        data["files"][name] = manage.sha(file)
    manage.save(path, data)
    cfg = {**installed.config, "manifest": manage.sha(path)}
    manage.save(installed.state / "current.json", cfg)
    return manage.Deployment(installed.state, cfg)


@pytest.mark.parametrize("change", ["missing", "modified", "symlink", "schema", "split", "version",
                                    "tag", "mixed", "wrong_role", "incomplete"])
def test_bad_package_is_rejected_before_caching(bundle, tmp_path, change):
    folder = bundle()
    path = folder / "manifest.json"
    manifest = manage.read(path)
    script = folder / "deploy" / "lan.py"
    if change == "missing":
        del manifest["files"]["deploy/lan.py"]
    elif change == "modified":
        script.write_text("changed")
    elif change == "symlink":
        saved = script.rename(tmp_path / "copy.py")
        script.symlink_to(saved)
    elif change == "schema":
        manifest["schema"] = 100
    elif change == "split":
        manifest["schema"] = 1
    elif change == "version":
        manifest["version"] = "../v1.0.0"
    elif change == "tag":
        manifest["images"]["smart-cinema"] = f"{REPO}/smart-cinema:latest"
    elif change == "mixed":
        manifest["images"]["smart-cinema"] = f"{REPO}/other/smart-cinema@{DIGESTS['smart-cinema']}"
    elif change == "wrong_role":
        manifest["images"]["smart-cinema"] = manifest["images"]["smart-home"]
    else:
        del manifest["images"]["smart-cinema"]
    manage.save(path, manifest)
    with pytest.raises(ValueError):
        manage.cache_bundle(tmp_path)
    assert not (tmp_path / "versions").exists()


def test_cached_bundle_is_immutable_and_checked_on_reentry(installed):
    deployment = installed
    expected = (OLD, deployment.config["manifest"])
    assert manage.cache_bundle(deployment.state) == expected
    path = manage.BUNDLE / "manifest.json"
    replacement = manage.read(path)
    replacement["images"]["smart-cinema"] = f"{REPO}/smart-cinema@sha256:" + "f" * 64
    manage.save(path, replacement)
    with pytest.raises(ValueError):
        manage.cache_bundle(deployment.state)
    assert manage.sha(deployment.folder / "manifest.json") == expected[1]
    manage.save(deployment.folder / "manifest.json", replacement)
    with pytest.raises(ValueError):
        manage.Deployment(deployment.state, deployment.config)


@pytest.mark.parametrize("wall", [False, True])
def test_compose_uses_explicit_project_inputs_and_disables_dotenv(monkeypatch, installed, wall):
    for name in ("COMPOSE_FILE", "COMPOSE_PROFILES", "COMPOSE_PROJECT_NAME", "FNOS_BIND_IP",
                 "SMART_HOME_PORT", "RELEASE_PRODUCT_IMAGE", "RELEASE_API_IMAGE", "RELEASE_ROOM_DATA", "CINEMA_DLNA_INTERFACE"):
        monkeypatch.setenv(name, "unrelated-host-value")
    deployment = as_wall(installed, extras=True) if wall else installed
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    deployment.compose(*manage.UP)
    args = run.call_args.args[0]
    env = run.call_args.kwargs["env"]
    assert args[:4] == ["docker", "compose", "-p", "client-a"]
    files = [Path(args[i + 1]) for i, flag in enumerate(args) if flag == "-f"]
    expected = ("wall", "cli", "dlna") if wall else ("home",)
    assert files == [deployment.folder / f"compose.{name}.yaml" for name in expected]
    assert "--no-build" in args and args[args.index("--pull") + 1] == "never"
    assert env["COMPOSE_DISABLE_ENV_FILE"] == "1" and "unrelated-host-value" not in env.values()
    assert env["RELEASE_PRODUCT_IMAGE"] == deployment.api == deployment.images["smart-cinema" if wall else "smart-home"]
    assert not {"RELEASE_API_IMAGE", "RELEASE_WEB_IMAGE", "RELEASE_FNOS_IMAGE"}.intersection(env)
    if wall:
        assert env["RELEASE_FNOS_TLS"] == "client-tls"
        assert env["FNOS_SETUP_DIR"] == deployment.storage["setup"]
    else:
        assert env["SMART_HOME_PORT"] == "18080" and env["RELEASE_ROOM_DATA"] == "old-room"


@pytest.mark.parametrize("kind", ["home", "wall", "wall-extras"])
def test_pull_only_the_selected_product(installed, monkeypatch, kind):
    deployment = installed if kind == "home" else as_wall(installed, extras=kind == "wall-extras")
    command = Mock()
    monkeypatch.setattr(manage, "docker", command)
    monkeypatch.setattr(manage, "output", lambda *args: "linux/x86_64" if args[0] == "info" else "linux/amd64")
    deployment.prepare(False)
    deployment.prepare(True)
    image = installed.images["smart-home" if kind == "home" else "smart-cinema"]
    command.assert_called_once_with("pull", image)
    assert deployment.services() == ({"api": image, "dlna": image} if kind == "wall-extras" else {"api": image})


def test_old_wall_keeps_original_images_and_cli_overlay(legacy, monkeypatch):
    deployment = as_wall(legacy, extras=True)
    images = deployment.images
    assert deployment.services() == {"api": images["api-fnos"], "init": images["api"],
                                     "web": images["web"], "dlna": images["api"]}
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    deployment.compose("config")
    env = run.call_args.kwargs["env"]
    assert env["RELEASE_API_IMAGE"] == images["api"]
    assert env["RELEASE_WEB_IMAGE"] == images["web"]
    assert env["RELEASE_FNOS_IMAGE"] == images["api-fnos"]
    assert "RELEASE_PRODUCT_IMAGE" not in env


def test_lock_serializes_the_same_customer_only(tmp_path):
    pytest.importorskip("fcntl")
    state = tmp_path / "client-a"
    with manage.locked(state, True), manage.locked(tmp_path / "client-b", True):
        with pytest.raises(ValueError):
            with manage.locked(state, False):
                pytest.fail("simultaneous writes")
    with manage.locked(state, False):
        assert (state / ".lock").exists()
    state.chmod(0o755)
    with pytest.raises(ValueError):
        with manage.locked(state, False):
            pytest.fail("public state directory")


@pytest.mark.parametrize("args", [
    ["install", "home", "--port", "0", "--project", "test"],
    ["install", "wall", "--family-port", "65536", "--project", "test"],
    ["rollback"], ["recover"],
])
def test_command_line_requires_safe_ports_and_explicit_restore(args, tmp_path):
    with pytest.raises(SystemExit) as failure:
        manage.arguments([*args, "--state", str(tmp_path)])
    assert failure.value.code == 2


@pytest.mark.parametrize("args", [
    ["home", "--project", "../bad"],
    ["wall", "--project", "test", "--bind-ip", "0.0.0.0"],
    ["wall", "--project", "test", "--bind-ip", "8.8.8.8"],
    ["wall", "--project", "test", "--family-port", "18621"],
])
def test_invalid_settings_are_rejected(args, tmp_path):
    with pytest.raises(ValueError):
        manage.settings(manage.arguments(["install", *args, "--state", str(tmp_path)]))


@pytest.fixture
def backend(monkeypatch):
    """Mock the I/O boundary while exercising the real journal, files and update order."""
    events = []

    def prepare(self, cached):
        if not cached:
            events.append("pull")

    def compose(self, action, *args, **kwargs):
        if action in ("stop", "down"):
            assert not args  # Never pass --volumes
            events.append(action)
        elif action == "up":
            events.append("start " + self.config["version"])
        else:
            assert action == "config"

    def capture(image, storage, archive):
        events.append("capture")
        archive.write_bytes(b"pre-update snapshot")

    def restore(image, archive, storage):
        assert archive.read_bytes() == b"pre-update snapshot"
        assert storage["room_data"] != "old-room"
        events.append("restore")

    monkeypatch.setattr(manage.Deployment, "prepare", prepare)
    monkeypatch.setattr(manage.Deployment, "compose", compose)
    monkeypatch.setattr(manage.Deployment, "check_owner", lambda self, **kwargs: None)
    monkeypatch.setattr(manage.Deployment, "probe", lambda self: 1024)
    monkeypatch.setattr(manage.snapshot, "capture", capture)
    monkeypatch.setattr(manage.snapshot, "restore", restore)
    monkeypatch.setattr(manage, "fresh_storage", lambda state, cfg: {"room_data": "restored-room"})
    return events


def update(deployment):
    manage.main(["update", "--state", str(deployment.state)])


def test_same_version_is_idle_and_older_package_cannot_downgrade(installed, bundle, backend):
    update(installed)
    bundle("v1.8.9")
    with pytest.raises(ValueError):
        update(installed)
    assert not backend
    assert manage.read(installed.state / "current.json") == installed.config


def test_upgrade_stops_only_after_preparation_and_tracks_backup(installed, bundle, backend):
    bundle(NEW)
    update(installed)
    assert backend == ["pull", "stop", "capture", "start " + NEW]
    result = manage.read(installed.state / "current.json")
    assert result["version"] == NEW and result["storage"] == installed.storage
    saved = installed.state / "backups" / result["previous"]
    assert manage.read(saved / "deployment.json")["version"] == OLD
    assert (saved / "data.tar").read_bytes() == b"pre-update snapshot"
    assert not (installed.state / "pending.json").exists()


def test_upgrade_and_rollback_keep_the_original_split_bundle(legacy, bundle, backend):
    bundle(NEW)
    update(legacy)
    assert backend == ["pull", "stop", "capture", "down", "start " + NEW]
    current = legacy.state / "current.json"
    assert not manage.Deployment(legacy.state, manage.read(current)).legacy
    backend.clear()
    manage.main(["rollback", "--state", str(legacy.state), "--confirm-restore"])
    assert backend == ["restore", "stop", "capture", "down", "start " + OLD]
    restored = manage.Deployment(legacy.state, manage.read(current))
    assert restored.legacy and restored.config["manifest"] == legacy.config["manifest"]
    assert restored.storage == {"room_data": "restored-room"}
    assert restored.services() == {"api": legacy.images["api"], "web": legacy.images["web"]}


@pytest.mark.parametrize("rollback", [False, True])
def test_interrupted_format_switch_restores_either_layout(legacy, bundle, backend, rollback, monkeypatch):
    bundle(NEW)
    args = ["update"]
    if rollback:
        update(legacy)
        backend.clear()
        args = ["rollback", "--confirm-restore"]
    up = manage.Deployment.up

    def interrupt_switch(self):
        if self.legacy == rollback:
            raise OSError("switch")
        up(self)

    monkeypatch.setattr(manage.Deployment, "up", interrupt_switch)
    with pytest.raises(OSError, match="switch"):
        manage.main([*args, "--state", str(legacy.state)])
    assert backend[-4:] == ["down", "restore", "down", "start " + (NEW if rollback else OLD)]
    active = manage.Deployment(legacy.state, manage.read(legacy.state / "current.json"))
    assert active.legacy != rollback and not (legacy.state / "pending.json").exists()


@pytest.mark.parametrize("failure", ["pull", "capture", "start"])
def test_failed_upgrade_preserves_last_working_version(installed, bundle, backend, monkeypatch, failure):
    bundle(NEW)
    if failure == "capture":
        monkeypatch.setattr(manage.snapshot, "capture", Mock(side_effect=OSError("capture")))
    else:
        method = "prepare" if failure == "pull" else "up"
        original = getattr(manage.Deployment, method)

        def fail_new(self, *args, **kwargs):
            if self.config["version"] == NEW:
                raise OSError(failure)
            return original(self, *args, **kwargs)

        monkeypatch.setattr(manage.Deployment, method, fail_new)
    with pytest.raises(OSError, match=failure):
        update(installed)
    active = manage.read(installed.state / "current.json")
    assert active["version"] == OLD and not (installed.state / "pending.json").exists()
    if failure == "pull":
        assert "stop" not in backend and active == installed.config
    elif failure == "capture":
        assert "stop" in backend and "restore" not in backend
        assert backend[-1] == "start " + OLD and active["storage"] == installed.storage
    else:
        assert "restore" in backend and backend[-1] == "start " + OLD
        assert active["storage"]["room_data"] == "restored-room"


@pytest.mark.parametrize("reason", ["self", "running", "extra", "bind", "needs_lan"])
def test_import_rejects_unsafe_legacy_projects(installed, monkeypatch, reason):
    records = {
        "api": {"State": {"Status": "exited"}, "Mounts": [
            {"Destination": "/data", "Type": "volume", "Name": "legacy-data"}]},
        "web": {"State": {"Status": "exited"}, "Mounts": []},
    }
    if reason == "running":
        records["api"]["State"]["Status"] = "running"
    elif reason == "extra":
        records["unrecognized"] = {"State": {"Status": "exited"}, "Mounts": []}
    elif reason == "bind":
        records["api"]["Mounts"][0]["Type"] = "bind"
    elif reason == "needs_lan":
        records["web"]["Mounts"].append({"Destination": "/etc/nginx/tls/tls.crt"})
    monkeypatch.setattr(manage, "containers", lambda name: records)
    with pytest.raises(ValueError):
        manage.import_stopped(installed, installed.project if reason == "self" else "legacy", None)


def test_import_single_product_checks_the_source_and_copies_its_volume(installed, monkeypatch):
    records = {"api": {"Config": {"Image": installed.api}, "State": {"Status": "exited"}, "Mounts": [
        {"Destination": "/data", "Type": "volume", "Name": "previous-home"}]}}
    capture, restore = Mock(), Mock()
    monkeypatch.setattr(manage, "containers", lambda name: records)
    monkeypatch.setattr(manage.Deployment, "probe", lambda self: 1024)
    monkeypatch.setattr(manage.snapshot, "capture", capture)
    monkeypatch.setattr(manage.snapshot, "restore", restore)
    manage.import_stopped(installed, "source", None)
    assert capture.call_args.args[1] == {"room_data": "previous-home"}
    restore.assert_called_once_with(installed.api, capture.call_args.args[2], installed.storage)
    records["api"]["Config"]["Image"] = installed.images["smart-cinema"]
    with pytest.raises(ValueError):
        manage.import_stopped(installed, "source", None)
    capture.assert_called_once()


@pytest.mark.parametrize("reason", ["dlna", "cli", "organizer", "missing_init", "missing_tls"])
def test_import_refuses_to_silently_drop_wall_features(installed, monkeypatch, reason):
    deployment = as_wall(installed)
    records = {name: {"State": {"Status": "exited"}, "Config": {"Env": []}, "Mounts": []}
               for name in ("api", "web", "init", "dlna")}
    records["api"]["Mounts"] = [
        {"Destination": "/data", "Type": "volume", "Name": "legacy-wall"},
        {"Destination": "/setup-data", "Type": "bind", "Source": "/legacy/settings"},
    ]
    records["web"]["Mounts"] = [{"Destination": "/tls", "Type": "volume", "Name": "legacy-tls"}]
    records["init"]["Mounts"] = [{"Destination": "/certs", "Type": "bind", "Source": "/legacy/certs"}]
    if reason != "dlna":
        del records["dlna"]
    if reason == "missing_init":
        del records["init"]
    if reason == "missing_tls":
        records["web"]["Mounts"].clear()
    if reason == "cli":
        records["api"]["Config"]["Env"].append("FNOS_CLI_BIN=/usr/local/bin/fnos-cli")
    if reason == "organizer":
        records["api"]["Mounts"].append({"Destination": "/organize/media", "Type": "bind", "Source": "/library"})
    monkeypatch.setattr(manage, "containers", lambda name: records)
    with pytest.raises(ValueError):
        manage.import_stopped(deployment, "legacy", None)


def test_backup_from_another_customer_is_refused_before_stopping(installed, backend):
    token = "20261228-121200-abcdef0123"
    backup = installed.state / "backups" / token
    backup.mkdir(parents=True)
    manage.save(backup / "deployment.json", {**installed.config, "project": "client-b"})
    with pytest.raises(ValueError):
        manage.main(["rollback", "--state", str(installed.state), "--confirm-restore", "--backup", token])
    assert "stop" not in backend and "restore" not in backend
    assert manage.read(installed.state / "current.json") == installed.config


def test_committed_update_survives_an_interrupted_journal_cleanup(installed, backend, bundle):
    bundle(NEW)
    update(installed)
    current = manage.read(installed.state / "current.json")
    pending = installed.state / "pending.json"
    manage.save(pending, {"original": installed.config, "transaction": current["transaction"],
                          "backup": current["previous"]})
    backend.clear()
    manage.main(["recover", "--state", str(installed.state), "--confirm-restore"])
    assert not backend and not pending.exists()
    assert manage.read(installed.state / "current.json") == current


def test_interrupted_switch_requires_explicit_recovery_and_uses_its_snapshot(installed, backend):
    token = manage.backup_stopped(installed)
    pending = installed.state / "pending.json"
    manage.save(pending, {"original": installed.config, "transaction": "interrupted", "backup": token})
    backend.clear()
    with pytest.raises(ValueError, match="recover"):
        update(installed)
    assert not backend and pending.exists()
    manage.main(["recover", "--state", str(installed.state), "--confirm-restore"])
    assert backend == ["restore", "stop", "start " + OLD]
    assert manage.read(installed.state / "current.json")["storage"]["room_data"] == "restored-room"
    assert not pending.exists()


def test_expired_leaf_can_renew_before_stopping_without_modifying_old_chain(installed, backend, monkeypatch):
    lan = installed.state / "lan"
    lan.mkdir()
    (lan / "ca.crt").write_text("same-root")
    (lan / "leaf").write_text("expired")
    owner = {**installed.config, "lan": ["192.168.1.2", 8443],
             "storage": {**installed.storage, "lan": str(lan)}}
    manage.save(installed.state / "current.json", owner)
    tools = Mock()

    def certificates(action, ip, folder, *, image):
        assert image == installed.api and ip == "192.168.1.2"
        assert folder != lan and (folder / "ca.crt").read_text() == "same-root"
        if action == "renew":
            assert "stop" not in backend
            (folder / "leaf").write_text("renewed")
        assert (folder / "leaf").read_text() == "renewed"

    tools.certificates.side_effect = certificates
    monkeypatch.setattr(manage, "lan_tools", lambda folder: tools)
    manage.main(["renew", "--state", str(installed.state)])
    target = Path(manage.read(installed.state / "current.json")["storage"]["lan"])
    assert (target / "leaf").read_text() == "renewed"
    assert (lan / "leaf").read_text() == "expired"
    assert backend == ["stop", "capture", "start " + OLD]
    tools.check_service.assert_called_once_with("192.168.1.2", 8443, target, wait=True)


@pytest.mark.parametrize("fault", ["image", "volume", "owner", "missing"])
def test_live_deployment_drift_is_rejected(installed, monkeypatch, fault):
    config = str(installed.folder / "compose.home.yaml")
    label = "com.docker.compose.project.config_files"
    live = {"api": {"Config": {"Image": installed.api, "Labels": {label: config}}, "Mounts": []}}
    live["api"]["Mounts"] = [{"Destination": "/data", "Name": "old-room"}]
    monkeypatch.setattr(manage, "containers", lambda name: live)
    installed.check_owner()
    if fault == "image":
        live["api"]["Config"]["Image"] = "other:latest"
    elif fault == "volume":
        live["api"]["Mounts"][0]["Name"] = "other-room"
    elif fault == "owner":
        live["api"]["Config"]["Labels"][label] = "/other/compose.yaml"
    else:
        live["api"]["Mounts"].clear()
    with pytest.raises(ValueError):
        installed.check_owner()


@pytest.mark.parametrize("missing", ["/data", "/tls", "/certs", "/setup-data"])
def test_cinema_mounts_belong_to_the_combined_service(installed, monkeypatch, missing):
    wall = as_wall(installed)
    config = {"Image": wall.api, "Labels": {"com.docker.compose.project.config_files":
                                           str(wall.folder / "compose.wall.yaml")}}
    mounts = [{"Destination": dest, "Source": wall.storage[name]} for dest, name in (
        ("/data", "fnos_data"), ("/tls", "fnos_tls"), ("/certs", "certs"), ("/setup-data", "setup"))]
    live = {"api": {"Config": config, "Mounts": mounts}}
    monkeypatch.setattr(manage, "containers", lambda name: live)
    wall.check_owner()
    live["api"]["Mounts"] = [entry for entry in mounts if entry["Destination"] != missing]
    with pytest.raises(ValueError, match=missing):
        wall.check_owner()
