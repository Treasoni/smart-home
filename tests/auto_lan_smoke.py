"""Run the root pair on disposable loopback ports. No pull, host bindings or real home data."""

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import ssl
import subprocess
import time
from uuid import uuid4

from box_smoke import ADMIN, CLAIM, CONFIG, HOME, WATCH, Client, Tunnel, first_admin, verify_watch
from compose_smoke import HA_URL, START_HA, check, credentials, smoke_environment

PORTS = {"hub": {8443: HOME}, "cinema": {8443: ADMIN, 8444: WATCH}}
ORIGINAL, CHANGED = "192.168.1.100", "192.168.1.120"


class Pair:
    mode = "auto-lan"

    def __init__(self, source, platform):
        self.project = "auto-lan-test-" + uuid4().hex
        self.host = ORIGINAL
        self.platform = platform
        self.config = None
        self.certificate = None
        cfg = json.loads(self.compose("config", "--format", "json", source=source))
        check(cfg["name"] == self.project and set(cfg["services"]) == set(PORTS), "Unexpected root services")
        check(set(cfg["volumes"]) == {"hub_data", "hub_tls", "hub_bridge", "wall_bridge", "cinema_data", "cinema_setup"},
              "Unexpected or legacy data volume")
        for kind in ("networks", "volumes"):
            for name, item in cfg[kind].items():
                check(item.get("name") == self.project + "_" + name and not any(
                    item.get(k) for k in ("external", "driver_opts", "driver")), "Shared resource")
        for name, service in cfg["services"].items():
            check(service.get("image") and not any(service.get(key) for key in (
                "build", "container_name", "privileged", "network_mode", "devices", "volumes_from",
                "secrets", "configs", "entrypoint", "command", "cap_add")), "Unexpected product settings")
            for mount in service["volumes"]:
                check(mount["type"] == "volume" and mount["source"] in cfg["volumes"], "Unexpected mount")
            ports = service["ports"]
            check(len(ports) == len(PORTS[name]) and
                  {p["target"]: int(p["published"]) for p in ports} == PORTS[name], "Unexpected public ports")
            for port in ports:
                check(port["host_ip"] == "0.0.0.0", "Expected portable IPv4 bindings")
                port.update(host_ip="127.0.0.1", published="0")
            if platform:
                service["platform"] = platform
        self.config = json.dumps(cfg)

    def compose(self, *args, source="-"):
        return subprocess.run(["docker", "compose", "-p", self.project, "-f", source, *args],
                              text=True, input=self.config, env=smoke_environment(), check=True,
                              stdout=subprocess.PIPE, timeout=330).stdout.strip()

    def identity(self):
        ids = self.compose("ps", "--quiet").split()
        check(len(ids) == 2, "Missing service")
        return subprocess.check_output(
            ["docker", "inspect", "--format", "{{.Id}} {{.RestartCount}}", *sorted(ids)], text=True, timeout=20)

    def start(self):
        started = time.monotonic()
        self.compose("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "270")
        self.check_tls()
        print(f"Both services ready with matching fingerprints in {time.monotonic() - started:.1f}s", flush=True)

    def check_tls(self):
        pem = self.compose("exec", "-T", "hub", "cat", "/tls/server.crt")
        check(not self.certificate or pem == self.certificate, "Unexpected identity change on recreate")
        self.certificate = pem
        der = ssl.PEM_cert_to_DER_cert(pem)
        fingerprint = hashlib.sha256(der).hexdigest().upper()
        # Use the single certificate obtained out of band, with no system roots.
        # The LAN address is the HTTP authority; authenticate the installation by pin.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=pem)
        context.check_hostname = False
        check(context.verify_mode == ssl.CERT_REQUIRED, "Required TLS verification disabled")
        self.routes = {}
        for service, ports in PORTS.items():
            directory = "/tls" if service == "hub" else "/setup-data"
            shown = self.compose("exec", "-T", service, "cat", directory + "/tls.sha256")
            check(shown.replace(":", "") == fingerprint, "Wrong TLS fingerprint")
            for target, port in ports.items():
                address, number = self.compose("port", service, str(target)).rsplit(":", 1)
                check(address == "127.0.0.1" and int(number) > 0, "Not an isolated test listener")
                self.routes[port] = ((address, int(number)), context)
                deadline = time.monotonic() + 15
                while True:
                    try:
                        with closing(Tunnel(self, port)) as conn:
                            conn.connect()
                            check(conn.sock.getpeercert(binary_form=True) == der, "Unexpected certificate")
                        break
                    except (ConnectionError, TimeoutError, ssl.SSLEOFError, ssl.SSLCertVerificationError):
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.25)


