"""Exercise the three generated box files on one platform, using only disposable volumes."""

import argparse
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPConnection
from http.cookiejar import CookieJar
from ipaddress import IPv4Address
import json
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import time
from urllib.request import Request
from uuid import uuid4

from compose_smoke import check, credentials, smoke_environment

HOME, ADMIN, WATCH = 8443, 18621, 18622
PORTS = {"home": {8443: HOME}, "cinema": {8443: ADMIN, 8444: WATCH}}
CLAIM = "/api/admin/claim"
CONFIG = "/api/admin/fnos/config"
FEED = "/api/cinema/trending"


class Stack:
    """Resolve the real file first. Change only the test transport and requested architecture."""

    def __init__(self, args, project, mode):
        self.project = project
        self.ip = args.ip
        self.platform = args.platform
        self.qemu = getattr(args, "qemu", False)
        self.mode = mode
        path = args.directory / f"compose.{mode}.yaml"
        self.config = None
        config = json.loads(self.compose("config", "--format", "json", source=path))
        services = config["services"]
        expected = set(PORTS) if mode == "both" else {mode}
        check(config["name"] == project and set(services) == expected, f"{mode}: unexpected services")
        for kind in ("networks", "volumes"):
            for name, resource in config[kind].items():
                check(not resource.get("external") and resource["name"] == f"{project}_{name}"
                      and not resource.get("driver_opts"), f"{mode}: shared {kind} not allowed")
        hosts = set()
        for name, service in services.items():
            check(service.get("image") and not any(service.get(key) for key in (
                "build", "container_name", "privileged", "network_mode", "devices", "volumes_from",
                "secrets", "configs")), f"{mode}: expected an isolated product image")
            for mount in service["volumes"]:
                check(mount["type"] == "volume" and mount["source"] in config["volumes"],
                      f"{mode}: unexpected data mount")
            ports = service["ports"]
            check(len(ports) == len(PORTS[name]) and
                  {p["target"]: int(p["published"]) for p in ports} == PORTS[name],
                  f"{mode}: unexpected ports for {name}")
            for port in ports:
                hosts.add(port["host_ip"])
                port.update(host_ip=args.ip, published="0")
            service["platform"] = args.platform
        check(len(hosts) == 1, "All ports must share the same LAN address")
        self.host = hosts.pop()
        ip = IPv4Address(self.host)
        check(ip.is_private and not ip.is_loopback and not ip.is_unspecified, "Expected a LAN address")
        self.config = json.dumps(config)

    def compose(self, *args, source="-"):
        return subprocess.run(
            ["docker", "compose", "-p", self.project, "-f", source, *args],
            text=True, env=smoke_environment(), input=self.config, stdout=subprocess.PIPE,
            check=True, timeout=300,
        ).stdout.strip()

    def probe_timeouts(self):
        # Never dump the environment, certificate, credentials or application logs.
        ids = self.compose("ps", "--all", "--quiet").split()
        if not ids:
            return False
        states = json.loads(subprocess.check_output(
            ["docker", "inspect", *ids], env=smoke_environment(), timeout=20))
        timed_out = False
        for item in states:
            state = item["State"]
            health = state.get("Health", {})
            recent = health.get("Log", [])[-3:]
            probes = [(p["ExitCode"], "exceeded timeout" in p["Output"].lower()) for p in recent]
            print(f"{item['Name']}: {state['Status']}, health={health.get('Status')}, "
                  f"oom={state['OOMKilled']}, restarts={item['RestartCount']}, "
                  f"probes (exit, timeout)={probes}", flush=True)
            if not state["Running"] or state["OOMKilled"] or item["RestartCount"]:
                return False
            if health.get("Status") == "unhealthy":
                if len(probes) < 3 or not all(timeout for _, timeout in probes):
                    return False
                timed_out = True
        return timed_out

    def start(self):
        up = ("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "240")
        try:
            self.compose(*up)
        except subprocess.CalledProcessError:
            if not self.probe_timeouts() or not self.qemu or self.platform != "linux/arm64":
                raise
            # Emulation can exhaust Docker's 4 s budget just starting Python. Keep the
            # image health command, retries and all product assertions unchanged.
            print("QEMU only: repeated Docker probe timeouts, retrying with a 15s probe limit", flush=True)
            config = json.loads(self.config)
            for service in config["services"].values():
                service.setdefault("healthcheck", {})["timeout"] = "15s"
            self.config = json.dumps(config)
            try:
                self.compose(*up)
            except subprocess.CalledProcessError:
                self.probe_timeouts()
                raise
        self.routes = {}
        for service in PORTS if self.mode == "both" else [self.mode]:
            cert = self.compose("exec", "-T", service, "cat", "/tls/server.crt")
            context = ssl.create_default_context(cadata=cert)
            for target, published in PORTS[service].items():
                ip, port = self.compose("port", service, str(target)).split(":")
                check(ip == self.ip and int(port) > 0, "Bad test port mapping")
                self.routes[published] = ((ip, int(port)), context)
        for port, path in ((HOME, "/"), (ADMIN, "/setup")):
            if port in self.routes:
                # A Docker VM may forward a port a little after the container becomes healthy.
                deadline = time.monotonic() + 20
                while True:
                    try:
                        page = Client(self)(port, path)
                        check(b'id="root"' in page and (b"data-fnos" in page) == (port == ADMIN),
                              f"{path}: wrong application")
                        break
                    except (ConnectionError, TimeoutError, ssl.SSLEOFError):
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.25)


