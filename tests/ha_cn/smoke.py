"""Isolated, local-image-only HA acceptance experiment. See README.md."""

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import catalog


HERE = Path(__file__).resolve().parent
LABEL = "smart-home.cn-lab"
HA_IMAGE = "ghcr.io/home-assistant/home-assistant:"
CONFIG = """homeassistant:
  name: CN Lab
  time_zone: Asia/Shanghai
  country: CN
  unit_system: metric
  latitude: 31
  longitude: 121
  elevation: 0
http:
api:
websocket_api:
config:
frontend:
onboarding:
"""


def docker(*args, stdin=None, timeout=180):
    result = subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"Docker {args[0]} failed: {result.stderr[-1200:]}")
    return result.stdout.strip()


def report(event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def image_id(ref, platform):
    image = json.loads(docker("image", "inspect", ref))[0]
    if image["Os"] + "/" + image["Architecture"] != platform:
        raise ValueError(f"{ref} does not match {platform}")
    return image["Id"]


@dataclass(frozen=True)
class Release:
    hub: str
    ha: str
    version: str
    integration: str


def package(folder, release, platform, key):
    """Use immutable local IDs. The signing key stays in the publisher process."""
    folder.mkdir()
    catalog.build(folder / "cn_probe", release.integration, key)
    archive = folder / "images.tar"
    docker("image", "save", "-o", str(archive), release.hub, release.ha, timeout=480)
    manifest = {"platform": platform, "images": release.__dict__, "archive": digest(archive),
                "catalog": digest(folder / "cn_probe" / catalog.SIGNATURE)}
    data = json.dumps(manifest, sort_keys=True).encode()
    (folder / "manifest.json").write_bytes(data)
    (folder / "manifest.sig").write_bytes(key.sign(data))
    report("export", version=release.version, platform=platform,
           bytes=sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()))


def verify(folder, platform, public):
    data = (folder / "manifest.json").read_bytes()
    public.verify((folder / "manifest.sig").read_bytes(), data)
    info = json.loads(data)
    if info["platform"] != platform:
        raise ValueError("wrong target platform")
    if info["archive"] != digest(folder / "images.tar"):
        raise ValueError("corrupt image archive")
    if info["catalog"] != digest(folder / "cn_probe" / catalog.SIGNATURE):
        raise ValueError("wrong integration catalog")
    release = Release(**info["images"])
    if catalog.verify(folder / "cn_probe", public) != release.integration:
        raise ValueError("unexpected integration version")
    return release


def load(folder, platform, public):
    release = verify(folder, platform, public)
    docker("image", "load", "--input", str(folder / "images.tar"), timeout=480)
    for ref in (release.hub, release.ha):
        if image_id(ref, platform) != ref:
            raise RuntimeError("imported image does not match manifest")
    return release


def reject_corrupt(folder, platform, public):
    with (folder / "images.tar").open("r+b") as stream:
        first = stream.read(1)
        stream.seek(0)
        stream.write(bytes([first[0] ^ 1]))
        stream.flush()
        try:
            verify(folder, platform, public)
        except ValueError as exc:
            if str(exc) != "corrupt image archive":
                raise
        else:
            raise AssertionError("corrupt package accepted")
        finally:
            stream.seek(0)
            stream.write(first)
    report("corrupt_package_rejected")


def mobile_consent(version):
    # This scripted acknowledgement is only valid for the two local fixtures.
    reply = subprocess.run(["node", str(HERE / "consent.cjs"), version], check=True,
                           capture_output=True, text=True, timeout=45)
    decision = json.loads(reply.stdout)
    if decision.get("version") != version or decision.get("consent") is not True:
        raise PermissionError("installation not confirmed")
    return True


