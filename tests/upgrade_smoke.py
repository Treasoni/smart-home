"""Exercise installation, upgrade and automatic recovery with three prebuilt local images.

Run from the repository root with apps/api/.venv/bin/python tests/upgrade_smoke.py.
The only simulated boundaries are the signed release feed and registry image resolution.
"""

import argparse
from pathlib import Path
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from box_smoke import ADMIN, CLAIM, CONFIG, HOME, WATCH, Client
from compose_smoke import check, credentials, smoke_environment

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.updater import channel, install

BASE = {"hub": "smart-home:tdist18-local", "cinema": "smart-cinema:tdist18-local"}
UPDATER = "smart-home-updater:tdist18-local"
UPDATES = "/api/updates"
PORTS = {"hub": {8443: HOME}, "cinema": {8443: ADMIN, 8444: WATCH}}

# Passed via Compose only to this disposable instance. No test options in the
# production daemon, no private key in Docker, no host mounts for fixture code.
FIXTURE = """
from pathlib import Path
from deploy.updater import channel, engine

def fetch(repository, public_key):
    marker = Path('/state/release-number')
    index = int(marker.read_text()) if marker.is_file() else 0
    return channel.verify(releases[index], public_key, repository)

def resolve(self, service, digest, pull=True):
    image = images[service][digest]
    item = engine.inspect('image', image)
    engine.require(item['Id'] == image and item['Config']['Labels'][engine.MANAGED] == service + '-v1')
    return image

channel.fetch = fetch
engine.Engine.resolve = resolve
engine.PORTS = {'hub': ['127.0.0.1::8443'], 'cinema': ['127.0.0.1::8443', '127.0.0.1::8444']}
from deploy.updater import service
service.main()
"""


def docker(*args, source=None, timeout=45):
    return subprocess.run(
        ["docker", *args], input=source, stdout=subprocess.PIPE, text=True,
        check=True, timeout=timeout, env=smoke_environment(),
    ).stdout.strip()


def image_id(tag):
    identifier = docker("image", "inspect", "--format", "{{.Id}}", tag)
    check(channel.DIGEST.fullmatch(identifier), "Missing local image " + tag)
    return identifier


def fixtures(ids):
    """Create a one-use channel. Simulate an independent index digest per local image."""
    key = Ed25519PrivateKey.generate()
    images = {s: {} for s in BASE}
    releases = {}
    for i, pair in ids.items():
        digests = {s: channel.digest(identifier.encode()) for s, identifier in pair.items()}
        for s, digest in digests.items():
            images[s][digest] = pair[s]
        releases[i] = channel.sign({
            "schema": channel.ARTIFACT, "repository": install.REPOSITORY, "version": f"v1.{i}.0",
            "min_version": "v1.0.0", "notes": "隔离演练", "images": digests,
        }, key)
    code = f"images = {images!r}\nreleases = {releases!r}\n" + FIXTURE
    return channel.public_key(key), releases[0], code