@contextmanager
def running(stack, *, keep_data=False):
    try:
        stack.start()
        yield stack
    finally:
        stack.compose("down", *([] if keep_data else ["--volumes"]))


class Tunnel(HTTPConnection):
    """Keep the intended TLS identity, HTTP authority and browser cookie scope."""

    def __init__(self, stack, port):
        super().__init__(stack.host, port, timeout=60)
        self.address, self.context = stack.routes[port]

    def connect(self):
        with socket.create_connection(self.address, timeout=self.timeout) as raw:
            self.sock = self.context.wrap_socket(raw, server_hostname=self.host)


class Client:
    def __init__(self, stack):
        self.stack = stack
        self.cookies = CookieJar()

    def __call__(self, port, path, data=None, status=200, *, method=None, basic=None):
        origin = f"https://{self.stack.host}:{port}"
        req = Request(origin + path, method=method)
        if data is not None:
            req.data = json.dumps(data).encode()
            req.add_header("Content-Type", "application/json")
            req.add_header("Origin", origin)
            req.add_header("Sec-Fetch-Site", "same-origin")
            req.add_header("X-Smart-Home", "1")
        if basic:
            req.add_header("Authorization", "Basic " + b64encode(f"cinema:{basic}".encode()).decode())
        self.cookies.add_cookie_header(req)
        with closing(Tunnel(self.stack, port)) as conn:
            conn.request(req.get_method(), path, req.data, dict(req.header_items()))
            with conn.getresponse() as response:
                self.cookies.extract_cookies(response, req)
                body = response.read()
                check(response.status in (status if isinstance(status, tuple) else (status,)),
                      f"{self.stack.mode} {port} {req.get_method()} {path}: wanted {status}, got {response.status}")
                if isinstance(status, tuple):
                    return response.status
                if status == 200 and port == WATCH:
                    check(not response.getheader("Set-Cookie"), "Watch page issued a privileged cookie")
                if status in (200, 201) and path.startswith("/api/"):
                    return json.loads(body)
                return body


def first_admin(stack, port, path, success):
    def submit(user):
        client = Client(stack)
        return client(port, path, user, (success, 409)), client, user

    accounts = [credentials() if port == HOME else {"password": secrets.token_hex(16)} for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(submit, accounts), key=lambda item: item[0])
    check([result[0] for result in results] == [success, 409], "First setup must succeed exactly once")
    return results[0][1:]


def verify_watch(client, *, basic=None, denied=False):
    status = 403 if denied else 200
    page = client(WATCH, "/cinema", status=status, basic=basic)
    feed = client(WATCH, FEED, status=status, basic=basic)
    requests = client(WATCH, "/api/cinema/requests", status=status, basic=basic)
    if not denied:
        check(b"data-cinema-lan" in page and "items" in requests, "Expected family HTML and requests")
        check(feed.get("items") and feed["items"][0].get("title"), "Expected a non-empty cinema catalog")
        client(WATCH, "/api/admin/session", status=404, basic=basic)


def standalone_home(stack):
    with running(stack, keep_data=True):
        admin, login = first_admin(stack, HOME, "/api/auth/setup", 201)
        check(admin(HOME, "/api/auth/session")["user"]["role"] == "admin", "First account is not admin")
        room = admin(HOME, "/api/rooms", {"name": "客厅", "kind": "living"}, 201)
        admin(HOME, "/cinema", status=404)
    with running(stack, keep_data=True):
        client = Client(stack)
        client(HOME, "/api/auth/setup", credentials(), 409)
        client(HOME, "/api/auth/login", login)
        check(client(HOME, "/api/rooms") == [room], "Room lost on recreate")
    print(f"{stack.platform} compose.home.yaml: HTTPS, first registration and persistence passed", flush=True)
    return login, room


