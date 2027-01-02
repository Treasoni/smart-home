"""Local Docker lifecycle for the optional, separately owned Home Assistant."""

import argparse
import base64
import os
from pathlib import Path
import time
from uuid import uuid4

from . import channel, engine, install, manager
from .engine import require

REPOSITORY = "ghcr.io/home-assistant/home-assistant"
DEFAULT_DIGEST = "sha256:c3df3045f5b54ba0d889fe0f584284fb0c0feb249e2cfd93c1908e831d6cbfea"
ROLE = "ha"
SETUP_PORT = "8123"

# The installer owns only these volumes. No copying into a running HA or
# inspecting, stopping or migrating any instance chosen via "existing".
COPY = """
from pathlib import Path
import shutil
src, dst = Path('/source'), Path('/target')
if any(dst.iterdir()): raise RuntimeError()
shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True)
"""
PORT_FREE = """
import socket
with socket.socket() as port:
    port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    port.bind(('0.0.0.0', 8123))
"""
CLAIMED = """
import json
from pathlib import Path
root = Path('/config/.storage')
def read(key):
    return json.loads((root/key).read_bytes())['data']
if 'user' not in read('onboarding')['done']: raise RuntimeError()
if not any(u.get('is_owner') and u.get('is_active') and not u.get('system_generated')
           for u in read('auth')['users']): raise RuntimeError()
"""
READY = """
from http.client import HTTPConnection
from pathlib import Path
# In host networking mode another HA could already answer on this port.
# Require an actual listener in this container's private PID namespace.
sockets = set()
for table in (Path('/proc/net/tcp'), Path('/proc/net/tcp6')):
    if not table.exists(): continue
    for line in table.read_text().splitlines()[1:]:
        fields = line.split()
        if fields[3] == '0A' and int(fields[1].split(':')[-1], 16) == 8123:
            sockets.add('socket:[' + fields[9] + ']')
for descriptor in Path('/proc').glob('[0-9]*/fd/*'):
    try:
        if str(descriptor.readlink()) in sockets: break
    except OSError:
        continue
else: raise RuntimeError()

client = HTTPConnection('127.0.0.1', 8123, timeout=2)
client.request('GET', '/api/')
if client.getresponse().status != 401: raise RuntimeError()
"""


def _version(item):
    engine._check_platform(item)
    labels = item["Config"].get("Labels") or {}
    require(labels.get("io.hass.type") == "core" and channel.DIGEST.fullmatch(item["Id"])
            and labels.get("org.opencontainers.image.source") == "https://github.com/home-assistant/core")
    return channel.version_tuple("v" + labels["io.hass.version"])


def staged_image(digest):
    require(channel.DIGEST.fullmatch(digest))
    ref = REPOSITORY + "@" + digest
    item = engine.inspect("image", ref)
    require(ref in (item.get("RepoDigests") or ()))
    _version(item)
    return item["Id"]


def selected_mode(offline):
    mode = os.environ.get("HOME_HA_MODE")
    if mode is None:
        return None  # Legacy four-image bootstrap.
    require(offline and mode in install.HA_MODES)
    if mode == "bundled":
        image = offline["ids"]["ha"]
        require(channel.DIGEST.fullmatch(image))
        item = engine.inspect("image", image)
        require(item["Id"] == image)
        _version(item)
    return mode


