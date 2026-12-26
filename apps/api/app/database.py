import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    # Finish the transaction and close the connection before returning a response.
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS rooms (
                position INTEGER PRIMARY KEY,
                id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                kind TEXT NOT NULL,
                area REAL
            );
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                username_key TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
                enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1))
            );
            CREATE TABLE IF NOT EXISTS room_permissions (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                access TEXT NOT NULL CHECK (access IN ('view', 'control')),
                PRIMARY KEY (user_id, room_id)
            );
            CREATE INDEX IF NOT EXISTS room_grants ON room_permissions(room_id);
            CREATE TRIGGER IF NOT EXISTS clear_grants_on_role_change
                AFTER UPDATE OF role ON users WHEN OLD.role != NEW.role
            BEGIN
                DELETE FROM room_permissions WHERE user_id = NEW.id;
            END;
            CREATE TABLE IF NOT EXISTS sessions (
                digest BLOB PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS user_sessions ON sessions(user_id);
            CREATE TABLE IF NOT EXISTS login_failures (
                username_key TEXT NOT NULL,
                failed_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ha_connection (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                revision INTEGER NOT NULL DEFAULT 0,
                config_version INTEGER NOT NULL DEFAULT 0 CHECK (config_version >= 0),
                url TEXT,
                encrypted_token BLOB,
                status TEXT NOT NULL DEFAULT 'unconfigured',
                last_attempt TEXT,
                last_sync TEXT,
                error TEXT,
                snapshot TEXT
            );
            INSERT OR IGNORE INTO ha_connection (id) VALUES (1);
            CREATE TABLE IF NOT EXISTS room_bindings (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK (kind IN ('device', 'entity')),
                target_id TEXT NOT NULL,
                name TEXT NOT NULL,
                room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                UNIQUE(kind, target_id)
            );
            CREATE INDEX IF NOT EXISTS room_devices ON room_bindings(room_id);
        """)