@contextmanager
def legacy_volume(stack):
    # Simulate an old room_data volume under the very same project prefix.
    # Use only the preloaded hub image, with no network or host filesystem.
    name = stack.project + "_room_data"
    owner = uuid4().hex
    image = json.loads(stack.config)["services"]["hub"]["image"]
    cmd = ["docker", "run", "--rm", "--pull", "never", "--network", "none"]
    if stack.platform:
        cmd.extend(["--platform", stack.platform])
    cmd.extend(["-v", name + ":/old", "--entrypoint", "python", image, "-c"])
    subprocess.run(["docker", "volume", "create", "--label", "smoke=" + owner, name], check=True, timeout=20)
    marker = 'from pathlib import Path; p = Path("/old/smart-home.sqlite3"); '
    label = subprocess.check_output(["docker", "volume", "inspect", "--format",
                                     '{{index .Labels "smoke"}}', name], text=True, timeout=20)
    check(label.strip() == owner, "Not our test volume")
    try:
        subprocess.run([*cmd, marker + 'p.write_bytes(b"legacy")'], check=True, timeout=30)
        yield
        subprocess.run([*cmd, marker + 'assert list(p.parent.iterdir()) == [p] and p.read_bytes() == b"legacy"'],
                       check=True, timeout=30)
        print("Simulated legacy volume untouched", flush=True)
    finally:
        subprocess.run(["docker", "volume", "rm", name], check=True, timeout=20)


def verify_hosts(stack):
    for port in (HOME, ADMIN, WATCH):
        for host in ("example.invalid", "127.0.0.1", "192.168.1.100:8444", "192.168.999.1:" + str(port),
                     "10.1.2.3:" + str(ADMIN if port != ADMIN else WATCH)):
            with closing(Tunnel(stack, port)) as conn:
                conn.request("GET", "/", headers={"Host": host})
                check(conn.getresponse().status == 400, "Unexpected host accepted")
    with closing(Tunnel(stack, HOME)) as conn:
        conn.request("POST", "/api/auth/setup", "{}", headers={
            "Origin": f"https://{CHANGED}:{HOME}", "X-Smart-Home": "1", "Content-Type": "application/json"})
        check(conn.getresponse().status == 403, "Mismatched origin accepted")


def start_ha(stack, connection):
    # The synthetic HA server exists only on the hub's loopback interface.
    fixture = Path(__file__).with_name("ha_fixture.py").read_text(encoding="utf-8")
    container = stack.compose("ps", "-q", "hub")
    subprocess.run(["docker", "exec", "-i", container, "python", "-c", START_HA],
                   input=json.dumps({**connection, "script": fixture}), text=True, check=True, timeout=35)


def bind_device(stack, admin, room, connection):
    start_ha(stack, connection)
    version = admin(HOME, "/api/ha", connection, method="PUT")["config_version"]
    return admin(HOME, "/api/bindings", {
        "kind": "device", "target_id": "floor", "room_id": room["id"], "config_version": version,
        "previous_id": None,
    }, method="PUT")


def login(stack, owner, password, room, bindings):
    admin = Client(stack)
    admin(HOME, "/api/auth/setup", credentials(), 409)
    admin(HOME, "/api/auth/login", owner)
    check(admin(HOME, "/api/rooms") == [room], "Room not restored")
    version = admin(HOME, "/api/ha")["config_version"]
    check(admin(HOME, f"/api/bindings?config_version={version}") == bindings, "Device binding not restored")
    admin(ADMIN, "/api/admin/login", password)
    admin(ADMIN, CONFIG)
    verify_watch(admin)
    return admin


def verify_rotation(stack, admin):
    """Force a new generation in this disposable project without changing the system clock."""
    before = stack.identity()
    started = time.monotonic()
    stack.compose("exec", "-T", "hub", "python", "-c",
                  'from pathlib import Path; Path("/tls/source").write_bytes(b"local:rotation-fixture")')
    while time.monotonic() - started < 155:
        time.sleep(3)
        pem = stack.compose("exec", "-T", "hub", "cat", "/tls/server.crt")
        if pem == stack.certificate:
            continue
        shown = stack.compose("exec", "-T", "cinema", "cat", "/setup-data/tls.sha256")
        if hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).digest().hex(":").upper() == shown:
            break
    else:
        raise AssertionError("Timed out waiting for both products to rotate the certificate")
    stack.certificate = pem
    stack.check_tls()
    check(stack.identity() == before, "Certificate rotation restarted a service")
    admin(HOME, "/api/rooms")
    admin(ADMIN, CONFIG)
    verify_watch(admin)
    print(f"Live renewal on all three gateways and existing sessions passed in {time.monotonic() - started:.1f}s",
          flush=True)