def standalone_cinema(stack):
    with running(stack, keep_data=True):
        admin, login = first_admin(stack, ADMIN, CLAIM, 200)
        password = secrets.token_hex(16)
        admin(ADMIN, "/api/admin/fnos/wall", {"revision": admin(ADMIN, CONFIG)["revision"],
                                             "family_enabled": True, "family_password": password})
        verify_watch(Client(stack), basic=password)
    with running(stack, keep_data=True):
        client = Client(stack)
        client(ADMIN, CLAIM, {"password": secrets.token_hex(16)}, 409)
        client(ADMIN, "/api/admin/login", login)
        verify_watch(Client(stack), basic=password)
    print(f"{stack.platform} compose.cinema.yaml: first password and independent viewing passed", flush=True)
    return login, password


def migration(args):
    project = "box-upgrade-" + uuid4().hex
    home, cinema, both = (Stack(args, project, mode) for mode in ("home", "cinema", "both"))
    with ExitStack() as cleanup:
        # The combined file may not include every standalone volume (e.g. cinema TLS).
        for stack in (home, cinema, both):
            cleanup.callback(stack.compose, "down", "--volumes")
        owner, room = standalone_home(home)
        password, shared = standalone_cinema(cinema)
        both.start()
        admin = Client(both)
        admin(HOME, "/api/auth/login", owner)
        check(admin(HOME, "/api/rooms") == [room], "Room lost during migration")
        admin(ADMIN, "/api/admin/login", password)
        admin(ADMIN, CONFIG)
        verify_watch(Client(both), basic=shared, denied=True)
        verify_watch(admin)
        print(f"{args.platform} upgrade: accounts, room, settings and rejection of old shared login passed",
              flush=True)


def combined(args):
    with running(Stack(args, "box-new-" + uuid4().hex, "both")) as stack:
        admin = Client(stack)
        password = {"password": secrets.token_hex(16)}
        admin(ADMIN, CLAIM, password, 403)
        admin(HOME, "/api/auth/setup", credentials(), 201)
        admin(HOME, "/internal/manage", status=404)
        admin(HOME, "/internal/watch", status=404)
        room = admin(HOME, "/api/rooms", {"name": "书房"}, 201)
        reader, other = Client(stack), Client(stack)
        members = []
        for client in (reader, other):
            login = credentials()
            user = admin(HOME, "/api/users", login, 201)
            check(user["cinema"] is False, "New member can already watch")
            client(HOME, "/api/auth/login", login)
            members.append("/api/users/" + user["id"])
        first = members[0]
        reader(ADMIN, CLAIM, password, 403)
        verify_watch(admin, denied=True)
        admin(ADMIN, CLAIM, password)
        admin(ADMIN, CLAIM, password, 409)
        verify_watch(admin)
        verify_watch(reader, denied=True)
        reader(HOME, first, {"cinema": True}, 403, method="PATCH")
        admin(HOME, first + "/room-permissions", {"changes": [
            {"room_id": room["id"], "previous": "none", "access": "view"}]}, method="PATCH")
        for path, client in zip(members, (reader, other)):
            admin(HOME, path, {"cinema": True}, method="PATCH")
            verify_watch(client)
            client(ADMIN, "/api/admin/login", password, 403)
        admin(HOME, first, {"cinema": False}, method="PATCH")
        verify_watch(reader, denied=True)
        check(reader(HOME, "/api/rooms")[0]["id"] == room["id"], "Revoking cinema affected room permissions")
        verify_watch(other)
        # A tab retaining the old cookie must be denied after another tab logs out.
        stale = Client(stack)
        for cookie in other.cookies:
            stale.cookies.set_cookie(cookie)
        other(HOME, "/api/auth/logout", {}, 204)
        verify_watch(stale, denied=True)
        admin(HOME, first, {"cinema": True}, method="PATCH")
        verify_watch(reader)
        admin(HOME, first, {"enabled": False}, method="PATCH")
        verify_watch(reader, denied=True)
    print(f"{args.platform} compose.both.yaml: first setup, SSO, grants, revocation and logout passed",
          flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--platform", required=True, choices=("linux/amd64", "linux/arm64"))
    parser.add_argument("--qemu", action="store_true", help="Allow a longer probe after confirmed emulation timeouts")
    parser.add_argument("--ip", default="127.0.0.1", help="Test transport only, must be loopback")
    options = parser.parse_args()
    check(IPv4Address(options.ip).is_loopback, "Test ports can only be published to loopback")
    migration(options)
    combined(options)
