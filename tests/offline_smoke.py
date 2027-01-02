"""Build/load a test bundle, then claim two fresh managed homes using only local images."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from upgrade_smoke import HOME, UPDATES, Client, Stack, channel, check, credentials, docker, image_id, smoke_environment
from deploy import pack_offline
from ha_compatibility import Household, bundled_ha

# Only test network routing is replaced. The installer, signatures, application
# images, CLI, data, HTTPS, first setup and restart all use production paths.
ISOLATE = """
from deploy.updater import engine, service
engine.PORTS.update(hub=['127.0.0.1::8443'], cinema=['127.0.0.1::8443', '127.0.0.1::8444'])
engine.PORTS['libretv-gateway'] = ['127.0.0.1::8443']
original = engine.docker
def local(*args, **kwargs):
    if args[0] == 'pull':
        raise RuntimeError('offline')
    return original(*args, **kwargs)
engine.docker = local
service.main()
"""


def bundle(output, images, project, ha_mode=None):
    repository = "docker.io/thome" + secrets.token_hex(8) + "/smart-home"
    ids = {s: image_id(tag) for s, tag in images.items()}
    key = Ed25519PrivateKey.generate()
    signed = channel.sign(dict(schema=channel.ARTIFACT, repository=repository, version="v1.6.0",
                               min_version="v1.5.0", notes="离线演练",
                               images={s: ids[s] for s in ("hub", "cinema")}), key)
    tags = []
    try:
        for service, identifier in ids.items():
            tag = repository + ":" + service
            docker("image", "tag", identifier, tag)
            tags.append(tag)
        pack_offline.build(output, signed, key, channel.public_key(key), ids["updater"],
                           repository=repository, project=project, ha_mode=ha_mode)
    finally:
        if tags:
            docker("image", "rm", *tags)
    for line in (output / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split("  ")
        check(name in {"images.tar", "compose.offline.yaml"}, "Unexpected artifact")
        with (output / name).open("rb") as handle:
            check(hashlib.file_digest(handle, "sha256").hexdigest() == expected, "Offline file changed")
    docker("image", "load", "-i", str(output / "images.tar"), timeout=600)
    return (output / "compose.offline.yaml").read_text()


def launch(stack, source, mode=None):
    config = json.loads(stack.compose("config", "--format", "json", source=source))
    check(config["name"] == stack.project and set(config["services"]) == {"updater"}, "Unsafe test project")
    updater = config["services"]["updater"]
    check(updater["pull_policy"] == "never" and updater["environment"]["OFFLINE_BUNDLE"], "Expected offline mode")
    updater.pop("networks", None)
    isolate = ISOLATE
    if mode:
        check(updater["environment"]["HOME_HA_MODE"] == "bundled", "Wrong installation default")
        updater["environment"]["HOME_HA_MODE"] = mode
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        isolate = f"from deploy.updater import bundled_ha\nbundled_ha.SETUP_PORT = '{port}'\n" + isolate
    updater.update(network_mode="none", entrypoint=["python", "-c"], command=[isolate])
    stack.config = json.dumps(config)
    stack.start()


def claim(stack, *, previous=None):
    state = stack.admin(HOME, "/api/auth/session")
    device = state["claim"]["device_id"]
    check(state["setup_required"] and not state["claim"]["issued"], "Unexpected first-run state")
    owner = credentials()
    stack.admin(HOME, "/api/auth/setup", owner, 403)
    hub = stack.project + "-hub"
    card = docker("exec", "--user", "10001:10001", hub, "python", "-m", "app.claim", "issue", "--html")
    identity, code = re.findall(r"<code>([A-Z2-9-]+)</code>", card)
    check(identity.replace("-", "") == device, "Wrong card identity")
    if previous:
        check(device != previous[0] and code != previous[1], "Cloned credentials")
        stack.admin(HOME, "/api/auth/setup", {**owner, "claim_code": previous[1]}, 403)
        stack.admin(HOME, "/api/auth/setup", {**owner, "claim_code": code}, 201)
    else:
        # The printed card is produced on one network, and scanned on another.
        stack.host = "192.168.42.23"
        image = re.search(r"data:image/png;base64,([^\"]+)", card)[1]
        payload = dict(project=stack.project, host=stack.host, certificate=stack.certificate,
                       owner=owner, claimImage=image, mobile=True)
        subprocess.run(["node", Path(__file__).with_name("upgrade_browser.mjs")], input=json.dumps(payload),
                       text=True, check=True, timeout=60, env=smoke_environment())
        stack.admin(HOME, "/api/auth/login", owner)
    stack.admin(HOME, "/api/auth/setup", {**owner, "claim_code": code}, 409)
    room = stack.admin(HOME, "/api/rooms", {"name": "书房", "kind": "study"}, 201)
    check(stack.admin(HOME, UPDATES)["checkedAt"] is None, "Unexpected automatic update check")
    check(code.replace("-", "") not in docker("logs", hub), "Credential in startup logs")
    docker("restart", hub)
    stack.start(recreate=True)
    stack.host = "10.0.1.22"
    other = Client(stack)
    check(not other(HOME, "/api/auth/session")["setup_required"], "First setup reopened")
    other(HOME, "/api/auth/login", owner)
    stack.admin = other  # Only the new host has a fresh session after the simulated move.
    check(other(HOME, "/api/rooms") == [room], "Lost room on restart")
    check(other(HOME, UPDATES)["checkedAt"] is None, "Unexpected update check after restart")
    return device, code


def check_mode(stack, mode):
    state = stack.admin(HOME, "/api/ha")
    check(state.get("installation") == mode and state["status"] == "unconfigured", "Wrong initial HA state")
    managed = stack.project + "-ha"
    active = docker("ps", "-q", "--filter", "name=^/" + managed + "$")
    check(bool(active) == (mode == "bundled"), "Unexpected HA container")
    if mode == "skip":
        return

    # Only this test bridge substitutes for household LAN access. No host networking.
    if mode == "bundled":
        name = managed
        docker("network", "connect", stack.project + "-lan", managed)
    else:
        name = stack.project + "-external"
        active = docker("run", "--rm", "--detach", "--pull=never", "--name", name,
                        "--network", stack.project + "-lan", "--publish", "127.0.0.1::8123",
                        bundled_ha.staged_image(bundled_ha.DEFAULT_DIGEST))
    try:
        house = Household(name)
        house.setup()
        asyncio.run(house.wait_for("config"))
        print("Private test HA ready", mode, flush=True)
        stack.connect()
        connection = dict(url="http://" + name + ":8123", token=house.token)
        state = stack.admin(HOME, "/api/ha", connection, method="PUT")
        check(state["status"] == "connected", "Home failed to sync HA")
        path = "/api/ha/onboarding?config_version=" + str(state["config_version"])
        result = stack.admin(HOME, path, {})
        check(result["guidance"]["areas_available"] and result["state"]["status"] == "connected",
              "Missing live HA registry")
        print("Live HA inventory available", mode, flush=True)
        stack.start(recreate=True)
        check(docker("inspect", "--format", "{{.Id}}", name).startswith(active), "Unrequested HA replacement")
        check(stack.admin(HOME, path, {})["state"]["status"] == "connected", "Lost connection on restart")
    finally:
        if mode == "existing":
            docker("stop", "--time", "60", active, timeout=90)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-ha", action="store_true", help="Exercise new HA bundle and all three setup choices")
    args = parser.parse_args()
    endpoint = os.getenv("DOCKER_HOST") or docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    check(endpoint.startswith(("unix://", "npipe://")), "Only use a local Docker daemon")
    images = {"hub": os.environ["UPGRADE_TEST_HUB"], "cinema": os.environ["UPGRADE_TEST_CINEMA"],
              "updater": os.environ["UPGRADE_TEST_UPDATER"]}
    modes = ("bundled", "existing", "skip") if args.with_ha else (None, None)
    first = Stack(False)
    with tempfile.TemporaryDirectory() as directory:
        source = bundle(Path(directory) / "installer", images, first.project, modes[0])
        print("Local signed bundle and image import passed", flush=True)
    previous = None
    for index, mode in enumerate(modes):
        stack = Stack(False) if index else first
        print("Disposable offline project:", stack.project, flush=True)
        try:
            launch(stack, source.replace(first.project, stack.project), mode)
            previous = claim(stack, previous=previous)
            if mode:
                check_mode(stack, mode)
                print("HA installation mode passed:", mode, flush=True)
            print("First setup, IP change, restart, re-login and room data passed", flush=True)
        finally:
            stack.cleanup()


if __name__ == "__main__":
    main()
