"""Replace only cinema.image on a disposable, loopback-only combined installation.

Run from a staged release tree with tests/ from 64bc664 and all images preloaded:
python3 -B deploy/media_smoke.py NEW_CINEMA_IMAGE [OLD_COMPOSE_YAML]
"""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from auto_lan_smoke import ADMIN, CLAIM, CONFIG, HOME, WATCH, Client, Pair, first_admin, verify_watch
from compose_smoke import check, credentials, smoke_environment

FNOS = "/api/admin/fnos"
COMPANION = FNOS + "/companion"
LOCAL = "/api/cinema/local"
MOUNTS = {
    "hub": {"/data": ("hub_data", True), "/tls": ("hub_tls", True), "/run/bridge": ("hub_bridge", True)},
    "cinema": {"/data": ("cinema_data", True), "/setup-data": ("cinema_setup", True),
               "/certs": ("hub_tls", False), "/run/bridge": ("hub_bridge", False)},
}
# Run inside cinema. A health check alone cannot distinguish a private listener
# from a wildcard listener exposed to other containers on the same network.
PROBE = """
import http.client, json, sys
from pathlib import Path

listeners = []
for name in ("tcp", "tcp6"):
    table = Path("/proc/net") / name
    if name == "tcp6" and not table.exists():
        continue
    for line in table.read_text().splitlines()[1:]:
        fields = line.split()
        if fields[3] == "0A" and fields[1].endswith(":22B8"):
            listeners.append(fields[1])
enabled = sys.argv[1] == "on"
if listeners != (["0100007F:22B8"] if enabled else []):
    raise RuntimeError("Unexpected port 8888 listeners: " + repr(listeners))
if enabled:
    conn = http.client.HTTPConnection("127.0.0.1", 8888, timeout=3)
    try:
        conn.request("GET", "/api/health")
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("PanSou health failed")
        status = json.loads(response.read())
        print(json.dumps({key: status.get(key) for key in (
            "status", "auth_enabled", "plugins_enabled", "plugin_count", "channels_count")}))
    finally:
        conn.close()
"""


def containers(pair):
    check(set(pair.compose("ps", "--all", "--services").split()) == set(MOUNTS), "Expected only hub and cinema")
    result = {}
    for service, expected in MOUNTS.items():
        ident = pair.compose("ps", "--quiet", service)
        raw = subprocess.check_output(["docker", "inspect", "--format", "{{json .Mounts}}", ident],
                                      env=smoke_environment(), text=True, timeout=20)
        mounts = json.loads(raw)
        check(len(mounts) == len(expected) and all(m["Type"] == "volume" for m in mounts), "Extra mount")
        check({m["Destination"]: (m["Name"], m["RW"]) for m in mounts} ==
              {target: (pair.project + "_" + key, rw) for target, (key, rw) in expected.items()},
              "Changed data, TLS, setup or bridge volume")
        result[service] = ident
    return result


def up_cinema(pair):
    pair.compose("up", "-d", "--no-deps", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "180",
                 "cinema")
    pair.check_tls()  # Re-read random loopback ports and pin the original certificate.


def state(pair, owner, revision, *, enabled=False, paused=False):
    deadline = time.monotonic() + 30
    while True:
        search = owner(ADMIN, FNOS + "/search")
        check(search["revision"] == revision and not search["items"] and not search["follows"],
              "Settings changed or unexpected search jobs appeared")
        status = search["companion"]
        check(status and status["enabled"] is enabled and status["paused"] is paused,
              "Unexpected automatic search preference")
        if status["ready"] is enabled and status["running"] is enabled:
            break
        check(enabled and time.monotonic() < deadline, "Unexpected automatic search runtime state")
        time.sleep(0.5)
    raw = pair.compose("exec", "-T", "cinema", "python", "-IB", "-c", PROBE, "on" if enabled else "off")
    if enabled:
        health = json.loads(raw)
        check(health["status"] == "ok" and health["auth_enabled"] is False and health["plugins_enabled"] is True
              and all(type(health[k]) is int and health[k] > 0 for k in ("plugin_count", "channels_count")),
              f"Unexpected PanSou health: {health}")
        print("Loopback-only PanSou ready", health, flush=True)


