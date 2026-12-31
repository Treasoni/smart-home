"""Only fixed, local Docker operations. No Compose files or commands from clients."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from . import channel
from .install import validate_project

PORTS = {"hub": ["0.0.0.0:8443:8443"], "cinema": ["0.0.0.0:18621:8443", "0.0.0.0:18622:8444"]}
PRODUCTS = ("hub", "cinema")
DATA = ("hub_data", "hub_tls", "cinema_data", "cinema_setup")
EXCLUSIVE = (*DATA, "wall_bridge")
OWNER = "io.smart-home.owner"
ROLE = "io.smart-home.role"
MANAGED = "io.smart-home.managed"
WALL_BRIDGE = "io.smart-home.wall-bridge"


def require(ok):
    if not ok:
        raise RuntimeError("部署记录与本机资源不一致")


def docker(*args, timeout=45):
    try:
        result = subprocess.run(["docker", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, timeout=timeout, check=True)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("本机 Docker 操作失败") from None


def inspect(kind, name):
    return json.loads(docker(kind, "inspect", name))[0]


def healthy(item):
    return item["State"]["Running"] and item["State"].get("Health", {}).get("Status") == "healthy"


def environment(service):
    values = {"SMART_HOME_AUTO_LAN": "1", "SMART_HOME_COMBINED": "1", "SMART_HOME_BOX": "1",
              "SMART_HOME_UPDATES": "1", "EXPECTED_PRODUCT": "home" if service == "hub" else "wall"}
    if service == "cinema":
        values.update(CINEMA_LAN_PORT="18622", SMART_HOME_DB="/data/fnos.sqlite3",
                      CINEMA_SETUP="1", CINEMA_SETUP_DIR="/setup-data")
    else:
        values["SMART_HOME_DB"] = "/data/smart-home.sqlite3"
    return values


class Engine:
    def __init__(self, project, repository):
        validate_project(project)
        self.project, self.repository = project, repository
        self.network = project + "-lan"

    def controls(self):
        # Inspect our *actual* mounts, including when a NAS changes the outer project name.
        item = inspect("container", os.environ["HOSTNAME"])
        mounts = {m["Destination"]: m for m in item["Mounts"]}
        for role in ("state", "gate", "socket"):
            mount = mounts["/" + role]
            require(mount["Type"] == "volume" and mount["Name"] == self.project + "_" + role and mount["RW"])
            volume = inspect("volume", mount["Name"])
            require(volume["Driver"] == "local" and not volume.get("Options"))
        require(docker("info", "--format", "{{.OSType}}") == "linux")

    def fresh(self):
        # A lost state volume must never turn an existing installation into a new home.
        names = docker("volume", "ls", "-q").split()
        require(not any(n.startswith(self.project + "_") and n not in {
            self.project + "_" + key for key in ("state", "gate", "socket")
        } for n in names))
        require(self.network not in docker("network", "ls", "--format", "{{.Name}}").split())
        require(not any(self.container(s) for s in PRODUCTS))

    def bind(self, owner):
        require(re.fullmatch("[0-9a-f]{32}", owner))
        self.owner = owner

    def volume_names(self, generation, bridge=None, wall_bridge=None):
        require(re.fullmatch("[0-9a-f]{32}", generation))
        prefix = self.project + "_" + generation + "_"
        volumes = {**{key: prefix + key for key in DATA}, "hub_bridge": bridge or prefix + "hub_bridge"}
        if not bridge or wall_bridge:
            volumes["wall_bridge"] = wall_bridge or prefix + "wall_bridge"
        return volumes

    def _volume(self, name, key):
        require(re.fullmatch(self.project + "_[0-9a-f]{32}_" + key, name))
        entry = inspect("volume", name)
        labels = entry.get("Labels") or {}
        require(entry["Name"] == name and entry["Driver"] == "local" and not entry.get("Options")
                and labels.get(OWNER) == self.owner and labels.get(ROLE) == key)

    def _create_volume(self, name, key):
        docker("volume", "create", "--label", OWNER + "=" + self.owner, "--label", ROLE + "=" + key, name)

    def provision(self, volumes, *, first):
        if first and self.network not in docker("network", "ls", "--format", "{{.Name}}").split():
            docker("network", "create", "--label", OWNER + "=" + self.owner, self.network)
        for key in volumes if first else DATA:
            self._create_volume(volumes[key], key)
        self.validate(volumes)

    def validate(self, volumes):
        require(set(volumes) in ({*DATA, "hub_bridge"}, {*DATA, "hub_bridge", "wall_bridge"}))
        require(len({volumes[key].removesuffix("_" + key) for key in DATA}) == 1)
        if "wall_bridge" in volumes:
            require(volumes["wall_bridge"] == volumes["hub_bridge"].removesuffix("hub_bridge") + "wall_bridge")
        network = inspect("network", self.network)
        require(network["Labels"][OWNER] == self.owner and network["Driver"] == "bridge")
        for key, name in volumes.items():
            self._volume(name, key)

    def resolve(self, service, digest, pull=True):
        require(channel.DIGEST.fullmatch(digest))
        ref = self.repository + "@" + digest
        if pull:
            docker("pull", "--quiet", ref, timeout=1800)
        item = inspect("image", ref)
        machine = docker("info", "--format", "{{.Architecture}}")
        arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(machine, machine)
        require(item["Os"] == "linux" and arch in {"amd64", "arm64"} and item["Architecture"] == arch)
        require(item["Config"]["Labels"][MANAGED] == service + "-v1" and channel.DIGEST.fullmatch(item["Id"]))
        return item["Id"]

    def _ensure_wall_bridge(self, volumes):
        self.validate(volumes)
        name = volumes["hub_bridge"].removesuffix("hub_bridge") + "wall_bridge"
        if name not in docker("volume", "ls", "-q").split():
            self._create_volume(name, "wall_bridge")
        self._volume(name, "wall_bridge")
        require(not docker("ps", "-q", "--filter", "volume=" + name))
        return {**volumes, "wall_bridge": name}

    def prepare(self, release, volumes, old=None):
        images = release["images"]
        ids = {}
        for s in PRODUCTS:
            changed = not old or old["release"]["images"][s] != images[s]
            ids[s] = self.resolve(s, images[s], pull=changed)
            if not changed:
                require(ids[s] == old["ids"][s])
        # Leave the committed/rollback layout untouched. Only the new target
        # mounts this socket volume, which can be reused after a failed attempt.
        if old is not None and "wall_bridge" not in volumes and all(
            inspect("image", ids[s])["Config"]["Labels"].get(WALL_BRIDGE) == "1" for s in PRODUCTS
        ):
            volumes = self._ensure_wall_bridge(volumes)
        return {"release": release, "volumes": volumes, "ids": ids}

    def mounts(self, service, volumes):
        common = {"/run/upgrade-gate": (self.project + "_gate", False)}
        if "wall_bridge" in volumes:
            common["/run/wall-bridge"] = (volumes["wall_bridge"], service == "cinema")
        if service == "hub":
            return {**common, "/data": (volumes["hub_data"], True), "/tls": (volumes["hub_tls"], True),
                    "/run/bridge": (volumes["hub_bridge"], True), "/run/updater": (self.project + "_socket", False)}
        return {**common, "/data": (volumes["cinema_data"], True), "/setup-data": (volumes["cinema_setup"], True),
                "/certs": (volumes["hub_tls"], False), "/run/bridge": (volumes["hub_bridge"], False)}

    def container(self, service):
        name = self.project + "-" + service
        ident = docker("container", "ls", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$")
        if not ident:
            return None
        item = inspect("container", ident)
        require(item["Name"] == "/" + name)
        return item

    def matches(self, item, service, deployment):
        config = item["Config"]
        host = item["HostConfig"]
        mounts = {m["Destination"]: (m.get("Name"), m["RW"]) for m in item["Mounts"]}
        expected = self.mounts(service, deployment["volumes"])
        ports = {target + "/tcp": [{"HostIp": ip, "HostPort": port}]
                 for ip, port, target in (p.split(":") for p in PORTS[service])}
        return (config["Labels"].get(OWNER) == self.owner and config["Labels"].get(ROLE) == service
                and item["Image"] == deployment["ids"][service] and mounts == expected
                and len(mounts) == len(item["Mounts"]) and all(m["Type"] == "volume" for m in item["Mounts"])
                and host["NetworkMode"] == self.network and not host["Privileged"]
                and "no-new-privileges:true" in (host.get("SecurityOpt") or [])
                and host.get("PortBindings") == ports
                and all(f"{k}={v}" in config["Env"] for k, v in environment(service).items()))

    def _create(self, service, deployment):
        args = ["create", "--pull=never", "--name", self.project + "-" + service,
                "--label", OWNER + "=" + self.owner, "--label", ROLE + "=" + service,
                "--network", self.network, "--security-opt", "no-new-privileges:true",
                "--restart", "on-failure:5"]
        for port in PORTS[service]:
            args.extend(["--publish", port])
        for key, value in environment(service).items():
            args.extend(["--env", key + "=" + value])
        for target, (name, writable) in self.mounts(service, deployment["volumes"]).items():
            args.extend(["--mount", f"type=volume,source={name},target={target}" + ("" if writable else ",readonly")])
        docker(*args, deployment["ids"][service])
        item = self.container(service)
        require(self.matches(item, service, deployment))
        return item

    def boot(self, deployment, *allowed):
        self.validate(deployment["volumes"])
        self.exclusive(deployment, *allowed)
        for service in PRODUCTS:
            item = self.container(service)
            if item and not self.matches(item, service, deployment):
                require(not item["State"]["Running"] and any(self.matches(item, service, d) for d in allowed))
                docker("container", "rm", item["Id"])
                item = None
            if not item:
                item = self._create(service, deployment)
            if not item["State"]["Running"]:
                docker("start", item["Id"])
                item = inspect("container", item["Id"])
            deadline = time.monotonic() + 120
            while not healthy(item):
                if time.monotonic() >= deadline or item["State"].get("Health", {}).get("Status") == "unhealthy":
                    raise RuntimeError("产品启动检查失败")
                time.sleep(1)
                item = inspect("container", item["Id"])
        self.audit(deployment)

    def audit(self, deployment):
        self.validate(deployment["volumes"])
        self.exclusive(deployment)
        for service in PRODUCTS:
            item = self.container(service)
            require(item and self.matches(item, service, deployment) and healthy(item))
            ident = deployment["ids"][service]
            require(channel.DIGEST.fullmatch(ident) and inspect("image", ident)["Id"] == ident)

    def space(self, deployment, directory: Path):
        # Data live on the local Docker store alongside the state volume. Allow
        # for both the archive and separate recovery volumes after downloading.
        used = 0
        for service, roots in (("hub", ["/data", "/tls"]), ("cinema", ["/data", "/setup-data"])):
            item = self.container(service)
            require(self.matches(item, service, deployment))
            if service == "hub":
                # Avoid a scheduled 14-day TLS rotation between snapshot and verification.
                docker("exec", item["Id"], "python", "-c",
                       "from cryptography import x509; from datetime import datetime,timezone,timedelta; "
                       "cert=x509.load_pem_x509_certificate(open('/tls/server.crt','rb').read()); "
                       "raise SystemExit(cert.not_valid_after_utc <= datetime.now(timezone.utc)+timedelta(days=14,minutes=30))")
            usage = docker("exec", item["Id"], "du", "-sb", *roots, timeout=180)
            used += sum(int(line.split()[0]) for line in usage.splitlines())
        require(shutil.disk_usage(directory).free >= 3 * used + 256 * 1024 * 1024)

    def exclusive(self, *allowed):
        items = {s: self.container(s) for s in reversed(PRODUCTS)}
        for service, item in items.items():
            if item:
                require(any(self.matches(item, service, d) for d in allowed))
        ids = {item["Id"] for item in items.values() if item}
        for name in {d["volumes"][key] for d in allowed for key in EXCLUSIVE if key in d["volumes"]}:
            users = docker("ps", "-q", "--no-trunc", "--filter", "volume=" + name)
            require(set(users.split()) <= ids)
        return items

    def stop(self, *allowed):
        items = self.exclusive(*allowed)
        for item in items.values():
            if item and (item["State"]["Running"] or item["State"]["Restarting"]):
                docker("stop", "--time", "40", item["Id"], timeout=60)
        for name in {d["volumes"][key] for d in allowed for key in EXCLUSIVE if key in d["volumes"]}:
            require(not docker("ps", "-q", "--filter", "volume=" + name))
