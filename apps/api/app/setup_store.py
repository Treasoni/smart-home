"""Local installer proof, administrator sessions and versioned cinema preferences."""
import asyncio
import hashlib
import json
import os
import secrets
from collections import deque
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from .database import connect
from .settings import PRIVATE, SERVICES

SESSION_SECONDS = 8 * 3600
PAIRING_SECONDS = 15 * 60


def _write_new(path: Path, content: bytes):
    # Never truncate existing files or follow a symlink in a shared bind mount.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(content)


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=2, maxmem=64*1024*1024)


def _exposable(name: str, value: str) -> bool:
    if name in PRIVATE:
        return False
    if name.endswith("_URL"):
        try:
            parsed = urlsplit(value)
            return not ("@" in parsed.netloc or parsed.query or parsed.fragment)
        except ValueError:
            return False
    return True


class SetupStore:
    def __init__(self, database: Path):
        self.database = database
        self.enabled = os.getenv("CINEMA_SETUP") == "1"
        self.bundled = self.enabled and os.getenv("CINEMA_BUNDLED") == "1"
        self.values: dict[str, str] = {}
        self.lock = asyncio.Lock()
        self.auth_lock = asyncio.Lock()
        self.claimed = False
        self.revision = 0
        self.sessions: dict[str, float] = {}
        self.failures: deque[float] = deque()
        if not self.enabled:
            return

        root = Path(os.environ.get("CINEMA_SETUP_DIR") or (str(database) + ".setup"))
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.pair_file = root / "pairing.txt"
        self.deadline = 0.0
        key = root / "settings.key"
        with connect(database) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS cinema_admin (
                id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL, verifier BLOB NOT NULL,
                revision INTEGER NOT NULL, preferences BLOB NOT NULL)""")
            row = db.execute("SELECT revision, preferences FROM cinema_admin WHERE id=1").fetchone()
        if not key.exists():
            if row:
                raise RuntimeError("缺少原 settings.key，请恢复与数据库配套的密钥")
            _write_new(key, Fernet.generate_key())
        try:
            self.box = Fernet(key.read_bytes())
            if row:
                self.values = json.loads(self.box.decrypt(row["preferences"]))
                self.revision = row["revision"]
                self.claimed = True
        except (ValueError, InvalidToken):
            raise RuntimeError("无法读取影院配置，请核对 settings.key 与数据库备份") from None
        if self.claimed:
            self.pair_file.unlink(missing_ok=True)
        else:
            self.refresh_code()

    def refresh_code(self):
        if self.claimed or not self.enabled or self.deadline > monotonic():
            return
        # A supplied installer secret is accepted only in the first window.
        supplied = os.getenv("CINEMA_PAIRING_CODE", "") if not self.deadline else ""
        code = supplied if len(supplied) >= 16 and supplied.isascii() else secrets.token_hex(8).upper()
        self.pair_file.unlink(missing_ok=True)
        _write_new(self.pair_file, (code + "\n").encode())
        self.code = code
        self.deadline = monotonic() + PAIRING_SECONDS

    def valid(self, token: str) -> bool:
        return bool(token and self.sessions.get(token, 0) > monotonic())

    def _encrypted(self, values):
        return self.box.encrypt(json.dumps(values, ensure_ascii=False).encode())

    async def identify(self, password: str, code: str | None) -> str:
        async with self.auth_lock:
            now = monotonic()
            while self.failures and self.failures[0] < now - 60:
                self.failures.popleft()
            if len(self.failures) >= 8:
                raise HTTPException(429, "尝试次数过多，请等一分钟再试")
            if code is not None:
                if self.claimed:
                    raise HTTPException(409, "管理员已创建，请直接登录")
                if not 10 <= len(password) <= 128 or not password.strip():
                    raise HTTPException(422, "管理员密码请使用 10 至 128 个字符")
                self.refresh_code()
                if not secrets.compare_digest(code.strip().encode(), self.code.encode()):
                    self.failures.append(now)
                    raise HTTPException(403, "配对码不正确或已过期，请重新打开 pairing.txt")
                salt = secrets.token_bytes(16)
                verifier = await asyncio.to_thread(_derive, password, salt)
                with connect(self.database) as db:
                    saved = db.execute("INSERT OR IGNORE INTO cinema_admin VALUES(1, ?, ?, 0, ?)",
                                       (salt, verifier, self._encrypted({})))
                if not saved.rowcount:
                    raise HTTPException(409, "管理员已创建，请直接登录")
                self.claimed = True
                self.code = ""
                self.pair_file.unlink(missing_ok=True)
            else:
                with connect(self.database) as db:
                    row = db.execute("SELECT salt, verifier FROM cinema_admin WHERE id=1").fetchone()
                if not row or not secrets.compare_digest(
                    await asyncio.to_thread(_derive, password, row["salt"]), row["verifier"]
                ):
                    self.failures.append(now)
                    raise HTTPException(401, "管理员密码不正确")
            self.failures.clear()
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
            if len(self.sessions) >= 16:
                del self.sessions[next(iter(self.sessions))]
            token = secrets.token_urlsafe(32)
            self.sessions[token] = now + SESSION_SECONDS
            return token

    def effective(self):
        return {name: self.values.get(name, os.getenv(name, ""))
                for fields in SERVICES.values() for name in fields}

    def public(self):
        values = self.effective()
        return {
            "values": {k: v for k, v in values.items() if v and _exposable(k, v)},
            "secrets": sorted(k for k, v in values.items() if v and k in PRIVATE),
            "inherited": [name for name, fields in SERVICES.items()
                          if any(k not in self.values and values[k] for k in fields)],
            "revision": self.revision, "bundled": self.bundled,
            "lan_port": os.environ.get("CINEMA_LAN_PORT", "8090"),
            "openlist_port": os.environ.get("CINEMA_OPENLIST_PORT", "8444"),
        }

    def save(self, changes: dict[str, str]):
        # Explicit empty overrides keep a disabled environment integration disabled.
        values = self.values | changes
        with connect(self.database) as db:
            result = db.execute("""UPDATE cinema_admin SET preferences=?, revision=revision+1
                                   WHERE id=1 AND revision=?""", (self._encrypted(values), self.revision))
            if not result.rowcount:
                raise HTTPException(409, "配置已更改，请刷新后再试")
        self.values = values
        self.revision += 1