def exercise(pair, image):
    config = json.loads(pair.config)
    check(all(not svc.get("tmpfs") for svc in config["services"].values()), "Unexpected temporary filesystem")
    check(config["services"]["cinema"]["image"] != image, "Choose a different cinema image")
    pair.start()
    original = containers(pair)
    owner, login = first_admin(pair, HOME, "/api/auth/setup", 201)
    password = {"password": secrets.token_hex(16)}
    owner(ADMIN, CLAIM, password)
    room = owner(HOME, "/api/rooms", {"name": "书房"}, 201)
    member = credentials()
    access = "/api/users/" + owner(HOME, "/api/users", member, 201)["id"]
    owner(HOME, access, {"cinema": True}, method="PATCH")
    saved = owner(ADMIN, FNOS + "/wall", {"revision": owner(ADMIN, CONFIG)["revision"],
                                         "player_environment": "apple_share"})
    revision = saved["revision"]

    # Preserve every original service setting and mount. Only change the image.
    config["services"]["cinema"]["image"] = image
    pair.config = json.dumps(config)
    up_cinema(pair)
    upgraded = containers(pair)
    check(upgraded["hub"] == original["hub"] and upgraded["cinema"] != original["cinema"],
          "Only the cinema container should be replaced")

    owner = Client(pair)
    owner(HOME, "/api/auth/login", login)
    check(owner(HOME, "/api/rooms") == [room], "Room did not survive the image change")
    owner(ADMIN, FNOS + "/official", status=401)
    owner(ADMIN, "/api/admin/login", password)
    settings = owner(ADMIN, CONFIG)
    check(settings["revision"] == revision and settings["player_environment"] == "apple_share"
          and settings["combined"] and settings["cli_available"], "Old preferences or embedded CLI unavailable")
    official = owner(ADMIN, FNOS + "/official")
    check(official["available"] and not official["connected"], "Official authorization should be available independently")
    family = Client(pair)
    family(HOME, "/api/auth/login", member)
    verify_watch(family)
    family(ADMIN, FNOS + "/official", status=403)
    family(ADMIN, COMPANION + "/enable", {"revision": revision}, 403)
    check(family(WATCH, LOCAL)["items"] == [], "Expected an empty family library")
    state(pair, owner, revision)
    print("Original rooms, permissions, settings, CLI and default-off state passed", flush=True)

    for action in ("enable", "pause"):
        result = owner(ADMIN, COMPANION + "/" + action, {"revision": revision})
        if action == "pause":
            check(result["stopped"], "PanSou did not stop")
        revision = result["revision"]
        state(pair, owner, revision, enabled=action == "enable", paused=action == "pause")
        pair.compose("stop", "cinema")
        up_cinema(pair)
        owner(ADMIN, "/api/admin/login", password)
        state(pair, owner, revision, enabled=action == "enable", paused=action == "pause")
        verify_watch(family)
        print(f"PanSou {action} and cinema restart passed without a search", flush=True)

    check(containers(pair)["hub"] == original["hub"], "Hub changed during a cinema restart")
    owner(HOME, access, {"cinema": False}, method="PATCH")
    family(WATCH, LOCAL, status=403)
    verify_watch(family, denied=True)
    print("Family access revoked, two services and all original volumes verified", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Preloaded test cinema image")
    parser.add_argument("compose", type=Path, nargs="?", default=ROOT / "compose.yaml")
    args = parser.parse_args()
    pair = Pair(args.compose.resolve(strict=True), None)
    try:
        exercise(pair, args.image)
    finally:
        pair.compose("down", "--volumes", "--remove-orphans")
