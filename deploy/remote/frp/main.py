"""Loopback-only provisioning, Caddy authorization and frps plugin for the combined hub."""

import argparse
import base64
from collections import OrderedDict
from contextlib import closing, contextmanager
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import sys
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict


PREFIX = re.compile(r"[a-z0-9][a-z0-9-]{1,30}[a-z0-9]")
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
RESERVED = {
    "www", "admin", "api", "setup", "connect", "login", "auth", "mail", "portal", "devices",
    "app", "ns1", "ns2", "tls", "frps", "provision", "root", "status", "support", "localhost",
}
GATEWAY = "X-Smart-Home-Gateway-Token"
LOOKUP = """
    SELECT d.id, d.serial, d.local_port, a.tunnel_hash, a.gateway_token, n.name
      FROM devices d JOIN device_access a ON a.device_id=d.id
      LEFT JOIN names n ON n.device_id=d.id AND n.status='active'
     WHERE a.revoked=0 AND """
BASE = Path(__file__).resolve().parent


def digest(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise HTTPException(401, "设备凭据无效")
    return sha256(value.encode("ascii")).hexdigest()


def valid(name):
    return isinstance(name, str) and PREFIX.fullmatch(name) and name not in RESERVED


class Registry:
    def __init__(self, path, domain, server, cooldown=7):
        self.path = path
        self.domain = domain
        self.server = server
        parent = server.removeprefix("frps.")
        if (not re.fullmatch(rf"{LABEL}(?:\.{LABEL})+", parent) or server != "frps." + parent
                or domain not in {parent, "devices." + parent} or len(domain) > 220
                or parent.endswith((".local", ".localhost")) or parent.split(".")[-1].isdigit()
                or not 0 <= cooldown <= 365):
            raise ValueError("公网配置无效")
        self.control = "https://provision." + parent
        self.cooldown = f"-{cooldown} days"
        with self.database() as db:
            db.executescript((BASE / "schema.sql").read_text())
            db.execute("INSERT OR IGNORE INTO settings VALUES ('domain',?)", (domain,))
            if db.execute("SELECT value FROM settings WHERE key='domain'").fetchone()[0] != domain:
                raise ValueError("登记库与基域名不符")

    @contextmanager
    def database(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def codes(self, kind, count, output, serial=None):
        if (kind not in ("factory", "self") or not 1 <= count <= 1000 or
                (serial is not None and (count != 1 or not re.fullmatch("[a-zA-Z0-9_-]{3,64}", serial)))):
            raise ValueError("请检查类型、数量和编号")
        output.mkdir(mode=0o700)
        with self.database(True) as db:
            for _ in range(count):
                number = serial or kind + "-" + secrets.token_hex(10)
                if db.execute("SELECT 1 FROM devices WHERE serial=?", (number,)).fetchone():
                    raise ValueError("编号已登记")
                code = kind[0].upper() + base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=")
                db.execute("INSERT INTO activation_codes(code_hash,serial,kind) VALUES (?,?,?)",
                           (sha256(code.encode()).hexdigest(), number, kind))
                path = output / (number + ".txt")
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
                    stream.write("-".join(code[i:i+5] for i in range(0, len(code), 5)) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())

    def _config(self, device, gateway, frp_token, server_ca):
        if (not re.fullmatch("[a-zA-Z0-9_-]{43,128}", frp_token)
                or not re.fullmatch(r"-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+-----END CERTIFICATE-----\n", server_ca)):
            raise ValueError("无效的隧道配置")
        config = dict(transport="frp", domain=self.domain, device_id=device, control_url=self.control,
                      gateway_token=gateway, frp_token=frp_token,
                      server_addr=self.server, server_port=7000, server_ca=server_ca)
        if len(json.dumps(config)) + 128 >= 4096:
            raise ValueError("预配文件过大")
        return config

    def _create(self, db, serial, claim, tunnel, frp_token, server_ca):
        device = "dev_" + secrets.token_hex(16)
        gateway = secrets.token_urlsafe(32)
        config = self._config(device, gateway, frp_token, server_ca)
        db.execute("INSERT INTO devices (id,serial,claim_code_hash,local_port) VALUES (?,?,?,8081)",
                   (device, serial, digest(claim)))
        db.execute("INSERT INTO device_access (device_id,tunnel_hash,gateway_token) VALUES (?,?,?)",
                   (device, digest(tunnel), gateway))
        return config

    def issue(self, serial, frp_token, server_ca):
        if not re.fullmatch("[a-zA-Z0-9_-]{3,64}", serial):
            raise ValueError("无效的设备编号")
        claim, tunnel = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.database(True) as db:
            if db.execute("SELECT 1 FROM activation_codes WHERE serial=?", (serial,)).fetchone():
                raise sqlite3.IntegrityError("编号已保留")
            return dict(self._create(db, serial, claim, tunnel, frp_token, server_ca),
                        control_token=claim, tunnel_token=tunnel)

    def activate(self, code, claim, tunnel, frp_token, server_ca):
        if not re.fullmatch("[FS][A-Z2-7]{26}", code) or claim == tunnel:
            raise HTTPException(401)
        control_hash, tunnel_hash = digest(claim), digest(tunnel)
        with self.database(True) as db:
            row = db.execute("SELECT serial,device_id FROM activation_codes WHERE code_hash=? AND revoked=0",
                             (sha256(code.encode()).hexdigest(),)).fetchone()
            if not row:
                raise HTTPException(401)
            if row["device_id"]:
                # A lost response may only be recovered by the same installation.
                saved = db.execute(LOOKUP + "d.id=? AND d.claim_code_hash=?",
                                   (row["device_id"], control_hash)).fetchone()
                if not saved or not hmac.compare_digest(saved["tunnel_hash"], tunnel_hash):
                    raise HTTPException(401)
                return self._config(saved["id"], saved["gateway_token"], frp_token, server_ca)
            if (db.execute("SELECT 1 FROM devices WHERE claim_code_hash=?", (control_hash,)).fetchone()
                    or db.execute("SELECT 1 FROM device_access WHERE tunnel_hash=?", (tunnel_hash,)).fetchone()):
                raise HTTPException(401)
            config = self._create(db, row["serial"], claim, tunnel, frp_token, server_ca)
            db.execute("UPDATE activation_codes SET device_id=? WHERE serial=?", (config["device_id"], row["serial"]))
            return config

    def status(self, serial):
        with self.database() as db:
            code = db.execute("SELECT revoked,device_id FROM activation_codes WHERE serial=?", (serial,)).fetchone()
            if code and (code["revoked"] or not code["device_id"]):
                return "revoked" if code["revoked"] else "pending"
            row = db.execute(LOOKUP + "d.serial=?", (serial,)).fetchone()
            if row:
                return "bound" if row["name"] else "activated"
            return "revoked" if db.execute("SELECT 1 FROM devices WHERE serial=?", (serial,)).fetchone() else "unknown"

    @staticmethod
    def release(db, device):
        db.execute("UPDATE names SET status='released', released_at=datetime('now') "
                   "WHERE device_id=? AND status='active'", (device,))

    def revoke(self, serial):
        with self.database(True) as db:
            changed = db.execute("UPDATE activation_codes SET revoked=1 WHERE serial=? AND revoked=0", (serial,))
            row = db.execute(LOOKUP + "d.serial=?", (serial,)).fetchone()
            if not row and changed.rowcount:
                return
            if not row:
                raise ValueError("没有已开通的设备")
            self.release(db, row["id"])
            db.execute("UPDATE device_access SET revoked=1 WHERE device_id=?", (row["id"],))

    def binding(self, token, method, prefix=None, *, serial=None, device=None, manual=False):
        fingerprint = digest(token)
        with self.database(method != "GET") as db:
            row = db.execute(LOOKUP + "d.claim_code_hash=?", (fingerprint,)).fetchone()
            if (not row or (serial is not None and row["serial"] != serial)
                    or (device is not None and row["id"] != device)):
                raise HTTPException(401, "设备凭据无效")
            current = row["name"]
            if method == "DELETE":
                self.release(db, row["id"])
                current = None
            elif method in ("PUT", "claim", "rename"):
                if not valid(prefix):
                    raise HTTPException(422, "名字无效或已保留")
                if method == "rename" and not current:
                    raise HTTPException(404, "设备尚未绑定域名")
                if method == "claim" and current and prefix != current:
                    raise HTTPException(409, "已绑定，请使用改名接口")
                if prefix != current:
                    # An old printed QR must never become another household's address.
                    if db.execute(
                        "SELECT 1 FROM names WHERE name=? AND (device_id!=? OR status='active' "
                        "OR datetime(released_at)>datetime('now',?)) LIMIT 1",
                        (prefix, row["id"], self.cooldown),
                    ).fetchone():
                        raise HTTPException(409, "名字已占用或尚在冷却期")
                    count = db.execute("SELECT COUNT(*) FROM names WHERE device_id=? "
                                       "AND created_at>datetime('now','-24 hours')", (row["id"],)).fetchone()[0]
                    if count >= 5:
                        raise HTTPException(429, "今天更换次数过多")
                    self.release(db, row["id"])
                    db.execute("UPDATE devices SET owner_id=id WHERE id=?", (row["id"],))
                    db.execute("INSERT INTO names (name,device_id,owner_id) VALUES (?,?,?)",
                               (prefix, row["id"], row["id"]))
                    current = prefix
            host = f"{current}.{self.domain}" if current else None
            if manual:
                if method == "DELETE":
                    return {"released": row["id"]}
                if not current:
                    raise HTTPException(404, "尚未绑定")
                return dict(device_id=row["id"], subdomain=current, domain=host, server_addr=self.server,
                            server_port=7000, local_port=row["local_port"])
            return dict(domain=self.domain, prefix=current, url=f"https://{host}/" if host else None)

    def route(self, host):
        name, _, domain = host.partition(".")
        if domain != self.domain or not valid(name):
            raise HTTPException(404)
        with self.database() as db:
            row = db.execute(LOOKUP + "n.name=?", (name,)).fetchone()
        if not row or not TOKEN.fullmatch(row["gateway_token"]):
            raise HTTPException(404)
        return row["gateway_token"]

    def permit(self, op, content):
        if op not in ("Login", "NewProxy") or not isinstance(content, dict):
            return False
        login = content if op == "Login" else content.get("user")
        if not isinstance(login, dict) or not isinstance(login.get("metas"), dict):
            return False
        device = login.get("user")
        if not isinstance(device, str) or not re.fullmatch("dev_[a-f0-9]{32}", device):
            return False
        proof = login["metas"].get("device_token")
        if not isinstance(proof, str) or not TOKEN.fullmatch(proof):
            return False
        with self.database() as db:
            row = db.execute(LOOKUP + "d.id=?", (device,)).fetchone()
        if not row or not row["name"] or not hmac.compare_digest(row["tunnel_hash"], digest(proof)):
            return False
        if op == "Login":
            return content.get("client_id", device) == device
        return (content.get("proxy_name") == device + ".web" and content.get("proxy_type") == "http"
                and content.get("subdomain") == row["name"]
                and not any(content.get(key) for key in (
                    "custom_domains", "locations", "group", "group_key", "remote_port", "host_header_rewrite",
                    "http_user", "http_pwd", "headers", "response_headers", "route_by_http_user",
                )))


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    prefix: str


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    serial: str
    claim_code: str
    name: str


class Rename(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    new_name: str


class Activation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    control_token: str
    tunnel_token: str


def create_app(registry=None, activation_config=None):
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    registry = registry or from_env(os.environ)
    # Caddy overwrites this header, never trust the caller's forwarding chain.
    failures = OrderedDict()

    @api.middleware("http")
    async def protect(request: Request, call_next):
        public = request.url.path.startswith("/v1/")
        if public:
            source = request.headers.get("X-Device-Source", "")
            bucket = int(time.monotonic() // 60)
            if failures.get((source, bucket), 0) >= 15:
                return Response(status_code=429, headers={"Retry-After": "60"})
        result = await call_next(request)
        if public and result.status_code in (401, 403, 422):
            key = (source, bucket)
            failures[key] = failures.get(key, 0) + 1
            if len(failures) > 4096:
                failures.popitem(last=False)
        result.headers["Cache-Control"] = "no-store"
        return result

    @api.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "请求格式无效"}, status_code=422)

    @api.exception_handler(sqlite3.Error)
    async def unavailable(request, exc):
        return Response(status_code=503)

    def bearer(request):
        values = request.headers.getlist("authorization")
        if len(values) != 1 or not values[0].startswith("Bearer "):
            raise HTTPException(401)
        return values[0][7:]

    @api.post("/v1/devices/activate")
    def activate(request: Request, data: Activation):
        try:
            token, cert = activation_config or (os.environ["FRP_TOKEN"], (BASE / "frps.crt").read_text())
            return registry.activate(bearer(request), data.control_token, data.tunnel_token, token, cert)
        except (KeyError, OSError, ValueError):
            raise HTTPException(503) from None

    @api.get("/v1/binding")
    @api.delete("/v1/binding")
    def read_or_remove(request: Request):
        return registry.binding(bearer(request), request.method)

    @api.put("/v1/binding")
    def bind(request: Request, data: Binding):
        return registry.binding(bearer(request), "PUT", data.prefix)

    @api.post("/v1/devices/claim", status_code=201)
    def claim(data: Claim):
        return registry.binding(data.claim_code, "claim", data.name, serial=data.serial, manual=True)

    @api.get("/v1/devices/{serial}/config")
    def config(request: Request, serial: str):
        return registry.binding(request.headers.get("X-Claim-Code"), "GET", serial=serial, manual=True)

    @api.post("/v1/devices/{device}/rename")
    def rename(request: Request, device: str, data: Rename):
        return registry.binding(request.headers.get("X-Claim-Code"), "rename", data.new_name, device=device, manual=True)

    @api.delete("/v1/devices/{device}/name")
    def release(request: Request, device: str):
        return registry.binding(request.headers.get("X-Claim-Code"), "DELETE", device=device, manual=True)

    @api.get("/tls/ask")
    def ask(domain: str):
        if domain != registry.control.removeprefix("https://"):
            registry.route(domain)
        # When migrating DNS, do not burn ACME retries on mixed or stale answers.
        target = os.environ.get("PUBLIC_IPV4")
        if target:
            try:
                answers = {item[4][0] for item in socket.getaddrinfo(domain + ".", 443, type=socket.SOCK_STREAM)}
            except OSError:
                raise HTTPException(503) from None
            if answers != {target}:
                raise HTTPException(403)
        return Response(status_code=204)

    @api.get("/_route")
    def route(request: Request):
        host = request.headers.get("X-Smart-Home-Original-Host", "")
        return Response(status_code=204, headers={GATEWAY: registry.route(host)})

    @api.post("/_frps")
    def plugin(op: str, payload: dict):
        if payload.get("op") == op and registry.permit(op, payload.get("content")):
            return {"reject": False, "unchange": True}
        return {"reject": True, "reject_reason": "device or proxy is not authorized"}

    return api


def from_env(env):
    if env["FRPS_PORT"] != "7000":
        raise ValueError("frps 端口不一致")
    return Registry(env["DB_PATH"], env["BASE_DOMAIN"], env["FRPS_ADDR"], int(env.get("COOLDOWN_DAYS", 7)))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("init", "issue", "revoke", "codes", "status"))
    parser.add_argument("serial", nargs="?")
    parser.add_argument("--kind", choices=("factory", "self"))
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.action == "codes" and not (args.kind and args.output_dir):
        parser.error("需要 --kind 和 --output-dir")
    if args.action not in ("init", "codes") and not args.serial:
        parser.error("需要安装编号")
    if args.action == "issue" and sys.stdout.isatty():
        parser.error("请将配置管道传入中枢或重定向到受保护文件")
    config = dict(line.split("=", 1) for line in (BASE / "provision-api.env").read_text().splitlines()
                  if line and not line.startswith("#"))
    reg = from_env(config)
    if args.action == "issue":
        try:
            result = reg.issue(args.serial, config["FRP_TOKEN"], (BASE / "frps.crt").read_text())
        except sqlite3.IntegrityError:
            parser.error("安装编号已存在，请勿覆盖其他设备")
        print(json.dumps(result))
    elif args.action == "revoke":
        reg.revoke(args.serial)
    elif args.action == "codes":
        try:
            reg.codes(args.kind, args.count, args.output_dir, args.serial)
        except (OSError, sqlite3.Error, ValueError):
            parser.error("生成失败，请弃用本次输出，检查目录、数量与编号")
    elif args.action == "status":
        print(reg.status(args.serial))
