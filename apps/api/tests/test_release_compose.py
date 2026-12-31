"""Render customer Compose files locally without a daemon, registry or customer state."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(not shutil.which("docker"), reason="Docker CLI is not installed")

HOUSE = "registry.example.invalid/house/smart-home@sha256:" + "1" * 64
CINEMA = "registry.example.invalid/house/smart-cinema@sha256:" + "2" * 64
HOME = {"RELEASE_PRODUCT_IMAGE": HOUSE, "RELEASE_ROOM_DATA": "customer-room-v1", "SMART_HOME_PORT": "18080"}
WALL = {
    "RELEASE_PRODUCT_IMAGE": CINEMA, "RELEASE_FNOS_DATA": "customer-media-v1", "RELEASE_FNOS_TLS": "customer-tls-v1",
    "FNOS_SETUP_DIR": str(ROOT / "customer settings"), "FNOS_CERT_DIR": str(ROOT / "customer certs"),
    "FNOS_BIND_IP": "127.0.0.1", "FNOS_ADMIN_PORT": "28621", "FNOS_FAMILY_PORT": "28622",
}
OPTIONS = {"cli": {}, "dlna": {"CINEMA_DLNA_INTERFACE": "192.168.1.5"},
           "lan": {"SMART_HOME_LAN_IP": "192.168.1.6", "SMART_HOME_TLS_DIR": str(ROOT / "home tls")}}


def test_root_compose_starts_both_products_without_host_configuration(tmp_path):
    # Render the unmodified file without a checkout, .env, registry or Docker daemon.
    shutil.copyfile(ROOT / "compose.yaml", tmp_path / "compose.yaml")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("COMPOSE_", "SMART_HOME_", "CINEMA_", "FNOS_", "SMART_BOX_"))}
    output = subprocess.check_output(["docker", "compose", "config", "--format", "json"],
                                     cwd=tmp_path, env=env, timeout=20)
    project = json.loads(output)
    assert project["name"] == "smart-home-lan"
    services = project["services"]
    assert set(services) == {"hub", "cinema"}
    hub, cinema = services["hub"], services["cinema"]
    assert cinema["depends_on"]["hub"]["condition"] == "service_healthy"
    assert not hub.get("depends_on")

    repo = "docker.io/zhqnboutlook/smart-home"
    version = hub["image"].split(":")[-1]
    assert re.fullmatch(r"v\d+\.\d+\.\d+", version)
    assert hub["image"] == f"{repo}:{version}"
    assert cinema["image"] == f"{repo}:cinema-{version}"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "git clone https://github.com/Treasoni/smart-home.git\ncd smart-home\ndocker compose up -d\n" in readme

    for service in services.values():
        assert service["pull_policy"] == "missing"
        assert f"`{service['image']}`" in readme
        assert service["restart"] == "unless-stopped"
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert not any(service.get(key) for key in (
            "build", "profiles", "privileged", "network_mode", "devices", "container_name", "volumes_from",
        ))
        assert all(mount["type"] == "volume" for mount in service["volumes"])
        assert all(port["host_ip"] == "0.0.0.0" and port["protocol"] == "tcp" for port in service["ports"])

    common = {"SMART_HOME_AUTO_LAN": "1", "SMART_HOME_BOX": "1", "SMART_HOME_COMBINED": "1"}
    assert hub["environment"] == {**common, "EXPECTED_PRODUCT": "home"}
    assert cinema["environment"] == {**common, "EXPECTED_PRODUCT": "wall", "CINEMA_LAN_PORT": "18622"}
    assert {(p["published"], p["target"]) for p in hub["ports"]} == {("8443", 8443)}
    assert {(p["published"], p["target"]) for p in cinema["ports"]} == {("18621", 8443), ("18622", 8444)}

    def mounts(service):
        return {(m["target"], m["source"], m.get("read_only", False)) for m in service["volumes"]}

    assert mounts(hub) == {
        ("/data", "hub_data", False), ("/tls", "hub_tls", False), ("/run/bridge", "hub_bridge", False),
        ("/run/wall-bridge", "wall_bridge", True),
    }
    assert mounts(cinema) == {
        ("/data", "cinema_data", False), ("/setup-data", "cinema_setup", False),
        ("/certs", "hub_tls", True), ("/run/bridge", "hub_bridge", True),
        ("/run/wall-bridge", "wall_bridge", False),
    }
    for name, volume in project["volumes"].items():
        assert volume["name"] == f"smart-home-lan_{name}"
        assert not volume.get("external") and not volume.get("driver_opts")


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
        files = {"home": "compose.dev.yaml", "wall": "deploy/compose.fnos.yaml", "lan": "compose.lan.yaml",
                 "cli": "deploy/compose.fnos-cli.yaml", "dlna": "deploy/compose.fnos-dlna.yaml"}
    else:
        # In the tarball the release YAMLs are at the root, beside deploy/.
        args.extend(["--project-directory", str(ROOT)])
        files = {name: f"deploy/release/compose.{name}.yaml" for name in ("home", "wall", "cli", "dlna", "lan")}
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
def test_product_preserves_ports_settings_mounts_and_optional_discovery(app, overlays):
    project = render(app, *overlays)
    original = render(app, *overlays, source=True)
    assert project["name"] == f"customer-a-{app}"
    source = original["services"]
    services = project["services"]
    product = services["api"]
    image = HOUSE if app == "home" else CINEMA
    assert set(services) == ({"api", "dlna"} if "dlna" in overlays else {"api"})
    for service in services.values():
        assert service["image"] == image
        assert "build" not in service and service["pull_policy"] == "never"
        assert service["security_opt"] == ["no-new-privileges:true"]
    assert "network_mode" not in product and "privileged" not in product
    assert all(product.get(name) is None for name in ("command", "entrypoint", "healthcheck", "user"))
    assert product["ports"] == source["web"]["ports"]
    assert 8000 not in {port["target"] for port in product["ports"]}
    init_env = dict(source.get("init", {}).get("environment", {}))
    if "dlna" in overlays:
        assert init_env.pop("FNOS_DLNA_INIT") == "1"
    assert product["environment"] == {"EXPECTED_PRODUCT": app, **source["api"]["environment"], **init_env}
    assert product.get("tmpfs") == source["api"].get("tmpfs")
    assert product.get("restart") == source["api"].get("restart")

    # The wall now initializes certificates in the same container. The CLI
    # and gateway config ship in the image, never from a host code mount.
    mounted = {mount["target"]: mount for mount in product["volumes"]}
    expected = {}
    for role in (["api", "web"] if app == "home" else ["api", "init"]):
        for mount in source[role].get("volumes", []):
            target = mount["target"]
            if target in ("/init.py", "/init_fnos.py", "/dlna-socket"):
                continue
            if target == "/certs":
                mount["source"] = WALL["FNOS_CERT_DIR"]
            if mount["type"] == "bind":
                mount["bind"] = {"create_host_path": False}
            expected[target] = mount
    for mount in mounted.values():
        normalize_bind(mount)
    assert mounted == expected

    if "dlna" in overlays:
        # Keep the API on the read-only socket path, with no writable alias.
        assert [m["target"] for m in product["volumes"] if m["source"] == "dlna_socket"] == ["/run/dlna"]
        assert mounted["/run/dlna"]["read_only"] is True
        reference = source["dlna"]
        reference.pop("build")
        dependency = {**reference["depends_on"]["init"], "condition": "service_healthy"}
        reference.update(image=CINEMA, pull_policy="never", user="10001:10001", depends_on={"api": dependency})
        assert services["dlna"] == reference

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
    *(("home", (), key) for key in ("RELEASE_PRODUCT_IMAGE", "RELEASE_ROOM_DATA")),
    *(("wall", (), key) for key in ("RELEASE_PRODUCT_IMAGE", "RELEASE_FNOS_DATA", "RELEASE_FNOS_TLS",
                                   "FNOS_CERT_DIR", "FNOS_SETUP_DIR")),
    ("wall", ("cli",), "RELEASE_PRODUCT_IMAGE"),
    ("home", ("lan",), "SMART_HOME_TLS_DIR"),
    ("home", ("lan",), "SMART_HOME_LAN_IP"),
    ("wall", ("dlna",), "CINEMA_DLNA_INTERFACE"),
])
def test_release_rejects_missing_inputs(app, overlays, missing):
    render(app, *overlays, missing=missing)
