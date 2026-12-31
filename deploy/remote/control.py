"""Local registry for the public HTTPS edge and provisioned SSH tunnels."""

import argparse
import base64
from contextlib import closing, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from threading import BoundedSemaphore


PREFIX = re.compile(r"[a-z0-9][a-z0-9-]{1,30}[a-z0-9]")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
SSH_USER = re.compile(r"[a-z_][a-z0-9_-]{0,30}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
RESERVED = {"admin", "api", "connect", "mail", "setup", "status", "www"}
CONTROL_PORT = 17880
TUNNEL_PORTS = range(20000, 30000)
TOKEN_HEADER = "X-Smart-Home-Gateway-Token"
UPSTREAM_HEADER = "X-Smart-Home-Upstream"
HOST_HEADER = "X-Smart-Home-Original-Host"
SCHEMA = """
    CREATE TABLE IF NOT EXISTS installations (
        name TEXT PRIMARY KEY,
        public_key TEXT NOT NULL UNIQUE,
        tunnel_port INTEGER NOT NULL UNIQUE,
        token_hash BLOB NOT NULL UNIQUE,
        gateway_token TEXT NOT NULL UNIQUE,
        prefix TEXT UNIQUE,
        revoked INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS used_prefixes (prefix TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class RequestError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status


def host_valid(value):
    if not isinstance(value, str) or len(value) > 253:
        return False
    labels = value.split(".")
    return len(labels) >= 2 and all(DNS_LABEL.fullmatch(label) for label in labels) and not labels[-1].isdigit()


def prefix_valid(value):
    return isinstance(value, str) and PREFIX.fullmatch(value) and value not in RESERVED


def public_key(value):
    key_type, key, *_ = value.strip().split()
    raw = base64.b64decode(key, validate=True)
    ed25519_header = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00 "
    if (key_type != "ssh-ed25519" or not raw.startswith(ed25519_header)
            or len(raw) != len(ed25519_header) + 32 or base64.b64encode(raw).decode() != key):
        raise ValueError("需要 OpenSSH ssh-ed25519 公钥")
    return f"{key_type} {key}"


def token_hash(token):
    return sha256(token.encode("ascii")).digest()


class Registry:
    def __init__(self, path, domain):
        if not host_valid(domain) or len(domain) > 220 or domain.endswith((".local", ".localhost")):
            raise ValueError("公网基域名无效")
        self.domain = domain
        self.path = path
        with self.database() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('domain', ?)", (domain,))
            if db.execute("SELECT value FROM settings WHERE name='domain'").fetchone()[0] != domain:
                raise ValueError("此登记库已配置其他公网基域名")

    @contextmanager
    def database(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def provision(self, name, key):
        if not NAME.fullmatch(name):
            raise ValueError("安装标识无效")
        ssh_key = public_key(key)
        token = secrets.token_urlsafe(32)
        gateway_token = secrets.token_urlsafe(32)
        with self.database(write=True) as db:
            assigned = {row[0] for row in db.execute("SELECT tunnel_port FROM installations")}
            port = next((port for port in TUNNEL_PORTS if port not in assigned), None)
            if port is None:
                raise ValueError("已无可分配端口")
            try:
                db.execute(
                    "INSERT INTO installations (name, public_key, tunnel_port, token_hash, gateway_token)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (name, ssh_key, port, token_hash(token), gateway_token),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("安装标识或 SSH 公钥重复") from exc
        return token, gateway_token, port

    def revoke(self, name):
        with self.database(write=True) as db:
            result = db.execute("UPDATE installations SET revoked = 1, prefix = NULL WHERE name = ?", (name,))
            if not result.rowcount:
                raise ValueError("安装不存在")

    def authorized_keys(self):
        with self.database() as db:
            rows = db.execute(
                "SELECT tunnel_port, public_key FROM installations WHERE revoked = 0 ORDER BY tunnel_port"
            ).fetchall()
        return "".join(
            f'restrict,port-forwarding,permitlisten="127.0.0.1:{row["tunnel_port"]}" {row["public_key"]}\n'
            for row in rows
        )

    def binding(self, token, method, prefix=None):
        if not TOKEN.fullmatch(token):
            raise RequestError(401, "安装凭据无效")
        with self.database(write=method != "GET") as db:
            row = db.execute(
                "SELECT name, prefix FROM installations WHERE token_hash = ? AND revoked = 0",
                (token_hash(token),),
            ).fetchone()
            if row is None:
                raise RequestError(401, "安装凭据无效")
            current = row["prefix"]
            if method == "PUT":
                if not prefix_valid(prefix):
                    raise RequestError(422, "域名前缀无效或已保留")
                if prefix != current:
                    try:
                        db.execute("INSERT INTO used_prefixes VALUES (?)", (prefix,))
                    except sqlite3.IntegrityError as exc:
                        raise RequestError(409, "此前缀已使用，请换一个") from exc
                    db.execute("UPDATE installations SET prefix = ? WHERE name = ?", (prefix, row["name"]))
                    current = prefix
            elif method == "DELETE" and current is not None:
                db.execute("UPDATE installations SET prefix = NULL WHERE name = ?", (row["name"],))
                current = None
        url = f"https://{current}.{self.domain}/" if current else None
        return {"domain": self.domain, "prefix": current, "url": url}

    def route(self, host):
        suffix = "." + self.domain
        if not host.endswith(suffix):
            raise RequestError(404, "入口不存在")
        prefix = host[:-len(suffix)]
        if not prefix_valid(prefix):
            raise RequestError(404, "入口不存在")
        with self.database() as db:
            row = db.execute(
                "SELECT tunnel_port, gateway_token FROM installations WHERE prefix = ? AND revoked = 0", (prefix,)
            ).fetchone()
        if row is None or row["tunnel_port"] not in TUNNEL_PORTS or not TOKEN.fullmatch(row["gateway_token"]):
            raise RequestError(404, "入口不存在")
        return {UPSTREAM_HEADER: f'127.0.0.1:{row["tunnel_port"]}', TOKEN_HEADER: row["gateway_token"]}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def log_message(self, *args):
        pass

    def single_header(self, name):
        values = self.headers.get_all(name, [])
        return values[0] if len(values) == 1 else ""

    def respond(self, status, response=None, headers=None):
        payload = json.dumps(response, ensure_ascii=False).encode() if response is not None else b""
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        if payload:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        if status != 204:
            self.send_header("Content-Length", str(len(payload)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def read_prefix(self):
        try:
            length = self.single_header("Content-Length")
            if (not re.fullmatch(r"[1-9][0-9]{0,2}", length) or int(length) > 256
                    or self.headers.get_all("Transfer-Encoding")
                    or self.single_header("Content-Type").split(";", 1)[0].strip() != "application/json"):
                raise ValueError()
            data = json.loads(self.rfile.read(int(length)))
            if not isinstance(data, dict) or data.keys() != {"prefix"}:
                raise ValueError()
            return data["prefix"]
        except (ValueError, TimeoutError) as exc:
            raise RequestError(422, "请求格式无效") from exc

    def dispatch(self):
        try:
            if self.command == "GET" and self.path == "/_route":
                headers = self.server.registry.route(self.single_header(HOST_HEADER))
                return self.respond(204, headers=headers)
            if self.path != "/v1/binding" or self.command not in {"GET", "PUT", "DELETE"}:
                raise RequestError(404, "入口不存在")
            scheme, _, token = self.single_header("Authorization").partition(" ")
            if scheme != "Bearer" or not TOKEN.fullmatch(token):
                raise RequestError(401, "安装凭据无效")
            prefix = self.read_prefix() if self.command == "PUT" else None
            return self.respond(200, self.server.registry.binding(token, self.command, prefix))
        except RequestError as exc:
            self.respond(exc.status, {"detail": str(exc)})
        except sqlite3.Error:
            self.respond(503, {"detail": "域名服务暂时不可用"})

    do_GET = do_PUT = do_DELETE = dispatch


class ControlServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, registry, port=CONTROL_PORT):
        self.registry = registry
        self.slots = BoundedSemaphore(64)
        super().__init__(("127.0.0.1", port), Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Disconnected clients and invalid HTTP should never log request data.
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--domain", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    provision = commands.add_parser("provision")
    provision.add_argument("name")
    provision.add_argument("--public-key", required=True, type=Path)
    provision.add_argument("--ssh-host", required=True)
    provision.add_argument("--ssh-port", type=int, default=22)
    provision.add_argument("--ssh-user", default="smart-home-tunnel")
    provision.add_argument("--ssh-host-key", required=True, type=Path)
    revoke = commands.add_parser("revoke")
    revoke.add_argument("name")
    commands.add_parser("authorized-keys")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        registry = Registry(args.database, args.domain)
        if args.command == "serve":
            with ControlServer(registry) as server:
                server.serve_forever()
        elif args.command == "provision":
            if (not host_valid(args.ssh_host) or not 1 <= args.ssh_port <= 65535
                    or not SSH_USER.fullmatch(args.ssh_user)):
                raise ValueError("SSH 地址、端口或专用账号名称无效")
            host_key = public_key(args.ssh_host_key.read_text())
            token, gateway_token, port = registry.provision(args.name, args.public_key.read_text())
            print(json.dumps({
                "control_url": f"https://connect.{registry.domain}",
                "control_token": token,
                "gateway_token": gateway_token,
                "ssh_host": args.ssh_host,
                "ssh_port": args.ssh_port,
                "ssh_user": args.ssh_user,
                "ssh_host_public_key": host_key,
                "tunnel_port": port,
            }, indent=2))
        elif args.command == "revoke":
            registry.revoke(args.name)
        else:
            sys.stdout.write(registry.authorized_keys())
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