class ManagedHA:
    def __init__(self, host, path):
        require(host.ha_mode == "bundled")
        self.host = host
        self.path = path
        self.name = host.project + "-ha"
        self.private = self.name + "-setup"
        self.image = host.offline["ids"]["ha"]
        self.labels = ["--label", engine.OWNER + "=" + host.owner, "--label", engine.ROLE + "=" + ROLE]

    def _volume(self, name, container=None):
        self.host._volume(name, ROLE)
        users = engine.docker("ps", "-aq", "--no-trunc", "--filter", "volume=" + name).split()
        require(set(users) <= ({container} if container else set()))

    def _empty(self):
        name = self.host.project + "_" + uuid4().hex + "_ha"
        self.host._create_volume(ROLE, name)
        self._volume(name)
        return name

    def _owned(self, item):
        labels = item.get("Labels") or {}
        return labels.get(engine.OWNER) == self.host.owner and labels.get(engine.ROLE) == ROLE

    def _network(self, active):
        if active["lan"]:
            return "host", []
        if self.private not in engine.docker("network", "ls", "--format", "{{.Name}}").split():
            engine.docker("network", "create", *self.labels, self.private)
        network = engine.inspect("network", self.private)
        require(self._owned(network) and network["Driver"] == "bridge")
        return self.private, ["--publish", "127.0.0.1:" + SETUP_PORT + ":8123"]

    def _container(self, active):
        item = self.host.container(ROLE)
        self._volume(active["volume"], item["Id"] if item else None)
        if not item:
            return None
        mounts = item["Mounts"]
        config = item["HostConfig"]
        network, publish = self._network(active)
        ports = {"8123/tcp": [{"HostIp": "127.0.0.1", "HostPort": SETUP_PORT}]} if publish else {}
        require(self._owned(item["Config"]) and item["Image"] == active["image"]
                and not config["Privileged"] and not config.get("PidMode") and config["NetworkMode"] == network
                and (config.get("PortBindings") or {}) == ports
                and "no-new-privileges:true" in (config.get("SecurityOpt") or [])
                and len(mounts) == 1 and mounts[0]["Type"] == "volume" and mounts[0]["RW"]
                and mounts[0]["Name"] == active["volume"] and mounts[0]["Destination"] == "/config")
        return item

    def _start(self, active):
        item = self._container(active)
        if not item:
            network, publish = self._network(active)
            engine.docker("create", "--name", self.name, "--pull=never", *self.labels, "--network", network,
                          *publish, "--security-opt", "no-new-privileges:true", "--stop-timeout", "60",
                          "--restart", "unless-stopped",
                          "--mount", "type=volume,source=" + active["volume"] + ",target=/config,volume-nocopy",
                          active["image"])
            item = self._container(active)
            require(item)
        if not item["State"]["Running"]:
            if active["lan"]:
                # Refuse an occupied port before exposing the managed instance.
                engine.docker("run", "--rm", "--pull=never", "--read-only", "--network", "host",
                              "--cap-drop=ALL", "--security-opt", "no-new-privileges:true",
                              "--entrypoint", "python", active["image"], "-B", "-c", PORT_FREE)
            engine.docker("start", item["Id"])
        return item["Id"]

    def _ready(self, active):
        # Listener only. A signed-in client must check the HA Core state
        # before treating a registry as complete or starting configuration.
        ident = self._start(active)
        deadline = time.monotonic() + 150
        while True:
            try:
                engine.docker("exec", ident, "python", "-c", READY, timeout=6)
                return ident
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(2)

    def _stop(self, active):
        item = self._container(active)
        if item:
            if item["State"]["Running"] or item["State"].get("Restarting"):
                engine.docker("stop", "--time", "60", item["Id"], timeout=80)
                result = engine.inspect("container", item["Id"])["State"]
                if result["ExitCode"] or result.get("OOMKilled"):
                    engine.docker("start", item["Id"])
                    raise RuntimeError("HA 未正常停止，未开始复制或切换数据卷")
            engine.docker("container", "rm", item["Id"])
        self._volume(active["volume"])

    def _copy(self, original):
        self._volume(original["volume"])
        destination = self._empty()
        engine.docker("run", "--rm", "--pull=never", "--read-only", "--network", "none",
                      "--security-opt", "no-new-privileges:true", "--entrypoint", "python",
                      "--mount", "type=volume,source=" + original["volume"] + ",target=/source,readonly",
                      "--mount", "type=volume,source=" + destination + ",target=/target,volume-nocopy",
                      original["image"], "-B", "-c", COPY, timeout=1800)
        return {**original, "volume": destination}

    def _read(self, action):
        if not self.path.exists():
            require(action == "start" and not self.host.container(ROLE))
            # A lost record never turns a previously used HA volume into fresh setup.
            require(not engine.docker("volume", "ls", "-q", "--filter", "label=" + engine.OWNER + "="
                                      + self.host.owner, "--filter", "label=" + engine.ROLE + "=" + ROLE))
            active = dict(image=self.image, volume=self._empty(), lan=False)
            manager.save(self.path, dict(owner=self.host.owner, active=active, backup=None))
        record = channel.parse(self.path.read_bytes())
        require(record["owner"] == self.host.owner)
        for entry in (record["active"], record["backup"], record.get("pending")):
            if entry:
                require(type(entry["lan"]) is bool and channel.DIGEST.fullmatch(entry["image"]))
                self.host._volume(entry["volume"], ROLE)
        return record

    def _activate(self, active):
        # No public onboarding on a fresh household. Only a trusted local
        # Docker operator can open the LAN listener, after HA's own owner exists.
        require(not active["lan"])
        engine.docker("exec", self._ready(active), "python", "-c", CLAIMED)
        return {**active, "lan": True}

    def run(self, action):
        record = self._read(action)
        active = record["active"]
        if record.get("pending"):
            # A power loss during validation keeps the old generation authoritative.
            self._stop(record.pop("pending"))
            manager.save(self.path, record)
            self._ready(active)
        if action == "status":
            item = self._container(active)
            return dict(running=bool(item and item["State"]["Running"]), lan=active["lan"],
                        backup=bool(record["backup"]), update=active["image"] != self.image)
        if action == "start":
            self._start(active)
            return
        require(action in {"activate", "backup", "rebuild", "update", "restore"})
        target = active
        if action == "activate":
            target = self._activate(active)
        if action == "restore":
            require(record["backup"] and record["backup"]["volume"] != active["volume"])
        if action == "update":
            require(_version(engine.inspect("image", self.image)) > _version(engine.inspect("image", active["image"])))

        self._stop(active)
        try:
            if action == "backup":
                backup = self._copy(active)
                self._ready(active)
                manager.save(self.path, {**record, "backup": backup})
                return
            if action == "update":
                target = {**self._copy(active), "image": self.image}
            if action == "restore":
                target = self._copy(record["backup"])
            manager.save(self.path, {**record, "pending": target})
            self._ready(target)
            backup = active if action in ("update", "restore") else record["backup"]
            manager.save(self.path, {**record, "active": target, "backup": backup})
        except Exception:
            if action != "backup":
                self._stop(target)
            manager.save(self.path, record)
            self._ready(active)
            raise


