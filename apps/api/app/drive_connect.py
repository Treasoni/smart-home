"""Installation-managed 115 and Quark authorizations. No browser-supplied endpoints."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from . import cloud_oauth, managed_openlist, quark_local, quark_oauth
from .database import connect
from .setup_store import SetupStore

router = APIRouter(include_in_schema=False)
_INVALID = "授权记录不可用，请重新连接网盘"


def _digest(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


def _random_id() -> str:
    return "cinema_" + secrets.token_urlsafe(32)


def _app_id() -> str:
    value = os.getenv("CINEMA_115_APP_ID", "")
    return value if re.fullmatch(r"[0-9]{1,32}", value) and int(value) > 0 else ""


class DriveConnect:
    """One configured device flow. Persist before mount creation so recovery is idempotent."""

    def __init__(self, store: SetupStore, drive: str):
        self.store = store
        self.drive = drive
        self.app_id = _app_id() if store.bundled and drive == "115" else ""
        self.partner = quark_oauth.load() if store.bundled and drive == "quark" else None
        # A missing or invalid partner file must never silently change the login mechanism.
        self.local = (store.bundled and drive == "quark" and "CINEMA_QUARK_CONFIG_FILE" not in os.environ
                      and os.getenv("CINEMA_QUARK_LOCAL") == "1")
        self.host = "115.com" if self.app_id else ""
        self.service_host = ""
        self.binding = ""
        self.refresh_lock = asyncio.Lock()
        self.provision_lock = asyncio.Lock()
        if self.app_id:
            self.binding = self.app_id
        elif self.partner:
            p = self.partner
            self.host = urlsplit(p.verification_origin).netloc
            self.service_host = urlsplit(p.token_endpoint).netloc
            # Never forward a saved grant to a different issuer, application or permission set.
            self.binding = json.dumps([p.client_id, p.device_endpoint, p.token_endpoint, p.verification_origin, p.scope])
        elif self.local:
            self.host = "pan.quark.cn"
            self.binding = quark_local.BINDING
        if self.binding:
            with connect(store.database) as db:
                db.execute("""CREATE TABLE IF NOT EXISTS cinema_drive_grants (
                    id INTEGER PRIMARY KEY, drive TEXT NOT NULL, issuer BLOB NOT NULL,
                    handle BLOB UNIQUE NOT NULL, payload BLOB NOT NULL)""")

    def status(self) -> dict:
        enabled = bool(self.binding and self.store.claimed)
        result = {"available": enabled, "host": self.host, "managed": managed_openlist.managed(self.store),
                  "resumable": enabled and self._row() is not None}
        if self.service_host:
            result["service_host"] = self.service_host
        if self.local:
            result["local"] = True
        return result

    def require(self):
        if not self.binding or not self.store.claimed:
            raise HTTPException(422, "此安装未启用该网盘的统一扫码，请使用已有连接")

    async def start(self):
        self.require()
        if self.local:
            return await quark_local.start()
        if self.partner:
            return await quark_oauth.start(self.partner)
        return await cloud_oauth.start("115", self.app_id, "")

    async def poll(self, challenge: cloud_oauth.Challenge):
        self.require()
        if challenge.drive != self.drive:
            raise HTTPException(410, _INVALID)
        if self.local:
            return await quark_local.poll(challenge)
        if self.partner:
            return await quark_oauth.poll(self.partner, challenge)
        return await cloud_oauth.poll(challenge)

    def _row(self, handle: str = ""):
        self.require()
        with connect(self.store.database) as db:
            params = [self.drive, _digest(self.binding)]
            sql = "SELECT payload FROM cinema_drive_grants WHERE drive=? AND issuer=?"
            if handle:
                sql += " AND handle=?"
                params.append(_digest(handle))
            return db.execute(sql + " ORDER BY id DESC LIMIT 1", params).fetchone()

    def _load(self, handle: str = "") -> dict:
        row = self._row(handle)
        if row:
            try:
                entry = json.loads(self.store.box.decrypt(row["payload"]))
                if (entry["drive"] == self.drive and entry["issuer"] == self.binding
                        and (not handle or secrets.compare_digest(handle, entry["handle"]))):
                    return entry
            except (InvalidToken, ValueError, KeyError, TypeError, RecursionError):
                raise HTTPException(503, "请核对网盘授权记录和配套密钥") from None
        raise HTTPException(410, _INVALID)

    def _save(self, entry: dict):
        with connect(self.store.database) as db:
            db.execute("""INSERT INTO cinema_drive_grants(drive, issuer, handle, payload)
                VALUES (?,?,?,?) ON CONFLICT(handle) DO UPDATE SET payload=excluded.payload""",
                (self.drive, _digest(self.binding), _digest(entry["handle"]),
                 self.store.box.encrypt(json.dumps(entry).encode())))

    def _addition(self, entry: dict) -> dict | None:
        if not self.partner:
            # Only OpenList renews 115 tokens. A previously mounted drive never receives stale credentials.
            if entry["confirmed"]:
                return None
            return {"root_folder_id": "0", "limit_rate": 1, "page_size": 200, **entry["tokens"]}
        return {
            "root_folder_id": "0", "order_by": "none", "order_direction": "asc",
            "use_online_api": True, "api_url_address": "http://api:8000/internal/quark/refresh",
            "access_token": entry["tokens"]["access_token"], "refresh_token": entry["handle"],
            "app_id": self.partner.client_id, "sign_key": self.partner.sign_key,
        }

    async def provision(self, admin: str, challenge=None, tokens: dict | None = None) -> str:
        self.require()
        if self.local:
            async with self.provision_lock:
                return await self._local_mount(admin, challenge, tokens)
        if challenge is None:
            entry = self._load()
        else:
            if challenge.drive != self.drive or not tokens:
                raise HTTPException(410, _INVALID)
            entry = {
                "drive": self.drive, "issuer": self.binding, "confirmed": False,
                "handle": _random_id(), "remark": _random_id(),
                "path": f"/cinema-{self.drive}-{secrets.token_hex(5)}",
                "tokens": {k: cloud_oauth._field(tokens, k, cloud_oauth._TOKEN.pattern)
                           for k in ("access_token", "refresh_token")},
            }
            self._save(entry)
        async with self.provision_lock:
            # A concurrent resume may already have confirmed this exact grant.
            entry = self._load(entry["handle"])
            await managed_openlist.ensure_drive_mount(
                admin, self.drive, entry["path"], entry["remark"], self._addition(entry),
                allow_create=not entry["confirmed"],
            )
            if not entry["confirmed"]:
                # The driver may have rotated the grant during creation.
                entry = self._load(entry["handle"])
                entry["confirmed"] = True
                if not self.partner:
                    entry.pop("tokens")
                self._save(entry)
        return entry["path"]

    async def _local_mount(self, admin: str, challenge, tokens: dict | None) -> str:
        # One encrypted map per installation. Never copy the Quark session into SQLite.
        # A different account gets a separate root so old readers keep their old scope.
        record = self._load() if self._row() else {
            "drive": self.drive, "issuer": self.binding, "handle": _random_id(), "accounts": {},
        }
        accounts = record["accounts"]
        cookie = None
        if challenge is not None:
            if (challenge.drive != self.drive or challenge.verifier != self.binding
                    or challenge.code or not tokens or not tokens.get("cookie")):
                raise HTTPException(410, _INVALID)
            cookie = tokens["cookie"]
            uid = managed_openlist.quark_uid(cookie)
        elif not tokens and "current" in record:
            uid = record["current"]
        else:
            raise HTTPException(410, _INVALID)

        if uid in accounts:
            mount = accounts[uid]
            try:
                await managed_openlist.ensure_local_quark(
                    admin, mount["path"], mount["remark"], cookie, allow_create=False, expected_uid=uid,
                )
                if uid != record.get("current"):
                    record["current"] = uid
                    self._save(record)
                return mount["path"]
            except HTTPException as exc:
                # A removed mount must never be re-created under its old reader accounts.
                if exc.status_code != 410 or not cookie:
                    raise

        if not cookie:
            raise HTTPException(410, _INVALID)
        mount = {"path": f"/cinema-quark-local-{secrets.token_hex(5)}", "remark": _random_id()}
        accounts[uid] = mount
        record["current"] = uid
        # Save the intended identity before writing. A lost reply can be reconciled
        # on resume without saving the cookie or issuing the creation twice.
        self._save(record)
        await managed_openlist.ensure_local_quark(
            admin, mount["path"], mount["remark"], cookie, allow_create=True, expected_uid=uid,
        )
        return mount["path"]

    async def refresh(self, handle: str) -> str:
        if not self.partner:
            raise HTTPException(410, _INVALID)
        before = self._load(handle)
        async with self.refresh_lock:
            current = self._load(handle)
            if before["tokens"] == current["tokens"]:
                tokens = await quark_oauth.refresh(self.partner, current["tokens"]["refresh_token"])
                current = self._load(handle)
                current["tokens"] = tokens
                self._save(current)
            return current["tokens"]["access_token"]


@router.get("/internal/quark/refresh")
async def refresh(request: Request):
    # QuarkOpen uses GET and may log the refresh reference. Use a random local reference only.
    params = request.query_params
    handle = params.get("refresh_ui", "")
    if (request.headers.get("host") != "api:8000" or "origin" in request.headers
            or any(k.startswith(("forwarded", "x-forwarded-")) for k in request.headers)
            or len(params.multi_items()) != 3 or params.get("server_use") != "true"
            or params.get("driver_txt") != "quarkyun_oa" or not re.fullmatch(r"cinema_[A-Za-z0-9_-]{43}", handle)):
        raise HTTPException(404)
    try:
        access = await request.app.state.drive_connect["quark"].refresh(handle)
    except HTTPException:
        raise HTTPException(403, "无法刷新网盘授权") from None
    return JSONResponse({"access_token": access, "refresh_token": handle, "text": ""},
                        headers={"Cache-Control": "no-store"})
