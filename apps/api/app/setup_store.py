"""First-run policy, administrator sessions and versioned cinema preferences."""
import asyncio
import hashlib
import json
import os
import secrets
from collections import deque
from pathlib import Path
from time import monotonic

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from .database import connect

SESSION_SECONDS = 8 * 3600
PAIRING_SECONDS = 15 * 60


def _write_new(path: Path, content: bytes):
    # Never truncate existing files or follow a symlink in a shared bind mount.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(content)


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=2, maxmem=64*1024*1024)


class SetupStore:
    def __init__(self, database: Path):
        self.database = database
        self.enabled = os.getenv("CINEMA_SETUP") == "1"
        self.box_mode = os.getenv("SMART_HOME_BOX") == "1"
        self.combined = os.getenv("SMART_HOME_COMBINED") == "1"
        if self.combined and not self.box_mode:
            raise RuntimeError("合装影视墙需要同时启用 SMART_HOME_BOX")
        self.values: dict[str, str] = {}
        self.lock = asyncio.Lock()
        self.auth_lock = asyncio.Lock()
        self.claimed = False
        self.revision = 0
        self.sessions: dict[str, tuple[float, bytes]] = {}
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
        self.claim_marker = database.parent / ".cinema-claimed" if os.getenv("SMART_HOME_UPDATES") == "1" else None
        if not row and self.claim_marker and self.claim_marker.exists():
            raise RuntimeError("影视管理员记录缺失，请检查原数据卷")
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
        if self.claimed or self.box_mode:
            self.pair_file.unlink(missing_ok=True)
        else:
            self.refresh_code()

    def refresh_code(self):
        if self.box_mode or self.claimed or not self.enabled or self.deadline > monotonic():
            return
        # A supplied installer secret is accepted only in the first window.
        supplied = os.getenv("CINEMA_PAIRING_CODE", "") if not self.deadline else ""
        code = supplied if len(supplied) >= 16 and supplied.isascii() else secrets.token_hex(8).upper()
        self.pair_file.unlink(missing_ok=True)
        _write_new(self.pair_file, (code + "\n").encode())
        self.code = code
        self.deadline = monotonic() + PAIRING_SECONDS

    def valid(self, token: str, *, home_session: str | None = None) -> bool:
        session = self.sessions.get(token)
        if not session or session[0] <= monotonic():
            return False
        # Pending background operations carry only the already verified cinema session.
        if self.combined and home_session is not None:
            return bool(home_session) and session[1] == hashlib.sha256(home_session.encode()).digest()
        return True

    def _encrypted(self, values):
        return self.box.encrypt(json.dumps(values, ensure_ascii=False).encode())

    async def identify(self, password: str, *, claim: bool, code: str | None, home_session: str) -> str:
        async with self.auth_lock:
            now = monotonic()
            while self.failures and self.failures[0] < now - 60:
                self.failures.popleft()
            if len(self.failures) >= 8:
                raise HTTPException(429, "尝试次数过多，请等一分钟再试")
            if claim:
                if self.claimed:
                    raise HTTPException(409, "管理员已创建，请直接登录")
                if not 10 <= len(password) <= 128 or not password.strip():
                    raise HTTPException(422, "管理员密码请使用 10 至 128 个字符")
                if not self.box_mode:
                    self.refresh_code()
                    if not code or not secrets.compare_digest(code.strip().encode(), self.code.encode()):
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
                if self.claim_marker:
                    _write_new(self.claim_marker, b"1")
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
            self.sessions = {k: v for k, v in self.sessions.items() if v[0] > now}
            if len(self.sessions) >= 16:
                del self.sessions[next(iter(self.sessions))]
            token = secrets.token_urlsafe(32)
            binding = hashlib.sha256(home_session.encode()).digest() if self.combined else b""
            self.sessions[token] = (now + SESSION_SECONDS, binding)
            return token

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
