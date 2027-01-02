"""Exercise private HA setup, cold copies, rebuild and restore on a disposable project."""

import asyncio
import json
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch
from uuid import uuid4

from ha_compatibility import Household, bundled_ha, check, engine, local_docker


async def areas(house):
    return {area["name"] for area in await house.command("config/area_registry/list")}


def exercise(host, directory):
    def run(action):
        return bundled_ha.operate(host, directory, action)

    run("start")
    check(run("status") == dict(running=True, backup=False, lan=False, update=False), "Bad initial HA state")
    household = Household(host.container("ha")["Id"])
    try:
        run("activate")
    except RuntimeError:
        pass
    else:
        raise AssertionError("LAN activation before HA owner setup")
    check(not run("status")["lan"], "Unclaimed instance exposed")
    household.setup()
    asyncio.run(household.wait_for("config"))
    asyncio.run(household.command("config/area_registry/create", name="Before backup"))
    check("Before backup" in asyncio.run(areas(household)), "Owner setup failed")
    print("Private setup and owner checks passed", flush=True)
    managed = bundled_ha.ManagedHA(host, directory / "ha.json")
    active = json.loads(managed.path.read_bytes())["active"]
    # Validate the activation precondition, never actually enable host networking.
    check(managed._activate(active)["lan"], "Owner not recognized")
    run("backup")
    check(run("status")["backup"], "No retained backup")
    # The HTTP listener precedes HA startup. A write while NOT_RUNNING can
    # be accepted but never flushed if a second shutdown follows immediately.
    asyncio.run(household.wait_for("config"))
    check("Before backup" in asyncio.run(areas(household)), "Missing original area after backup")
    asyncio.run(household.command("config/area_registry/create", name="After backup"))
    run("rebuild")
    asyncio.run(household.wait_for("config"))
    check("After backup" in asyncio.run(areas(household)), "Lost active configuration on rebuild")
    print("Cold backup and same-volume rebuild passed", flush=True)
    run("restore")
    asyncio.run(household.wait_for("config"))
    names = asyncio.run(areas(household))
    check("Before backup" in names and "After backup" not in names, "Failed to restore known configuration")
    restored = json.loads(managed.path.read_bytes())
    check(restored["active"]["volume"] != active["volume"] and restored["backup"] == active,
          "Restore must use a different generation and preserve the original")
    print("Restore into a fresh volume with original credentials and untouched prior volume passed", flush=True)


def main():
    local_docker()
    project = "home-ha-" + uuid4().hex[:20]
    host = engine.Engine(project, "docker.io/test/home")
    host.bind(uuid4().hex)
    host.ha_mode = "bundled"
    host.offline = {"ids": {"ha": bundled_ha.staged_image(bundled_ha.DEFAULT_DIGEST)}}
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    with tempfile.TemporaryDirectory() as directory, patch.object(bundled_ha, "SETUP_PORT", port):
        try:
            exercise(host, Path(directory))
        finally:
            # Only resources of this invocation; no prune or lookup by image.
            item = host.container("ha")
            if item and (item["Config"].get("Labels") or {}).get(engine.OWNER) == host.owner:
                engine.docker("container", "rm", "-f", item["Id"])
            names = engine.docker("volume", "ls", "-q", "--filter", "label=" + engine.OWNER + "=" + host.owner)
            for name in names.splitlines():
                host._volume(name, "ha")
                engine.docker("volume", "rm", name)
            private = project + "-ha-setup"
            if private in engine.docker("network", "ls", "--format", "{{.Name}}").split():
                check(engine.inspect("network", private)["Labels"][engine.OWNER] == host.owner, "Foreign network")
                engine.docker("network", "rm", private)


if __name__ == "__main__":
    main()
