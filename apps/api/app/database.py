import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    # Finish the transaction and close the connection before returning a response.
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        yield db


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS rooms (
                position INTEGER PRIMARY KEY,
                id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                kind TEXT NOT NULL,
                area REAL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS cinema_transfers (
                fingerprint TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                reason TEXT NOT NULL,
                updated INTEGER NOT NULL
            )
        """)
        # Only opt-in virtual mounts need file names. Keep ordinary receipts anonymous.
        db.execute("""
            CREATE TABLE IF NOT EXISTS cinema_mounts (
                fingerprint TEXT PRIMARY KEY,
                drive TEXT NOT NULL,
                identity TEXT NOT NULL,
                selection TEXT NOT NULL,
                roots TEXT NOT NULL,
                stage TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS cinema_media (
                token TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                UNIQUE (fingerprint, relative_path)
            )
        """)