class Stack:
    host = "192.168.1.100"  # HTTP authority only, every TCP connection uses 127.0.0.1.
    mode = "upgrade"
    certificate = None
    config = None

    def __init__(self, browser):
        self.browser = browser
        self.project = "upgrade-test-" + secrets.token_hex(12)
        self.tags = []
        self.admin = Client(self)
        self.active = 0
        self.cinema = None

    def compose(self, *args, source=None):
        return docker("compose", "-p", self.project, "-f", "-", *args,
                      source=source or self.config, timeout=300)

    def candidate(self, service, version, broken=False):
        tag = f"{self.project}:{service}-{version}"
        dockerfile = f"FROM {BASE[service]}\nLABEL smoke={self.project}-{version}\n"
        if broken:
            dockerfile += 'HEALTHCHECK --interval=1s --timeout=2s --start-period=1s --retries=1 CMD ["false"]\n'
        docker("build", "--pull=false", "--network=none", "--quiet", "-t", tag, "-",
               source=dockerfile, timeout=180)
        self.tags.append(tag)
        return image_id(tag)

    def prepare(self):
        local = {service: image_id(tag) for service, tag in BASE.items()}
        updater_id = image_id(UPDATER)
        good = {**local, "hub": self.candidate("hub", 1)}
        bad = {**good, "cinema": self.candidate("cinema", 2, broken=True)}
        both = {service: self.candidate(service, 4) for service in BASE}
        cinema = {**both, "cinema": self.candidate("cinema", 5)}
        self.pairs = {0: local, 1: good, 2: bad, 4: both, 5: cinema}
        public_key, initial, code = fixtures(self.pairs)
        source = install.render(initial, public_key, updater_id, project=self.project)
        cfg = json.loads(self.compose("config", "--format", "json", source=source))
        check(cfg["name"] == self.project and set(cfg["services"]) == {"updater"}, "Unexpected bootstrap")
        for group in ("networks", "volumes"):
            for name, item in cfg[group].items():
                check(item["name"] == self.project + "_" + name and not item.get("external"), "Shared resource")
        updater = cfg["services"]["updater"]
        updater.update(image=UPDATER, entrypoint=["python", "-c"], command=[code])
        self.config = json.dumps(cfg)

    def start(self, *, recreate=False):
        options = ["--force-recreate"] if recreate else []
        self.compose("up", "-d", "--pull", "never", "--no-build", "--wait", "--wait-timeout", "270", *options)
        self.updater = self.compose("ps", "-q", "updater")
        check(re.fullmatch("[0-9a-f]{12,64}", self.updater), "Updater did not start")
        self.connect()

    def connect(self):
        """Rediscover random ports after a replacement, keeping the original trust anchor."""
        pem = docker("exec", self.project + "-hub", "cat", "/tls/server.crt")
        check(not self.certificate or pem == self.certificate, "Certificate changed across upgrade")
        self.certificate = pem
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=pem)
        context.check_hostname = False
        self.routes = {}
        for service, ports in PORTS.items():
            name = self.project + "-" + service
            bindings = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Ports}}", name))
            for target, port in ports.items():
                endpoints = bindings[str(target) + "/tcp"]
                check(len(endpoints) == 1 and endpoints[0]["HostIp"] == "127.0.0.1", "Non-loopback port")
                self.routes[port] = (("127.0.0.1", int(endpoints[0]["HostPort"])), context)

    def identity(self):
        return {s: docker("inspect", "--format", "{{.Image}}", self.project + "-" + s) for s in BASE}

    def containers(self):
        return {s: docker("inspect", "--format", "{{.Id}}", self.project + "-" + s) for s in BASE}

    def journal(self):
        # Do not return the full installation record, keys, signed manifests or a database dump.
        return json.loads(docker("exec", self.updater, "python", "-c", """
import json, pathlib
record = json.loads(pathlib.Path('/state/installation.json').read_bytes())
report = {k: record.get(k) for k in ('phase', 'taskId', 'backupBytes', 'downtime')}
report['volumes'] = record['active']['volumes']
report['open'] = pathlib.Path('/gate/ready').is_file()
print(json.dumps(report))
"""))

    def register(self):
        self.owner = credentials()
        self.admin(HOME, "/api/auth/setup", self.owner, 201)
        check(not self.admin(ADMIN, "/api/admin/session")["claimed"], "Expected unclaimed cinema")
        self.room = self.admin(HOME, "/api/rooms", {"name": "客厅", "kind": "living"}, 201)
        member = credentials()
        self.admin(HOME, "/api/users", member, 201)
        viewer = Client(self)
        viewer(HOME, "/api/auth/login", member)
        viewer(HOME, UPDATES, status=403)
        viewer(HOME, UPDATES + "/check", {}, 403)
        viewer(HOME, UPDATES + "/apply", {"version": "v1.1.0"}, 403)

    def verify(self):
        check(self.identity() == self.pairs[self.active], "Unexpected installed product images")
        check(self.admin(HOME, UPDATES)["current"] == f"v1.{self.active}.0", "Incorrect installed version")
        check(self.admin(HOME, "/api/rooms") == [self.room], "Room or existing login lost")
        fresh = Client(self)
        fresh(HOME, "/api/auth/login", self.owner)
        if self.cinema is None:
            check(not fresh(ADMIN, "/api/admin/session")["claimed"], "Upgrade claimed the cinema")
            self.cinema = {"password": secrets.token_urlsafe(24)}
            self.admin(ADMIN, CLAIM, self.cinema)
            check(self.admin(ADMIN, "/api/admin/session")["claimed"], "First cinema setup failed after upgrade")
            print("First cinema setup after hub upgrade passed", flush=True)
        fresh(ADMIN, "/api/admin/login", self.cinema)
        fresh(ADMIN, CONFIG)
        check(fresh(HOME, "/api/rooms") == [self.room], "New login cannot read original data")
        fresh(WATCH, "/cinema")

    def wait(self, predicate):
        deadline = time.monotonic() + 360
        phase = None
        while time.monotonic() < deadline:
            time.sleep(1)
            record = self.journal()
            check(record["phase"] != "attention", "Automatic recovery needs attention")
            if not record["open"]:
                if record["phase"] != phase:
                    phase = record["phase"]
                    print("Maintenance phase:", phase, flush=True)
                continue
            try:
                self.connect()
                status = self.admin(HOME, UPDATES)
            except (ConnectionError, TimeoutError, ssl.SSLEOFError, subprocess.CalledProcessError):
                continue  # Containers may be between the gate probe and the actual request.
            except AssertionError as error:
                if str(error).endswith(("got 502", "got 503", "got 504")):
                    continue
                raise
            if phase != status["phase"]:
                phase = status["phase"]
                print("Update phase:", phase, flush=True)
            if predicate(status):
                return status
            check(phase not in ("failed", "attention"), "Update failed: " + status["message"])
        raise TimeoutError(f"Update did not reach the expected state, last phase {phase}")

    def interrupt(self):
        check(self.updater == self.compose("ps", "-q", "updater"), "Wrong disposable updater")
        docker("restart", "--time", "0", self.updater)

    def apply(self, index, products, expected="success", *, interrupt=False):
        version = f"v1.{index}.0"
        print(f"Testing v1.{self.active}.0 -> {version} ({', '.join(products)})", flush=True)
        before = self.journal()
        previous = self.containers()
        docker("exec", self.updater, "python", "-c",
               f"from pathlib import Path; Path('/state/release-number').write_text('{index}')")
        self.admin(HOME, UPDATES + "/check", {})
        offer = self.wait(lambda s: s["available"] and s["latest"] == version and s["phase"] != "checking")
        check(offer["changes"] == products, "Wrong product selection")
        if self.browser:
            payload = dict(project=self.project, host=self.host, certificate=self.certificate,
                           owner=self.owner, version=version, expected=expected, mobile=index < 4)
            job = json.loads(subprocess.check_output(
                ["node", Path(__file__).with_name("upgrade_browser.mjs")],
                input=json.dumps(payload), text=True, timeout=245, env=smoke_environment()))
            print("Single click and reconnect passed in Chrome", job["chrome"], flush=True)
        else:
            job = self.admin(HOME, UPDATES + "/apply", {"version": version})
        check(job["taskId"], "No task was started")
        if interrupt:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                record = self.journal()
                if record["phase"] == "installing" and not record["open"]:
                    check(record["taskId"] == job["taskId"], "Wrong active task")
                    self.interrupt()
                    break
                time.sleep(0.25)
            else:
                raise AssertionError("Missed interruption window")
        self.wait(lambda s: s["taskId"] == job["taskId"] and s["phase"] == expected)
        record = self.journal()
        check(record["taskId"] == job["taskId"] and record["phase"] == expected and record["open"],
              "Journal and public status disagree")
        check(record["backupBytes"] > 0 and record["downtime"] > 0, "Missing backup or downtime")
        if expected == "success":
            self.active = index
        for service, identifier in self.containers().items():
            # Recovery replaces all data volumes, so both products must mount fresh volumes.
            replaced = expected == "restored" or service in products
            check((identifier != previous[service]) == replaced, "Unexpected container replacement: " + service)
        for key, name in before["volumes"].items():
            changed = expected == "restored" and key not in {"hub_bridge", "wall_bridge"}
            check((record["volumes"][key] != name) == changed, "Unexpected recovery volume selection")
        print(f"{expected}: backup {record['backupBytes']} bytes, downtime {record['downtime']}s", flush=True)
        self.verify()

    def cleanup(self):
        # Only resources with this invocation's random name and managed labels.
        if self.config:
            self.compose("stop", "updater")
            for service in BASE:
                name = self.project + "-" + service
                ids = docker("ps", "-aq", "--filter", "name=^/" + name + "$",
                             "--filter", "label=io.smart-home.role=" + service).split()
                if ids:
                    docker("container", "rm", "-f", *ids)
            self.compose("down", "--volumes")
            names = docker("volume", "ls", "-q", "--filter", "label=io.smart-home.owner").split()
            volumes = [name for name in names if re.fullmatch(
                self.project + r"_[0-9a-f]{32}_(hub_data|hub_tls|hub_bridge|wall_bridge|cinema_data|cinema_setup)", name)]
            if volumes:
                docker("volume", "rm", *volumes)
            network = self.project + "-lan"
            if network in docker("network", "ls", "--filter", "label=io.smart-home.owner",
                                 "--format", "{{.Name}}").split():
                docker("network", "rm", network)
        if self.tags:
            docker("image", "rm", *self.tags)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true", help="Start each update from a real Chrome session")
    mode.add_argument("--interrupt", action="store_true", help="Restart the test updater during and after a switch")
    args = parser.parse_args()
    endpoint = os.getenv("DOCKER_HOST") or docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    check(endpoint.startswith(("unix://", "npipe://")), "Only a local Docker daemon may run this test")
    stack = Stack(args.browser)
    print("Disposable upgrade project:", stack.project, flush=True)
    try:
        stack.prepare()
        stack.start()
        check(stack.identity() == stack.pairs[0], "Wrong initial images")
        stack.register()
        stack.wait(lambda s: s["current"] == "v1.0.0" and s["phase"] == "idle")
        if args.interrupt:
            stack.apply(1, ["hub"], "restored", interrupt=True)
            stack.apply(1, ["hub"])
            room = stack.admin(HOME, "/api/rooms", {"name": "客房", "kind": "bedroom"}, 201)
            volumes = stack.journal()["volumes"]
            stack.interrupt()
            stack.wait(lambda s: s["phase"] == "success" and s["current"] == "v1.1.0")
            check(stack.journal()["volumes"] == volumes, "Unexpected rollback after success")
            check(room in stack.admin(HOME, "/api/rooms"), "Lost data written after commit")
            print("Interrupted switch recovered and post-commit room persisted", flush=True)
            return
        stack.apply(1, ["hub"])  # First cinema claim follows this upgrade.
        stack.apply(2, ["cinema"], "restored")
        stack.apply(4, ["hub", "cinema"])  # Skip the intermediate release.
        stack.apply(5, ["cinema"])
        products = stack.containers()
        stack.start(recreate=True)  # Reapplying the installer must not downgrade either product.
        stack.wait(lambda s: s["phase"] in ("success", "idle") and not s["available"])
        check(stack.containers() == products, "Reapplying installer replaced running products")
        stack.verify()
        print("Installation, upgrade, automatic rollback, data and repeat installation passed", flush=True)
    except Exception:
        if stack.config:
            try:
                print(stack.compose("logs", "--tail=10", "updater"), file=sys.stderr)
            except subprocess.SubprocessError:
                print("Updater logs unavailable", file=sys.stderr)
        raise
    finally:
        stack.cleanup()


if __name__ == "__main__":
    main()
