"""Build/load a test bundle, then claim two fresh managed homes using only local images."""

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from upgrade_smoke import HOME, UPDATES, Client, Stack, channel, check, credentials, docker, image_id, smoke_environment
from deploy import pack_offline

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


def bundle(output, images, project):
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
                           repository=repository, project=project)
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


def launch(stack, source):
    config = json.loads(stack.compose("config", "--format", "json", source=source))
    check(config["name"] == stack.project and set(config["services"]) == {"updater"}, "Unsafe test project")
    updater = config["services"]["updater"]
    check(updater["pull_policy"] == "never" and updater["environment"]["OFFLINE_BUNDLE"], "Expected offline mode")
    updater.pop("networks", None)
    updater.update(network_mode="none", entrypoint=["python", "-c"], command=[ISOLATE])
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
    check(other(HOME, "/api/rooms") == [room], "Lost room on restart")
    check(other(HOME, UPDATES)["checkedAt"] is None, "Unexpected update check after restart")
    return device, code


def main():
    endpoint = os.getenv("DOCKER_HOST") or docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    check(endpoint.startswith(("unix://", "npipe://")), "Only use a local Docker daemon")
    images = {"hub": os.environ["UPGRADE_TEST_HUB"], "cinema": os.environ["UPGRADE_TEST_CINEMA"],
              "updater": os.environ["UPGRADE_TEST_UPDATER"]}
    first, second = Stack(False), Stack(False)
    with tempfile.TemporaryDirectory() as directory:
        source = bundle(Path(directory) / "installer", images, first.project)
        print("Local signed bundle and image import passed", flush=True)
    previous = None
    for stack in (first, second):
        print("Disposable offline project:", stack.project, flush=True)
        try:
            launch(stack, source.replace(first.project, stack.project))
            previous = claim(stack, previous=previous)
            print("First setup, IP change, restart, re-login and room data passed", flush=True)
        finally:
            stack.cleanup()


if __name__ == "__main__":
    main()