def operate(host, root, action):
    import fcntl

    require(host.ha_mode == "bundled")
    with (root / "ha.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return ManagedHA(host, root / "ha.json").run(action)


def main():
    parser = argparse.ArgumentParser(description="仅管理本套 Home 随装的 Home Assistant")
    parser.add_argument("action", choices=("status", "start", "activate", "backup", "rebuild", "restore", "update"))
    action = parser.parse_args().action
    root = Path("/state")
    os.umask(0o077)
    try:
        host = engine.Engine(os.environ["PROJECT"], os.environ["REPOSITORY"])
        initial = channel.verify(base64.b64decode(os.environ["INITIAL_RELEASE"], validate=True),
                                 os.environ["PUBLIC_KEY"], host.repository)
        host.offline = channel.verify_offline(os.environ["OFFLINE_BUNDLE"], initial, os.environ["PUBLIC_KEY"])
        host.ha_mode = selected_mode(host.offline)
        require(host.ha_mode == "bundled")
        host.controls()
        state = channel.parse((root / "installation.json").read_bytes())
        require(state["project"] == host.project and state.get("ha_mode") == "bundled"
                and state["active"] and state["phase"] not in manager.BUSY | {"attention"})
        host.bind(state["owner"])
        result = operate(host, root, action)
    except Exception:
        raise SystemExit("操作未完成。请检查安装方式、HA 首次设置、服务状态、端口及可用空间。保留原卷和备份。") from None
    print(manager.encode(result).decode() if result else "随装 HA 操作完成。")


if __name__ == "__main__":
    main()
