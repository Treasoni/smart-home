"""Encrypted directory snapshots, resumable read passes and targeted arrival refreshes."""
import json
import secrets
import time

from . import fnos_skill_plan as plan, fnos_skill_worker as native
from .database import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_drive_head(
    slot TEXT PRIMARY KEY, scope TEXT NOT NULL, version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fn_drive_parts(
    slot TEXT, scope TEXT, folder TEXT, payload BLOB NOT NULL, PRIMARY KEY(slot,scope,folder));
CREATE TABLE IF NOT EXISTS fn_drive_stage(
    slot TEXT, scope TEXT, root TEXT, folder TEXT, at INTEGER, payload BLOB NOT NULL,
    PRIMARY KEY(slot,scope,root,folder));
CREATE TABLE IF NOT EXISTS fn_drive_refresh(
    slot TEXT, scope TEXT, folder TEXT, payload BLOB NOT NULL, PRIMARY KEY(slot,scope,folder));
"""
TABLES = ("fn_drive_head", "fn_drive_parts", "fn_drive_stage", "fn_drive_refresh")
RESUME_TTL = 24 * 3600


def roots(config):
    return [config["source"], *config.get("extra", [])]


def root_key(path):
    return plan.digest(path)[:32]


def source_for(config, path):
    return next((root for root in roots(config) if path[:len(root)] == root), None)


def _seal(store, value):
    return store.box.encrypt(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _read(store, blob):
    return json.loads(store.box.decrypt(blob))


def _cache(store):
    if not hasattr(store, "_drive_snapshots"):
        store._drive_snapshots = {}
    return store._drive_snapshots


def clear(store, db, slot):
    for table in TABLES:
        db.execute(f"DELETE FROM {table} WHERE slot=?", (slot,))
    _cache(store).pop(slot, None)


def snapshot(store, db, slot, config):
    """Borrow immutable rows. A legacy single-folder snapshot remains readable until a successful scan."""
    scope = config["scope"]
    head = db.execute("SELECT version FROM fn_drive_head WHERE slot=? AND scope=?", (slot, scope)).fetchone()
    key = (scope, head[0] if head else None)
    cache = _cache(store)
    if slot in cache and cache[slot][0] == key:
        return cache[slot][1]
    rows = {}
    if head:
        for payload, in db.execute("SELECT payload FROM fn_drive_parts WHERE slot=? AND scope=? ORDER BY rowid",
                                   (slot, scope)):
            rows.update(_read(store, payload))
    else:
        row = db.execute("SELECT items FROM fn_drive_index WHERE slot=? AND scope=?", (slot, scope)).fetchone()
        if row:
            root = root_key(config["source"])
            rows = {fid: dict(item, root=root) for fid, item in _read(store, row[0]).items()}
    cache[slot] = (key, rows)
    return rows


def _parts(items):
    result = {}
    for fid, item in items.items():
        key = (item["root"], item["path"].rpartition("/")[0])
        result.setdefault(key, {})[fid] = item
    return result


def save(store, db, slot, config, items):
    """Publish changed folders and tombstones in a single transaction. Never expose staging rows."""
    scope = config["scope"]
    previous = snapshot(store, db, slot, config)
    old = _parts(previous) if _cache(store)[slot][0][1] else {}
    current = _parts(items)
    for key in old.keys() - current.keys():
        db.execute("DELETE FROM fn_drive_parts WHERE slot=? AND scope=? AND folder=?",
                   (slot, scope, plan.digest([scope, key])))
    for key, rows in current.items():
        if old.get(key) != rows:
            db.execute("INSERT OR REPLACE INTO fn_drive_parts VALUES(?,?,?,?)",
                       (slot, scope, plan.digest([scope, key]), _seal(store, rows)))
    db.execute("INSERT OR REPLACE INTO fn_drive_head VALUES(?,?,?)", (slot, scope, secrets.token_hex(16)))
    db.execute("DELETE FROM fn_drive_index WHERE slot=?", (slot,))


def collections(store, db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fn_drive_head'").fetchone():
        return
    for drive in native.DRIVES:
        current = native.profile(store, drive)
        config = current.get("collection")
        slot = current.get("slot")
        if not config or not native.installed(store, drive):
            continue
        if db.execute("SELECT 1 FROM fn_native WHERE slot=?", (slot,)).fetchone():
            selected = {root_key(path) for path in roots(config)}
            items = snapshot(store, db, slot, config)
            yield drive, config, (row for row in items.items() if row[1]["root"] in selected)


def inventory(store, db):
    """Private in-process metadata only. Filter at the caller before any family or model response."""
    for drive, config, rows in collections(store, db):
        names = {root_key(root): root[-1][1] for root in roots(config) if root}
        for fid, item in rows:
            if not item.get("ignored"):
                root = names.get(item["root"])
                context = root + "/" + item["path"] if root and "/" not in item["path"] else item["path"]
                yield dict(id=fid, film=item["film"].copy() if item["film"] else None, drive=drive, quality=item["quality"],
                           match_path=context, edited=bool(item.get("edited")),
                           size=item["size"], path=item["path"], subtitles=list(item.get("subtitles", ())),
                           shared=bool(config["shared"] and item["root"] not in config.get("private", [])))


def pending(store, db):
    for drive, _, rows in collections(store, db):
        yield dict(drive=drive, count=sum(1 for _, item in rows if not item["film"] and not item.get("ignored")))


def received(store, db, provider, path):
    """Called only after a verified receipt and inside its transaction. No network or automatic sharing."""
    current = native.profile(store, provider)
    config = current.get("collection")
    if not config or not config.get("automatic") or not source_for(config, path):
        return
    slot, scope = current["slot"], config["scope"]
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fn_drive_refresh'").fetchone():
        return
    db.execute("INSERT OR REPLACE INTO fn_drive_refresh VALUES(?,?,?,?)",
               (slot, scope, root_key(path), _seal(store, path)))


def arrivals(store, slot, config):
    with connect(store.database) as db:
        queue = db.execute("SELECT folder,payload FROM fn_drive_refresh WHERE slot=? AND scope=? ORDER BY rowid LIMIT 20",
                           (slot, config["scope"]))
        return {key: _read(store, payload) for key, payload in queue}


def acknowledge(db, slot, scope, keys):
    db.executemany("DELETE FROM fn_drive_refresh WHERE slot=? AND scope=? AND folder=?",
                   [(slot, scope, key) for key in keys])


def reset(db, slot, scope, root=None):
    if root is None:
        db.execute("DELETE FROM fn_drive_stage WHERE slot=? AND scope=?", (slot, scope))
    else:
        db.execute("DELETE FROM fn_drive_stage WHERE slot=? AND scope=? AND root=?", (slot, scope, root))


class Checkpoint:
    """Commit complete directories in small batches. Incomplete pages cannot become visible."""
    def __init__(self, store, slot, scope, source):
        self.store = store
        self.key = (slot, scope, root_key(source))
        self.writes = []
        with connect(store.database) as db:
            db.execute("DELETE FROM fn_drive_stage WHERE slot=? AND at<?", (slot, time.time() - RESUME_TTL))
            self.done = {f for f, in db.execute(
                "SELECT folder FROM fn_drive_stage WHERE slot=? AND scope=? AND root=?", self.key)}

    def load(self, path):
        key = root_key(path)
        if key not in self.done:
            return None
        with connect(self.store.database) as db:
            row = db.execute("SELECT payload FROM fn_drive_stage WHERE slot=? AND scope=? AND root=? AND folder=?",
                             (*self.key, key)).fetchone()
        return _read(self.store, row[0]) if row else None

    def add(self, path, part):
        self.writes.append((*self.key, root_key(path), int(time.time()), _seal(self.store, part)))

    def flush(self):
        if self.writes:
            with connect(self.store.database) as db:
                db.executemany("INSERT OR REPLACE INTO fn_drive_stage VALUES(?,?,?,?,?,?)", self.writes)
            self.writes.clear()