class Lab:
    """All resources have a fresh random owner. Never take a container or volume from the CLI."""

    def __init__(self, stack, helper):
        self.stack = stack
        self.name = "cn-lab-" + secrets.token_hex(10)
        self.common = ["--pull", "never", "--label", LABEL + "=" + self.name]
        for field in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            self.common.extend(["-e", field + "=", "-e", field.upper() + "="])
        self.helper = helper
        self.running = []
        self.hosts = set()
        net = docker("network", "create", "--internal", "--label", LABEL + "=" + self.name, self.name)
        stack.callback(docker, "network", "rm", net)
        if docker("network", "inspect", "-f", "{{.Internal}}", net) != "true":
            raise RuntimeError("test network is not isolated")

    def once(self, *mounts, script, restricted=False):
        args = [x for m in mounts for x in ("-v", m)]
        if restricted:
            args += ["--cap-drop=ALL", "--security-opt=no-new-privileges", "--user", "10001:10001"]
        return docker("run", "--rm", *self.common, "--network", "none", "--read-only",
                      "--tmpfs", "/tmp", *args, "--entrypoint", "python", "-i", self.helper, "-",
                      stdin=script)

    def volumes(self, suffix, source=None):
        result = {}
        for kind in ("config", "components", "data"):
            vol = docker("volume", "create", "--label", LABEL + "=" + self.name,
                         f"{self.name}-{suffix}-{kind}")
            self.stack.callback(docker, "volume", "rm", vol)
            result[kind] = vol
            if source:
                self.once(source[kind] + ":/src:ro", vol + ":/dst",
                          script="import subprocess; subprocess.run(['cp','-a','/src/.','/dst/'],check=True)")
        if not source:
            self.once(result["config"] + ":/config", result["components"] + ":/components",
                      result["data"] + ":/data", script=f"""
import os, pathlib
pathlib.Path('/config/configuration.yaml').write_text({CONFIG!r})
for path in ('/components','/data'):
    os.chown(path, 10001, 10001)
""")
        return result

    def install(self, volumes, folder, public, version, consent):
        # Only public verification material and the isolated component volume enter this helper.
        files = {n: (folder / "cn_probe" / n).read_bytes() for n in (*catalog.FILES, catalog.SIGNATURE)}
        script = (HERE / "catalog.py").read_text() + f"""
with TemporaryDirectory() as temp:
    for name, data in {files!r}.items():
        (Path(temp) / name).write_bytes(data)
    key = Ed25519PublicKey.from_public_bytes({public.public_bytes_raw()!r})
    print(install(Path(temp), Path('/components'), key, consent={consent!r}))
"""
        actual = self.once(volumes["components"] + ":/components", script=script, restricted=True)
        if actual != version:
            raise RuntimeError("unexpected installed version")

    def stop(self):
        # A logging driver may not support reads. Diagnostics must never strand
        # a disposable family, or prevent the other container from being stopped.
        errors = []
        for cid in reversed(self.running.copy()):
            if cid == self.ha:
                try:
                    log = subprocess.run(["docker", "logs", "--tail=1000", cid], text=True, errors="replace",
                                         capture_output=True, check=True, timeout=15)
                    self.hosts.update(re.findall(r"Cannot connect to host ([a-zA-Z0-9.-]+):",
                                                 log.stdout + log.stderr))
                except (OSError, subprocess.SubprocessError):
                    report("diagnostics_unavailable")
            try:
                docker("stop", "-t", "30", cid, timeout=50)
                docker("rm", "-v", cid)
                self.running.remove(cid)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                errors.append(exc)
        if errors:
            raise RuntimeError("could not clean up lab containers") from errors[0]

    def check_space(self, volumes, *, limit=None):
        """Estimate one stopped copy on this single-volume-driver lab engine."""
        mounts = [vol + ":/src/" + kind + ":ro" for kind, vol in volumes.items()]
        stats = json.loads(self.once(*mounts, script="""
import json, os, shutil
sizes = [os.lstat(os.path.join(path, name)).st_size
         for path, _, files in os.walk('/src') for name in files]
print(json.dumps([sum(sizes), shutil.disk_usage('/src/data').free]))
"""))
        needed, free = stats
        # A test-only budget lets us exercise the refusal without filling a real disk.
        if limit is not None:
            free = min(limit, free)
        if free < needed:
            raise InsufficientSpace("insufficient space for a copy of the lab volumes")
        report("copy_space", source_bytes=needed, available_bytes=free)

    def start(self, release, volumes, *, fault=False):
        self.stack.callback(self.stop)
        def start(*args):
            cid = docker("run", "-d", *self.common, "--network", self.name, *args)
            self.running.append(cid)
            return cid
        command = [release.ha]
        if fault == "unready":
            command = ["--entrypoint", "/bin/sleep", release.ha, "180"]
        elif fault:
            command = ["--entrypoint", "/bin/false", release.ha]
        self.ha = start("--network-alias", "ha", "-v", volumes["config"] + ":/config",
                        "-v", volumes["components"] + ":/config/custom_components:ro",
                        *command)
        self.hub = start("-v", volumes["data"] + ":/data", "-e", "EXPECTED_PRODUCT=home", release.hub)
        for name in ("hub.py", "onboard.py", "guest.py"):
            docker("cp", str(HERE / name), self.hub + ":/tmp/" + name)
        self.wait(timeout=8 if fault == "unready" else 120)

    def wait(self, timeout=120):
        deadline = time.monotonic() + timeout
        ping = """import http.client
for server,path in [('ha:8123','/manifest.json'),('127.0.0.1:8080','/api/health')]:
    try:
        c=http.client.HTTPConnection(server, timeout=3)
        c.request('GET',path)
        if c.getresponse().status != 200: raise OSError()
    except (OSError, http.client.HTTPException):
        print(server)
"""
        while True:
            for service, cid in (("ha", self.ha), ("hub", self.hub)):
                status = docker("inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", cid)
                phase, code = status.split()
                if phase in {"dead", "exited"}:
                    raise BootFailure(service, int(code))
            failed = self.execute("-c", ping).splitlines()
            if not failed:
                return
            if time.monotonic() >= deadline:
                raise NotReady(tuple(failed))
            time.sleep(1)

    def execute(self, *args):
        return docker("exec", "--user", "10001:10001", self.hub, "python", "-B", *args)

    def guest(self, action, release):
        raw = self.execute("/tmp/guest.py", action, release.integration)
        if action in ("connect", "check"):
            result = json.loads(raw)
            if result["ha_version"] != release.version or not result["controlled"]:
                raise RuntimeError("test did not exercise the target version")
            report(action, ha=release.version, integration=release.integration, controlled=True)
            return result["room_id"], result["binding_id"]

    def restart(self, release):
        def pid():
            lines = docker("top", self.ha, "-eo", "pid,args").splitlines()
            return next((line.split()[0] for line in lines if "-m homeassistant" in line), None)

        prior = pid()
        if prior is None:
            raise RuntimeError("cannot identify the original HA process")
        self.guest("restart", release)
        deadline = time.monotonic() + 90
        while pid() in (None, prior):
            if time.monotonic() > deadline:
                raise RuntimeError("HA restart timeout")
            time.sleep(1)
        self.wait()


