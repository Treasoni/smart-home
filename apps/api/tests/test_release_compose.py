"""Render customer Compose files locally without a daemon, registry or customer state."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(not shutil.which("docker"), reason="Docker CLI is not installed")

API = "registry.example.invalid/house/api@sha256:" + "1" * 64
WEB = "registry.example.invalid/house/web@sha256:" + "2" * 64
CLI = "registry.example.invalid/house/cli@sha256:" + "3" * 64
IMAGES = {"RELEASE_API_IMAGE": API, "RELEASE_WEB_IMAGE": WEB}
HOME = {**IMAGES, "RELEASE_ROOM_DATA": "customer-room-v1", "SMART_HOME_PORT": "18080"}
WALL = {
    **IMAGES, "RELEASE_FNOS_DATA": "customer-media-v1", "RELEASE_FNOS_TLS": "customer-tls-v1",
    "FNOS_SETUP_DIR": str(ROOT / "customer settings"), "FNOS_CERT_DIR": str(ROOT / "customer certs"),
    "FNOS_BIND_IP": "127.0.0.1", "FNOS_ADMIN_PORT": "28621", "FNOS_FAMILY_PORT": "28622",
}
OPTIONS = {"cli": {"RELEASE_FNOS_IMAGE": CLI}, "dlna": {"CINEMA_DLNA_INTERFACE": "192.168.1.5"},
           "lan": {"SMART_HOME_LAN_IP": "192.168.1.6", "SMART_HOME_TLS_DIR": str(ROOT / "home tls")}}


def render(app, *overlays, missing=None, source=False):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("COMPOSE_", "RELEASE_", "FNOS_", "SMART_HOME_", "CINEMA_"))}
    env.update(COMPOSE_DISABLE_ENV_FILE="1", QUARK_COOKIE="do-not-inherit", TMDB_READ_TOKEN="do-not-inherit")
    env.update(HOME if app == "home" else WALL)
    for option in overlays:
        env.update(OPTIONS[option])
    if missing:
        del env[missing]

    args = ["docker", "compose", "-p", f"customer-a-{app}"]
    if source:
        files = {"home": "compose.yaml", "wall": "deploy/compose.fnos.yaml",
                 "cli": "deploy/compose.fnos-cli.yaml", "dlna": "deploy/compose.fnos-dlna.yaml"}
    else:
        # In the tarball the release YAMLs are at the root, beside deploy/.
        args.extend(["--project-directory", str(ROOT)])
        files = {name: f"deploy/release/compose.{name}.yaml" for name in ("home", "wall", "cli", "dlna")}
    files["lan"] = "compose.lan.yaml"
    for name in (app, *overlays):
        args.extend(["-f", files[name]])
    result = subprocess.run([*args, "config", "--format", "json"], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=20)
    if missing:
        assert result.returncode != 0 and missing in result.stderr
        return
    assert result.returncode == 0, result.stderr
    assert "do-not-inherit" not in result.stdout and "docker.sock" not in result.stdout
    return json.loads(result.stdout)


def normalize_bind(mount):
    # Some Compose versions omit the false flag in JSON. Only accept the
    # exact empty bind object as its equivalent, never an absent bind or true.
    if mount["type"] == "bind" and mount.get("bind") == {}:
        mount["bind"]["create_host_path"] = False


@pytest.mark.parametrize("options", [{}, {"create_host_path": False}])
def test_bind_renderings_match(options):
    mount = {"type": "bind", "bind": options}
    normalize_bind(mount)
    assert mount["bind"] == {"create_host_path": False}


@pytest.mark.parametrize("fields", [
    {}, {"bind": {"create_host_path": True}}, {"bind": {"propagation": "shared"}},
])
def test_different_bind_settings_still_fail_comparison(fields):
    mount = {"type": "bind", **fields}
    normalize_bind(mount)
    assert mount != {"type": "bind", "bind": {"create_host_path": False}}


@pytest.mark.parametrize(("app", "overlays"), [
    ("home", ()), ("home", ("lan",)),
    ("wall", ()), ("wall", ("cli",)), ("wall", ("dlna",)), ("wall", ("cli", "dlna")),
])
def test_release_matches_source_except_images_and_persistent_storage(app, overlays):
    project = render(app, *overlays)
    original = render(app, *overlays, source=True)
    assert project["name"] == f"customer-a-{app}"
    expected = {"api": CLI if "cli" in overlays else API, "web": WEB}
    if app == "wall":
        expected["init"] = API
    if "dlna" in overlays:
        expected["dlna"] = API
    services = project["services"]
    assert {name: service["image"] for name, service in services.items()} == expected
    for name, service in services.items():
        assert "build" not in service and service["pull_policy"] == "never"
        # Compare all other settings, including privileges, health checks, LAN and port isolation.
        reference = original["services"][name]
        reference.pop("build", None)
        reference.update(image=expected[name], pull_policy="never")
        for mount in reference.get("volumes", []):
            if mount["target"] == "/certs":
                mount["source"] = WALL["FNOS_CERT_DIR"]
            if mount["type"] == "bind":
                mount["bind"] = {"create_host_path": False}
        for mount in service.get("volumes", []):
            normalize_bind(mount)
        assert service == reference

    volumes = project["volumes"]
    data = {"room_data": HOME["RELEASE_ROOM_DATA"]} if app == "home" else {
        "fnos_data": WALL["RELEASE_FNOS_DATA"], "fnos_tls": WALL["RELEASE_FNOS_TLS"],
    }
    if "dlna" in overlays:
        socket = volumes.pop("dlna_socket")
        assert not socket.get("external") and socket["name"] == project["name"] + "_dlna_socket"
    assert set(volumes) == set(data)
    for name, external_name in data.items():
        assert volumes[name]["external"] and volumes[name]["name"] == external_name


@pytest.mark.parametrize(("app", "overlays", "missing"), [
    *(("home", (), key) for key in (*IMAGES, "RELEASE_ROOM_DATA")),
    *(("wall", (), key) for key in (*IMAGES, "RELEASE_FNOS_DATA", "RELEASE_FNOS_TLS",
                                   "FNOS_CERT_DIR", "FNOS_SETUP_DIR")),
    ("wall", ("cli",), "RELEASE_FNOS_IMAGE"),
    ("wall", ("dlna",), "CINEMA_DLNA_INTERFACE"),
])
def test_release_rejects_missing_inputs(app, overlays, missing):
    render(app, *overlays, missing=missing)
