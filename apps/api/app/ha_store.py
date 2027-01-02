"""One local HA connection. Never send the stored token to a different origin."""

import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field

from .ha_client import Device, Entity, HAError, Snapshot


class HAState(BaseModel):
    installation: Literal["bundled", "existing", "skip"] | None = Field(default=None, exclude_if=lambda v: v is None)
    config_version: int = Field(default=0, ge=0)
    url: str | None = None
    version: str | None = None
    status: Literal["unconfigured", "connected", "offline", "auth_failed", "error"] = "unconfigured"
    last_sync: str | None = None
    last_attempt: str | None = None
    error: str | None = None
    devices: list[Device] = Field(default_factory=list)
    entities: list[Entity] = Field(default_factory=list)


def binding_key(item: Entity) -> tuple[str, str] | None:
    # entity_id can be renamed or reused by a different physical device.
    if item.device_id:
        return ("device", item.device_id)
    if item.registry_id:
        return ("entity", item.registry_id)
    return None


def binding_keys(item: Entity) -> tuple[tuple[str, str], ...]:
    """An attached entity may belong to a legacy device OR its own channel."""
    key = binding_key(item)
    if not key:
        return ()
    if item.device_id and item.channel_id:
        return (key, ("entity", item.channel_id))
    return (key,)


def _cipher(path: Path, *, create: bool) -> Fernet:
    key = path.with_name(path.name + ".ha.key")
    try:
        if create:
            try:
                fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(Fernet.generate_key())
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(key, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o077):
                raise ValueError
            return Fernet(stream.read(64))
    except (OSError, ValueError):
        raise HAError("error", "本地密钥不可用，请检查密钥文件和权限。") from None


def encrypt(path: Path, url: str, token: str) -> bytes:
    return _cipher(path, create=True).encrypt(f"{url}\n{token}".encode())


def decrypt(path: Path, url: str, encrypted: bytes) -> str:
    try:
        raw = _cipher(path, create=False).decrypt(encrypted).decode()
        origin, _, token = raw.partition("\n")
        if origin != url or not token:
            raise InvalidToken
        return token
    except (InvalidToken, ValueError, TypeError):
        raise HAError("error", "无法读取已保存的令牌，请重新配置连接。") from None


def config(db: sqlite3.Connection) -> sqlite3.Row:
    return db.execute(
        "SELECT revision, config_version, url, encrypted_token, status, last_sync FROM ha_connection WHERE id = 1"
    ).fetchone()


def read(db: sqlite3.Connection) -> HAState:
    row = db.execute(
        """SELECT config_version, url, status, last_sync, last_attempt, error, snapshot
           FROM ha_connection WHERE id = 1"""
    ).fetchone()
    if row["url"] is None:
        mode = os.getenv("SMART_HOME_HA_MODE")
        return HAState(installation=mode if mode in ("bundled", "existing", "skip") else None)
    snapshot = Snapshot.model_validate_json(row["snapshot"])
    return HAState(
        config_version=row["config_version"], url=row["url"], status=row["status"], last_sync=row["last_sync"],
        last_attempt=row["last_attempt"], error=row["error"], version=snapshot.version,
        devices=snapshot.devices, entities=snapshot.entities,
    )


def clear_confirmed_bindings(db: sqlite3.Connection, expected: list[str]) -> bool:
    # The caller owns the write transaction, including credential storage.
    actual = {row["id"] for row in db.execute("SELECT id FROM room_bindings")}
    if len(expected) != len(actual) or set(expected) != actual:
        return False
    db.execute("DELETE FROM room_bindings")
    return True


def save(
    db: sqlite3.Connection, url: str, encrypted: bytes, snapshot: Snapshot, *, new_config: bool = False,
) -> None:
    # Renewing credentials must retire old connections without unbinding devices.
    now = datetime.now(UTC).isoformat()
    db.execute(
        """UPDATE ha_connection SET revision = revision + 1, url = ?, encrypted_token = ?,
           config_version = CASE WHEN ? THEN revision + 1 ELSE config_version END,
           status = 'connected', last_attempt = ?, last_sync = ?, error = NULL, snapshot = ?
           WHERE id = 1""",
        (url, encrypted, new_config, now, now, snapshot.model_dump_json()),
    )


def save_light(db: sqlite3.Connection, state: HAState) -> None:
    # Called with the current snapshot under BEGIN IMMEDIATE. A lamp report
    # must invalidate older in-flight syncs without renewing inventory freshness.
    snapshot = Snapshot(version=state.version, devices=state.devices, entities=state.entities)
    db.execute("UPDATE ha_connection SET revision = revision + 1, snapshot = ? WHERE id = 1",
               (snapshot.model_dump_json(),))


def failed(db: sqlite3.Connection, error: HAError) -> None:
    status = error.code if error.code in {"offline", "auth_failed"} else "error"
    db.execute(
        """UPDATE ha_connection SET revision = revision + 1, status = ?, last_attempt = ?,
           error = ? WHERE id = 1""",
        (status, datetime.now(UTC).isoformat(), error.message),
    )


def clear(db: sqlite3.Connection, expected_bindings: list[str]) -> bool:
    # Keep only the revision to invalidate in-flight requests, even a first PUT.
    db.execute("PRAGMA secure_delete = ON")
    if not clear_confirmed_bindings(db, expected_bindings):
        return False
    db.execute(
        """UPDATE ha_connection SET revision = revision + 1, config_version = 0,
           url = NULL, encrypted_token = NULL,
           status = 'unconfigured', last_sync = NULL, last_attempt = NULL,
           error = NULL, snapshot = NULL WHERE id = 1"""
    )
    return True