class InsufficientSpace(RuntimeError):
    pass


class NotReady(RuntimeError):
    pass


class BootFailure(RuntimeError):
    def __init__(self, service, code):
        super().__init__(f"{service} exited during startup with code {code}")
        self.service = service
        self.code = code


def exercise(lab, old, new, root, platform, public, quick):
    a, b = root / "a", root / "b"
    if not quick:
        old = load(a, platform, public)
    original = lab.volumes("old")
    lab.start(old, original)
    lab.guest("interrupt", old)
    if not quick:
        # Only restart this run's disposable controller. No in-memory state survives.
        docker("restart", "-t", "0", lab.hub)
        lab.wait()
        report("controller_restarted")
    lab.guest("bootstrap", old)
    report("onboard_resumed")
    accepted = {v: mobile_consent(v) for v in catalog.VERSIONS}
    report("mobile_consent", widths=[320, 390])
    lab.install(original, a, public, old.integration, accepted[old.integration])
    lab.restart(old)
    identity = lab.guest("connect", old)

    def check(release):
        if lab.guest("check", release) != identity:
            raise RuntimeError("family or device binding changed")

    for folder, release in ((b, new), (a, old)):
        lab.install(original, folder, public, release.integration, accepted[release.integration])
        lab.restart(old)
        check(Release(old.hub, old.ha, old.version, release.integration))
    if not quick:
        reject_corrupt(b, platform, public)
        check(old)
        new = load(b, platform, public)
        try:
            lab.check_space(original, limit=0)
        except InsufficientSpace:
            report("copy_refused_before_stop")
        else:
            raise AssertionError("insufficient copy budget accepted")
        check(old)

    # Both writers are stopped while cloning. The original volumes remain untouched.
    trials = [("failed", True), ("upgrade", False)]
    if not quick:
        trials.insert(1, ("unready", "unready"))
    for suffix, fault in trials:
        if not quick:
            lab.check_space(original)
        started = time.monotonic()
        lab.stop()
        try:
            copy = lab.volumes(suffix, original)
            lab.install(copy, b, public, new.integration, accepted[new.integration])
            lab.start(new, copy, fault=fault)
            check(new)
        except Exception as exc:
            lab.stop()
            lab.start(old, original)
            check(old)
            exit_seen = fault is True and isinstance(exc, BootFailure) and exc.service == "ha" and exc.code == 1
            timeout_seen = fault == "unready" and isinstance(exc, NotReady) and exc.args == (("ha:8123",),)
            if not (exit_seen or timeout_seen):
                raise
        else:
            if fault:
                raise AssertionError("injected failure not observed")
        report("rollback" if fault else "upgrade", trial=suffix, seconds=round(time.monotonic() - started, 2))


