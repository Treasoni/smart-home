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

PORTS = {
    "hub": ["0.0.0.0:8443:8443"],
    "cinema": ["0.0.0.0:18621:8443", "0.0.0.0:18622:8444"],
    "libretv": [],
    "libretv-gateway": ["0.0.0.0:18623:8443"],
}
PRODUCTS = ("hub", "cinema")
LIBRETV = ("libretv", "libretv-gateway")
DATA = ("hub_data", "hub_tls", "cinema_data", "cinema_setup")
LIBRETV_DATA = "libretv_auth"
LIBRETV_AUTH = "/run/libretv-auth"
LIBRETV_IMAGE = "io.smart-home.libretv"
LIBRETV_REFERENCE = channel.LIBRETV_REFERENCE
GATEWAY_PATH = "/opt/libretv-gateway"
GATEWAY_ENTRYPOINT = "/usr/bin/tini"
GATEWAY_COMMAND = ["--", "/bin/sh", GATEWAY_PATH + "/start.sh"]
GATEWAY_HEALTH = "python " + GATEWAY_PATH + "/health.py"
LIBRETV_HEALTH = (
    """node -e "fetch('http://127.0.0.1:8080/api/status').then(r=>r.json()).then("""
    """s=>process.exit(s.passwordRequired===true&&s.verified===false?0:1)).catch(()=>process.exit(1))" """
).strip()
EXCLUSIVE = (*DATA, LIBRETV_DATA, "wall_bridge")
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


def environment(service, bundled=False):
    if service == "libretv":
        return {"COOKIE_SECURE": "true", "PASSWORD": "", "PROXY_SECRET": ""}
    if service == "libretv-gateway":
        return {}
    values = {"SMART_HOME_AUTO_LAN": "1", "SMART_HOME_COMBINED": "1", "SMART_HOME_BOX": "1",
              "SMART_HOME_UPDATES": "1", "EXPECTED_PRODUCT": "home" if service == "hub" else "wall"}
    if service == "cinema":
        values.update(CINEMA_LAN_PORT="18622", SMART_HOME_DB="/data/fnos.sqlite3",
                      CINEMA_SETUP="1", CINEMA_SETUP_DIR="/setup-data")
        if bundled:
            values.update(FNOS_LIBRETV_PORT="18623", FNOS_LIBRETV_PASSWORD_DIR=LIBRETV_AUTH)
    else:
        values["SMART_HOME_DB"] = "/data/smart-home.sqlite3"
    return values


def _data_roles(volumes):
    return (*DATA, LIBRETV_DATA) if LIBRETV_DATA in volumes else DATA


def _services(deployment):
    return (*PRODUCTS, *LIBRETV) if LIBRETV_DATA in deployment["volumes"] else PRODUCTS


def _check_platform(item):
    machine = docker("info", "--format", "{{.Architecture}}")
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(machine, machine)
    require(item["Os"] == "linux" and arch in {"amd64", "arm64"} and item["Architecture"] == arch)


def _libretv_reference(cinema_image):
    image = inspect("image", cinema_image)
    reference = (image["Config"].get("Labels") or {}).get(LIBRETV_IMAGE)
    require(reference is None or isinstance(reference, str) and LIBRETV_REFERENCE.fullmatch(reference))
    return reference


def _libretv_command():
    preload = Path(__file__).with_name("libretv-password.cjs")
    if not preload.exists():
        preload = preload.parent.parent / preload.name  # Development checkout
    return ["-e", preload.read_text(encoding="utf-8") + "\nrequire('./server.js');"]


def _companion_command(service):
    if service == "libretv":
        return "node", _libretv_command(), LIBRETV_HEALTH
    return GATEWAY_ENTRYPOINT, GATEWAY_COMMAND, GATEWAY_HEALTH