def exercise(stack, *, rotate=False):
    stack.start()
    verify_hosts(stack)
    guest = Client(stack)
    check(b"data-home-lan" in guest(HOME, "/"), "Wrong hub UI")
    check(b"data-fnos" in guest(ADMIN, "/setup"), "Wrong cinema UI")
    password = {"password": secrets.token_hex(16)}
    guest(ADMIN, CLAIM, password, 403)
    verify_watch(guest, denied=True)
    admin, owner = first_admin(stack, HOME, "/api/auth/setup", 201)
    admin(HOME, "/internal/manage", status=404)
    admin(ADMIN, CLAIM, password)
    room = admin(HOME, "/api/rooms", {"name": "书房"}, 201)
    connection = {"url": HA_URL, "token": secrets.token_urlsafe(32)}
    bindings = bind_device(stack, admin, room, connection)
    check(bindings and bindings[0]["target_id"] == "floor", "Missing fixture binding")
    allowed, denied = credentials(), credentials()
    path = "/api/users/" + admin(HOME, "/api/users", allowed, 201)["id"]
    admin(HOME, "/api/users", denied, 201)
    admin(HOME, path, {"cinema": True}, method="PATCH")
    print("First registration, certificate pin, host checks, HA binding and permissions passed", flush=True)

    def member(user, permitted):
        client = Client(stack)
        client(HOME, "/api/auth/login", user)
        verify_watch(client, denied=not permitted)
        client(ADMIN, "/api/admin/login", password, 403)
        return client

    member(allowed, True)
    member(denied, False)
    before = stack.identity()
    stack.start()
    check(stack.identity() == before, "Repeated up replaced a service")
    # Simulate a browser reaching a different private IP without changing Docker.
    stack.host = CHANGED
    check(guest(HOME, "/api/auth/session")["setup_required"] is False, "Registration reopened")
    session = next(c.value for c in admin.cookies if c.name == "smart_home_session")
    for port, url, expected in [(HOME, "/api/rooms", 401), (WATCH, "/cinema", 403)]:
        with closing(Tunnel(stack, port)) as conn:
            conn.request("GET", url, headers={"Cookie": "smart_home_session=" + session})
            check(conn.getresponse().status == expected, "Old cookie accepted at new address")
    login(stack, owner, password, room, bindings)
    member(allowed, True)
    member(denied, False)
    check(stack.identity() == before, "Unexpected restart on address change")
    print("Two simulated LAN addresses, session isolation and same running pair passed", flush=True)
    stack.compose("down")
    stack.start()
    admin = login(stack, owner, password, room, bindings)
    start_ha(stack, connection)
    check(admin(HOME, "/api/ha/sync", {})["status"] == "connected", "Saved HA key could not be used")
    viewer = member(allowed, True)
    member(denied, False)
    admin(HOME, path, {"cinema": False}, method="PATCH")
    verify_watch(viewer, denied=True)
    print("Recreate with saved volumes and immediate revocation passed", flush=True)
    if rotate:
        verify_rotation(stack, admin)


def browser(stack):
    stack.start()
    before = stack.identity()
    data = {"hosts": [ORIGINAL, CHANGED], "routes": {port: addr[1] for port, (addr, _) in stack.routes.items()},
            "certificate": stack.certificate}
    subprocess.run(["node", Path(__file__).with_name("auto_lan_browser.mjs")],
                   input=json.dumps(data), text=True, check=True, timeout=150)
    check(before == stack.identity(), "Browser address change restarted a service")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose", type=Path, default=Path(__file__).resolve().parents[1] / "compose.yaml")
    parser.add_argument("--platform", choices=("linux/amd64", "linux/arm64"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true", help="Run a separate Chrome first-install and login test")
    mode.add_argument("--rotate", action="store_true", help="Also test live certificate rotation on disposable volumes")
    args = parser.parse_args()
    pair = Pair(args.compose, args.platform)
    try:
        if args.browser:
            browser(pair)
        else:
            with legacy_volume(pair):
                exercise(pair, rotate=args.rotate)
    finally:
        pair.compose("down", "--volumes")
