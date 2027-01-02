"""Test two already-loaded product images one at a time without a checkout or bind mounts."""

import argparse
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPSConnection
import json
import re
import secrets
import ssl
import subprocess
import time
from urllib.parse import urljoin


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=90).strip()


def ready(container):
    # Both first boot and reboot must pass the image's own health probe under emulation.
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        status = docker("inspect", "--format", "{{.State.Status}}/{{.State.Health.Status}}", container)
        if status == "running/healthy":
            return
        check(status == "running/starting", f"Product container not ready: {status}")
        time.sleep(1)
    raise TimeoutError("Product container did not become healthy")


@contextmanager
def standalone(image, platform, *ports):
    args = ["create", "--pull=never", "--log-driver=none"]
    if platform:
        args.extend(["--platform", platform])
    for port in ports:
        args.extend(["--publish", f"127.0.0.1::{port}"])
    container = docker(*args, image)
    try:
        docker("start", container)
        ready(container)
        yield container
    finally:
        docker("rm", "-fv", container)


def gateway(container, port, context=None):
    address = docker("port", container, f"{port}/tcp")
    check(re.fullmatch(r"127\.0\.0\.1:[0-9]+", address), "Expected a loopback-only port")

    def request(path, status=200, data=None):
        if context:
            conn = HTTPSConnection(address, context=context, timeout=30)
        else:
            conn = HTTPConnection(address, timeout=30)
        with closing(conn):
            if data is None:
                conn.request("GET", path)
            else:
                scheme = "https" if context else "http"
                conn.request("POST", path, json.dumps(data), {
                    "Content-Type": "application/json", "Origin": f"{scheme}://{address}", "X-Smart-Home": "1",
                })
            with conn.getresponse() as response:
                check(response.status == status, f"{path}: expected {status}, got {response.status}")
                return response.read()

    # VM port forwarding can lag the image's health check. Retry only a harmless GET.
    deadline = time.monotonic() + 15
    while True:
        try:
            request("/setup" if port == 8443 else "/", 303 if port == 8444 else 200)
            return request
        except (ConnectionError, TimeoutError, ssl.SSLEOFError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def frontend(request, path):
    page = request(path)
    check(b'id="root"' in page and (b"data-fnos" in page) == (path == "/setup"), "Wrong app HTML")
    # The cinema also runs below /wall/ and emits relative assets.
    script = re.search(rb'<script\b[^>]*\bsrc="(\.?/assets/[\w-]+\.js)"', page)
    check(script, "Missing application script")
    body = request(urljoin(path, script.group(1).decode("ascii")))
    check(body and b"<html" not in body[:256], "Application script was not served")


def home(image, platform):
    with standalone(image, platform, 8080) as container:
        docker("exec", container, "sh", "-ec",
               "test -f /srv/app/main.py && test ! -e /srv/app/fnos_main.py && test ! -e /usr/local/bin/fnos-cli "
               "&& test -f /usr/share/nginx/html/interior.webp && test ! -e /usr/share/nginx/html/films.webp")
        request = gateway(container, 8080)
        frontend(request, "/")
        check(json.loads(request("/home.webmanifest"))["start_url"] == "/", "Missing Home installation manifest")
        check(b"addEventListener" in request("/home-sw.js") and request("/home-512.png").startswith(b"\x89PNG"),
              "Missing Home PWA assets")
        for path in ("/setup", "/cinema", "/api/admin/session", "/api/cinema/trending"):
            request(path, 404)
        check(json.loads(request("/api/health"))["status"] == "ok", "Home API not healthy")
        login = {"username": "smoke" + secrets.token_hex(5), "password": secrets.token_hex(18)}
        request("/api/auth/setup", 201, login)
        docker("restart", container)
        ready(container)
        request = gateway(container, 8080)
        check(json.loads(request("/api/auth/login", data=login))["username"] == login["username"],
              "Home administrator did not persist")
    print("smart-home: standalone UI, API, isolation and restart passed", flush=True)


def cinema(image, platform):
    with standalone(image, platform, 8443, 8444) as container:
        docker("exec", container, "sh", "-ec",
               "test -f /srv/app/fnos_main.py && test ! -e /srv/app/main.py && test -x /usr/local/bin/fnos-cli "
               "&& test -f /usr/share/nginx/html/films.webp && test ! -e /usr/share/nginx/html/interior.webp "
               "&& test ! -e /usr/share/nginx/html/home.webmanifest && test ! -e /usr/share/nginx/html/home-sw.js")
        context = ssl.create_default_context(cadata=docker("exec", container, "cat", "/tls/server.crt"))
        admin = gateway(container, 8443, context)
        family = gateway(container, 8444, context)
        frontend(admin, "/setup")
        for path in ("/api/rooms", "/api/auth/session"):
            admin(path, 404)
        family("/setup", 404)
        family("/api/admin/session", 404)
        family("/cinema", 403)
        check(not json.loads(admin("/api/admin/session"))["claimed"], "Unexpected existing administrator")
        password = secrets.token_hex(18)
        code = docker("exec", container, "cat", "/setup-data/pairing.txt")
        admin("/api/admin/claim", data={"code": code, "password": password})
        docker("restart", container)
        ready(container)
        admin = gateway(container, 8443, context)
        check(json.loads(admin("/api/admin/login", data={"password": password}))["authenticated"],
              "Cinema administrator did not persist")
    print("smart-cinema: standalone HTTPS UI, API, isolation and restart passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True)
    parser.add_argument("--cinema", required=True)
    parser.add_argument("--platform", choices=("linux/amd64", "linux/arm64"))
    args = parser.parse_args()
    home(args.home, args.platform)
    cinema(args.cinema, args.platform)