def require_local_engine():
    endpoint = os.environ.get("DOCKER_HOST") if not os.environ.get("DOCKER_CONTEXT") else None
    endpoint = endpoint or docker("context", "inspect", "--format", '{{(index .Endpoints "docker").Host}}')
    if not endpoint.startswith("unix://"):
        raise ValueError("use a disposable local Docker engine via a Unix socket")


def select_empty_context(name, platform):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", name):
        raise ValueError("invalid local context name")
    endpoint = json.loads(docker("context", "inspect", name))[0]["Endpoints"]["docker"]["Host"]
    if not endpoint.startswith("unix://"):
        raise ValueError("cold import only supports a local Unix socket")
    # A child process environment only. Never change the user's default context.
    os.environ["DOCKER_CONTEXT"] = name
    os.environ.pop("DOCKER_HOST", None)
    if docker("version", "--format", "{{.Server.Os}}/{{.Server.Arch}}") != platform:
        raise ValueError("source and target platform must match")
    if docker("image", "ls", "-aq") or docker("ps", "-aq") or docker("volume", "ls", "-q"):
        raise ValueError("target must be an empty disposable engine")
    report("empty_engine", platform=platform, engine=docker("version", "--format", "{{.Server.Version}}"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub-old", required=True)
    parser.add_argument("--hub-new", required=True)
    parser.add_argument("--ha-old", default="2026.12.3")
    parser.add_argument("--ha-new", default="2026.12.4")
    parser.add_argument("--quick", action="store_true", help="skip archive tests during troubleshooting")
    parser.add_argument("--empty-context", help="a separate, empty local Docker context for cold import")
    opts = parser.parse_args()
    if opts.quick and opts.empty_context:
        parser.error("--empty-context requires the full image archives")
    require_local_engine()
    platform = docker("version", "--format", "{{.Server.Os}}/{{.Server.Arch}}")
    if platform not in ("linux/amd64", "linux/arm64"):
        raise SystemExit("Linux AMD64 or ARM64 daemon required")
    report("environment", platform=platform, engine=docker("version", "--format", "{{.Server.Version}}"),
           compose=docker("compose", "version", "--short"), quick=opts.quick)
    signing = Ed25519PrivateKey.generate()
    with tempfile.TemporaryDirectory(prefix="ha-cn-") as tmp, ExitStack() as stack:
        root = Path(tmp)
        def prepare(name, hub, ha, integration):
            release = Release(image_id(hub, platform), image_id(HA_IMAGE + ha, platform), ha, integration)
            if opts.quick:
                catalog.build(root / name / "cn_probe", integration, signing)
            else:
                package(root / name, release, platform, signing)
            return release

        old = prepare("a", opts.hub_old, opts.ha_old, catalog.VERSIONS[0])
        new = prepare("b", opts.hub_new, opts.ha_new, catalog.VERSIONS[1])
        if old.hub == new.hub or old.ha == new.ha:
            raise ValueError("two distinct controller and HA images are required")
        if opts.empty_context:
            select_empty_context(opts.empty_context, platform)
        lab = Lab(stack, old.hub)
        exercise(lab, old, new, root, platform, signing.public_key(), opts.quick)
    report("cleaned", blocked_hosts_in_logs=sorted(lab.hosts))


if __name__ == "__main__":
    main()