class Engine:
    def __init__(self, project, repository):
        validate_project(project)
        self.project, self.repository = project, repository
        self.offline = None
        self.ha_mode = None
        self.network = project + "-lan"
        self.libretv_network = project + "-libretv"

    def controls(self):
        # Inspect our *actual* mounts, including when a NAS changes the outer project name.
        item = inspect("container", os.environ["HOSTNAME"])
        if self.offline:
            require(item["Image"] == self.offline["ids"]["updater"])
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
        require(not {self.network, self.libretv_network}.intersection(
            docker("network", "ls", "--format", "{{.Name}}").split()))
        require(not any(self.container(s) for s in (*PRODUCTS, *LIBRETV)))

    def bind(self, owner):
        require(re.fullmatch("[0-9a-f]{32}", owner))
        self.owner = owner

    def volume_names(self, generation, bridge=None, wall_bridge=None, *, libretv=False):
        require(re.fullmatch("[0-9a-f]{32}", generation))
        prefix = self.project + "_" + generation + "_"
        roles = (*DATA, LIBRETV_DATA) if libretv else DATA
        volumes = {**{key: prefix + key for key in roles}, "hub_bridge": bridge or prefix + "hub_bridge"}
        if not bridge or wall_bridge:
            volumes["wall_bridge"] = wall_bridge or prefix + "wall_bridge"
        return volumes

    def _volume(self, name, key):
        require(re.fullmatch(self.project + "_[0-9a-f]{32}_" + key, name))
        entry = inspect("volume", name)
        labels = entry.get("Labels") or {}
        require(entry["Name"] == name and entry["Driver"] == "local" and not entry.get("Options")
                and labels.get(OWNER) == self.owner and labels.get(ROLE) == key)

    def provision(self, volumes, *, first):
        if first and self.network not in docker("network", "ls", "--format", "{{.Name}}").split():
            docker("network", "create", "--label", OWNER + "=" + self.owner, self.network)
        roles = _data_roles(volumes)
        for key in volumes if first else roles:
            self._create_volume(key, volumes[key])
        if LIBRETV_DATA in volumes:
            self._provision_libretv_network()
        self.validate(volumes)

    def _create_volume(self, role, name):
        require(re.fullmatch(self.project + "_[0-9a-f]{32}_" + role, name))
        docker("volume", "create", "--label", OWNER + "=" + self.owner, "--label", ROLE + "=" + role, name)
        self._volume(name, role)

    def _provision_libretv_network(self):
        if self.libretv_network not in docker("network", "ls", "--format", "{{.Name}}").split():
            docker("network", "create", "--label", OWNER + "=" + self.owner,
                   "--label", ROLE + "=libretv", self.libretv_network)
        self._validate_libretv_network()

    def _validate_libretv_network(self):
        entry = inspect("network", self.libretv_network)
        labels = entry.get("Labels") or {}
        require(entry["Name"] == self.libretv_network and entry["Driver"] == "bridge"
                and not entry.get("Internal") and not entry.get("Options")
                and labels.get(OWNER) == self.owner and labels.get(ROLE) == "libretv")
        return entry

    def provision_companion(self, target, old):
        original, volumes = old["volumes"], target["volumes"]
        if "wall_bridge" in volumes and "wall_bridge" not in original:
            expected = original["hub_bridge"].removesuffix("hub_bridge") + "wall_bridge"
            require(volumes["wall_bridge"] == expected)
            original = {**original, "wall_bridge": expected}
        if LIBRETV_DATA in original or LIBRETV_DATA not in volumes:
            require(original == volumes)
            return
        require({key: value for key, value in volumes.items() if key != LIBRETV_DATA} == original)
        self._provision_libretv_network()
        self._create_volume(LIBRETV_DATA, volumes[LIBRETV_DATA])
        self.validate(volumes)

    def validate(self, volumes):
        roles = _data_roles(volumes)
        require(set(volumes) in ({*roles, "hub_bridge"}, {*roles, "hub_bridge", "wall_bridge"}))
        require(len({volumes[key].removesuffix("_" + key) for key in roles}) == 1)
        if "wall_bridge" in volumes:
            require(volumes["wall_bridge"] == volumes["hub_bridge"].removesuffix("hub_bridge") + "wall_bridge")
        network = inspect("network", self.network)
        require(network["Labels"][OWNER] == self.owner and network["Driver"] == "bridge")
        if LIBRETV_DATA in volumes:
            self._validate_libretv_network()
        for key, name in volumes.items():
            self._volume(name, key)

    def resolve(self, service, digest, pull=True):
        require(channel.DIGEST.fullmatch(digest))
        pinned = self.offline and self.offline["sources"][service] == digest
        ref = self.offline["ids"][service] if pinned else self.repository + "@" + digest
        if pull and not pinned:
            docker("pull", "--quiet", ref, timeout=1800)
        item = inspect("image", ref)
        _check_platform(item)
        require(not pinned or item["Id"] == ref)
        labels = item["Config"].get("Labels") or {}
        require(labels.get(MANAGED) == service + "-v1" and channel.DIGEST.fullmatch(item["Id"]))
        if pinned and service == "hub":
            require(labels.get("io.smart-home.claim") == "v1")
        return item["Id"]

    def resolve_libretv(self, reference, pull=True):
        require(LIBRETV_REFERENCE.fullmatch(reference))
        pinned = self.offline and self.offline["libretv"] == reference
        ref = self.offline["ids"]["libretv"] if pinned else reference
        if pull and not pinned:
            docker("pull", "--quiet", ref, timeout=1800)
        image = inspect("image", ref)
        _check_platform(image)
        require(channel.DIGEST.fullmatch(image["Id"]))
        require(image["Id"] == ref if pinned else reference in (image.get("RepoDigests") or []))
        return image["Id"]

    def _ensure_wall_bridge(self, volumes):
        self.validate(volumes)
        name = volumes["hub_bridge"].removesuffix("hub_bridge") + "wall_bridge"
        if name not in docker("volume", "ls", "-q").split():
            self._create_volume("wall_bridge", name)
        self._volume(name, "wall_bridge")
        require(not docker("ps", "-q", "--filter", "volume=" + name))
        return {**volumes, "wall_bridge": name}

    def prepare(self, release, volumes, old=None):
        images = release["images"]
        if self.offline and old is None:
            require(self.offline["release"] == release["signature"] and self.offline["sources"] == images)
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
        reference = _libretv_reference(ids["cinema"])
        if self.offline and self.offline["sources"]["cinema"] == images["cinema"]:
            require(reference == self.offline["libretv"])
        if reference:
            previous = old and old["ids"].get("libretv")
            unchanged = previous and _libretv_reference(old["ids"]["cinema"]) == reference
            ids["libretv"] = self.resolve_libretv(reference, pull=not unchanged)
            ids["libretv-gateway"] = ids["cinema"]
            if unchanged:
                require(ids["libretv"] == previous)
            if LIBRETV_DATA not in volumes:
                volumes = {**volumes, LIBRETV_DATA: volumes["cinema_data"].removesuffix("cinema_data") + LIBRETV_DATA}
        else:
            require(LIBRETV_DATA not in volumes and not (old and "libretv" in old["ids"]))
        return {"release": release, "volumes": volumes, "ids": ids}

    def mounts(self, service, volumes):
        common = {"/run/upgrade-gate": (self.project + "_gate", False)}
        if service == "libretv":
            return {LIBRETV_AUTH: (volumes[LIBRETV_DATA], False)}
        if service == "libretv-gateway":
            return {**common, "/tls": (volumes["hub_tls"], False)}
        if "wall_bridge" in volumes:
            common["/run/wall-bridge"] = (volumes["wall_bridge"], service == "cinema")
        if service == "hub":
            return {**common, "/data": (volumes["hub_data"], True), "/tls": (volumes["hub_tls"], True),
                    "/run/bridge": (volumes["hub_bridge"], True), "/run/updater": (self.project + "_socket", False)}
        mounts = {**common, "/data": (volumes["cinema_data"], True), "/setup-data": (volumes["cinema_setup"], True),
                  "/certs": (volumes["hub_tls"], False), "/run/bridge": (volumes["hub_bridge"], False)}
        if LIBRETV_DATA in volumes:
            mounts[LIBRETV_AUTH] = (volumes[LIBRETV_DATA], True)
        return mounts

    def container(self, service):
        name = self.project + "-" + service
        ident = docker("container", "ls", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$")
        if not ident:
            return None
        item = inspect("container", ident)
        require(item["Name"] == "/" + name)
        return item

    def _environment(self, service, bundled):
        values = environment(service, bundled)
        if service == "hub" and self.ha_mode:
            values["SMART_HOME_HA_MODE"] = self.ha_mode
        return values

    def matches(self, item, service, deployment):
        if service not in deployment["ids"]:
            return False
        config = item["Config"]
        host = item["HostConfig"]
        mounts = {m["Destination"]: (m.get("Name"), m["RW"]) for m in item["Mounts"]}
        expected = self.mounts(service, deployment["volumes"])
        ports = {target + "/tcp": [{"HostIp": ip, "HostPort": port}]
                 for ip, port, target in (p.split(":") for p in PORTS[service])}
        network = self.libretv_network if service in LIBRETV else self.network
        bundled = LIBRETV_DATA in deployment["volumes"]
        labels = config.get("Labels") or {}
        matches = (labels.get(OWNER) == self.owner and labels.get(ROLE) == service
                and item["Image"] == deployment["ids"][service] and mounts == expected
                and len(mounts) == len(item["Mounts"]) and all(m["Type"] == "volume" for m in item["Mounts"])
                and host["NetworkMode"] == network and not host["Privileged"]
                and "no-new-privileges:true" in (host.get("SecurityOpt") or [])
                and (host.get("PortBindings") or {}) == ports
                and all(f"{k}={v}" in config["Env"] for k, v in self._environment(service, bundled).items()))
        if not matches or service not in LIBRETV:
            return matches
        entrypoint, command, health = _companion_command(service)
        networks = item.get("NetworkSettings", {}).get("Networks") or {}
        return (set(networks) == {network} and config.get("Entrypoint") == [entrypoint]
                and config.get("Cmd") == command
                and (config.get("Healthcheck") or {}).get("Test") == ["CMD-SHELL", health]
                and (service != "libretv" or (
                    config.get("User") == "100:101" and config.get("WorkingDir") == "/app"
                    and host.get("GroupAdd") == ["10001"] and host.get("CapDrop") == ["ALL"]
                    and "libretv" in (networks[network].get("Aliases") or []))))

    def _create(self, service, deployment):
        network = self.libretv_network if service in LIBRETV else self.network
        args = ["create", "--pull=never", "--name", self.project + "-" + service,
                "--label", OWNER + "=" + self.owner, "--label", ROLE + "=" + service,
                "--network", network, "--security-opt", "no-new-privileges:true",
                "--restart", "on-failure:5"]
        command = []
        if service == "libretv":
            args.extend(["--network-alias", "libretv", "--user", "100:101", "--workdir", "/app",
                         "--group-add", "10001", "--cap-drop", "ALL"])
        if service in LIBRETV:
            entrypoint, command, health = _companion_command(service)
            args.extend(["--entrypoint", entrypoint, "--health-cmd", health, "--health-interval", "5s",
                         "--health-timeout", "4s", "--health-start-period", "5s", "--health-retries", "8"])
        for port in PORTS[service]:
            args.extend(["--publish", port])
        bundled = LIBRETV_DATA in deployment["volumes"]
        for key, value in self._environment(service, bundled).items():
            args.extend(["--env", key + "=" + value])
        for target, (name, writable) in self.mounts(service, deployment["volumes"]).items():
            mount = f"type=volume,source={name},target={target}" + ("" if writable else ",readonly")
            args.extend(["--mount", mount + (",volume-nocopy" if target == LIBRETV_AUTH else "")])
        docker(*args, deployment["ids"][service], *command)
        item = self.container(service)
        require(self.matches(item, service, deployment))
        return item

    def boot(self, deployment, *allowed):
        self.validate(deployment["volumes"])
        services = _services(deployment)
        require(set(deployment["ids"]) == set(services))
        items = self.exclusive(deployment, *allowed, check_network=False)
        self._exclusive_libretv_network(items, required=LIBRETV_DATA in deployment["volumes"])
        for service, item in items.items():
            if item and service not in services:
                require(not item["State"]["Running"] and not item["State"].get("Restarting"))
                docker("container", "rm", item["Id"])
        for service in services:
            item = items[service]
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
        items = self.exclusive(deployment)
        services = _services(deployment)
        require(set(deployment["ids"]) == set(services))
        if LIBRETV_DATA in deployment["volumes"]:
            ids = deployment["ids"]
            require(ids["libretv-gateway"] == ids["cinema"])
            reference = _libretv_reference(ids["cinema"])
            require(reference and self.resolve_libretv(reference, pull=False) == ids["libretv"])
        for service in services:
            item = items[service]
            require(item and self.matches(item, service, deployment) and healthy(item))
            ident = deployment["ids"][service]
            require(channel.DIGEST.fullmatch(ident) and inspect("image", ident)["Id"] == ident)

    def space(self, deployment, directory: Path):
        # Data live on the local Docker store alongside the state volume. Allow
        # for both the archive and separate recovery volumes after downloading.
        used = 0
        cinema_roots = ["/data", "/setup-data"]
        if LIBRETV_DATA in deployment["volumes"]:
            cinema_roots.append(LIBRETV_AUTH)
        for service, roots in (("hub", ["/data", "/tls"]), ("cinema", cinema_roots)):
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

    def _exclusive_libretv_network(self, items, *, required=False):
        companion_ids = {items[s]["Id"] for s in LIBRETV if items[s]}
        if required or companion_ids:
            attached = self._validate_libretv_network().get("Containers") or {}
            require(set(attached) <= companion_ids)

    def exclusive(self, *allowed, check_network=True):
        items = {s: self.container(s) for s in reversed((*PRODUCTS, *LIBRETV))}
        for service, item in items.items():
            if item:
                require(any(self.matches(item, service, d) for d in allowed))
        if check_network:
            self._exclusive_libretv_network(items)
        ids = {item["Id"] for item in items.values() if item}
        for name in {d["volumes"][key] for d in allowed for key in EXCLUSIVE if key in d["volumes"]}:
            users = docker("ps", "-q", "--no-trunc", "--filter", "volume=" + name)
            require(set(users.split()) <= ids)
        return items

    def stop(self, *allowed):
        # A failing companion can be between Docker network attachment and
        # restart. Quiesce the verified containers before checking endpoints.
        items = self.exclusive(*allowed, check_network=False)
        for item in items.values():
            if item and (item["State"]["Running"] or item["State"]["Restarting"]):
                docker("stop", "--time", "40", item["Id"], timeout=60)
        self._exclusive_libretv_network(items)
        for name in {d["volumes"][key] for d in allowed for key in EXCLUSIVE if key in d["volumes"]}:
            require(not docker("ps", "-q", "--filter", "volume=" + name))
