"""Persistent offline drive. No provider clients, real credentials or local file operations."""
import json
from dataclasses import asdict, replace
from uuid import uuid4

from .database import connect
from .fnos_bundle_drive import Entry
from .fnos_drive import DriveError
from .transfer_types import name_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_bundle_demo (
    id TEXT PRIMARY KEY, contents BLOB NOT NULL
);
"""
STAGING = "/模拟临时区"
DESTINATION = "/模拟片库"


def manifest(paths):
    rows, folders = [], set()
    for n, path in enumerate(paths, 1):
        parts = path.split("/")
        for depth in range(1, len(parts)):
            directory = "/".join(parts[:depth])
            if directory not in folders:
                folders.add(directory)
                rows.append(Entry(uuid4().hex, directory, 0, folder=True))
        rows.append(Entry(uuid4().hex, path, n * 1024**3, digest=uuid4().hex))
    return rows


def child(provider, parent, row):
    return parent + "/" + row.path if provider == "baidu" else row.id


class Demo:
    def __init__(self, store, uid):
        self.store = store
        self.uid = uid

    def _save(self, db, folders):
        data = json.dumps({k: [asdict(row) for row in v] for k, v in folders.items()})
        db.execute("INSERT OR REPLACE INTO fn_bundle_demo VALUES (?,?)",
                   (self.uid, self.store.box.encrypt(data.encode())))

    def initialize(self, db):
        self._save(db, {STAGING: [Entry(uuid4().hex, "原有文件.txt", 7)], DESTINATION: []})

    def read(self):
        with connect(self.store.database) as db:
            row = db.execute("SELECT contents FROM fn_bundle_demo WHERE id=?", (self.uid,)).fetchone()
        return {k: [Entry(**r) for r in v] for k, v in json.loads(self.store.box.decrypt(row[0])).items()}

    def commit(self, folders, before_write):
        if not before_write():
            raise DriveError("invalid")
        with connect(self.store.database) as db:
            self._save(db, folders)

    async def listing(self, provider, account, parent):
        return self.read()[parent]

    async def tree(self, provider, account, parent):
        folders = self.read()
        todo = [(parent, "")]
        rows = []
        for key, prefix in todo:
            for row in folders[key]:
                rows.append(replace(row, path=prefix + row.path))
                if row.folder:
                    todo.append((child(provider, key, row), prefix + row.path + "/"))
        return rows

    async def mkdir(self, provider, account, parent, name, *, before_write):
        folders = self.read()
        row = Entry(uuid4().hex, name, 0, folder=True)
        folders[parent].append(row)
        folders[child(provider, parent, row)] = []
        self.commit(folders, before_write)
        return row.id

    async def submit(self, provider, account, share, dest, expected, *, before_write):
        folders = self.read()
        if folders[dest]:
            raise DriveError("conflict")
        keys = {"": dest}
        for entry in sorted(expected, key=lambda item: item.path.count("/")):
            path, _, name = entry.path.rpartition("/")
            parent = keys[path]
            row = replace(entry, id=uuid4().hex, path=name)
            folders[parent].append(row)
            if row.folder:
                keys[entry.path] = child(provider, parent, row)
                folders[keys[entry.path]] = []
        self.commit(folders, before_write)

    def _locate(self, provider, folders, temp, file):
        parts = file.path.split("/")
        for segment in parts[:-1]:
            directory = next(r for r in folders[temp] if r.folder and r.path == segment)
            temp = child(provider, temp, directory)
        row = replace(file, path=parts[-1])
        folders[temp].remove(row)
        return temp, row

    async def rename(self, provider, account, temp, file, new_name, *, before_write):
        folders = self.read()
        key, row = self._locate(provider, folders, temp, file)
        if any(name_key(entry.path) == name_key(new_name) for entry in folders[key]):
            raise DriveError("conflict")
        folders[key].append(replace(row, path=new_name))
        self.commit(folders, before_write)

    async def move(self, provider, account, temp, file, *, before_write):
        folders = self.read()
        _, row = self._locate(provider, folders, temp, file)
        if any(name_key(entry.path) == name_key(row.path) for entry in folders[account.destination]):
            raise DriveError("conflict")
        folders[account.destination].append(row)
        self.commit(folders, before_write)

    async def remove(self, provider, account, parent, entries, *, before_write, siblings=None):
        folders = self.read()
        if set(folders[parent]) != set(entries + (siblings or [])):
            raise DriveError("conflict")
        for entry in entries:
            if entry.folder:
                key = child(provider, parent, entry)
                if folders[key]:
                    raise DriveError("conflict")
                del folders[key]
            folders[parent].remove(entry)
        self.commit(folders, before_write)
