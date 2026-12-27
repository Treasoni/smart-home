"""Use a temporary wall database. No provider, user session or real drive is used."""
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app import (cloud_oauth, fnos_115_qr, fnos_baidu_qr, fnos_catalog, fnos_drive,
                 fnos_receive, fnos_skill_quark, fnos_skills, quark_local)
from app.database import connect
from app.fnos_main import app
from app.fnos_skill_types import Entry
from app.transfer_types import Outcome
from test_fnos_jobs import ADMIN, BASE, CONFIG, SEARCH, home, run, subscribe
from test_fnos_quality import TARGET, configure, offer, select_drives, wall
from test_fnos_skills import API, SECRET, post, state, status

FILE = fnos_drive.File("1", "盗梦空间.2010.2160p.mkv", 12345)
WEB = {"baidu": fnos_baidu_qr, "115": fnos_115_qr, "quark": quark_local}
ADAPTER = {**WEB, "quark": fnos_skill_quark}


@pytest.fixture(autouse=True)
def pause_receiver(monkeypatch):
    async def sleep(_):
        await asyncio.Event().wait()
    monkeypatch.setattr(fnos_receive.Receiver, "run", sleep)
    monkeypatch.setattr(fnos_drive, "_client", lambda: pytest.fail("no drive network in receiver tests"))


class Library:
    def __init__(self, provider):
        self.drive = provider
        self.root = "/" if provider == "baidu" else "0"
        self.tree = {self.root: [Entry("base", "电影库", True, identity="original")], "base": []}
        self.created, self.writes, self.checked = [], [], []
        self.files = [FILE]
        self.before = None
        self.visible = True

    async def login(self):
        return cloud_oauth.Challenge(self.drive, "data:image/png;base64,AA==", 1, 30, SECRET)

    async def poll(self, qr):
        assert qr.drive == self.drive and qr.code == SECRET
        return {"cookie": "session=" + SECRET}

    async def listing(self, drive, auth, parent):
        assert drive == self.drive and SECRET in auth["cookie"]
        return list(self.tree[parent])

    async def mkdir(self, drive, auth, parent, name):
        assert parent != self.root and drive == self.drive
        assert not any(row.name == name for row in self.tree[parent])
        fid = str(100 + len(self.tree))
        self.created.append(name)
        self.tree[parent].append(Entry(fid, name, True, identity=fid))
        self.tree[fid] = []
        return fid

    async def inspect(self, drive, share, account):
        assert drive == self.drive and account.destination == "base"
        assert SECRET in account.credential and share.code == "xT9R"
        self.checked.append(share.share_id)
        return self.files

    async def save(self, drive, share, account, file, *, before_write, empty_only, verify_destination):
        assert empty_only and not self.tree[account.destination]
        if self.before:
            self.before()
        assert await verify_destination() == account.destination
        if before_write():
            self.writes.append((drive, account.destination, file))
            return Outcome("unknown", "network")
        return Outcome("failed", "invalid")

    async def arrived(self, drive, account, file):
        original = self.writes[0]
        assert original[:2] == (drive, account.destination)
        assert original[2].name == file.name and original[2].size == file.size
        return self.visible


def portal(wall, monkeypatch, provider="quark"):
    lib = Library(provider)
    monkeypatch.setattr(WEB[provider], "start", lib.login)
    monkeypatch.setattr(WEB[provider], "poll", lib.poll)
    for key in ("listing", "mkdir"):
        monkeypatch.setattr(ADAPTER[provider], key, getattr(lib, key))
    for key in ("inspect", "save", "arrived"):
        monkeypatch.setattr(fnos_drive, key, getattr(lib, key))
    old = state(wall)
    qr = post(wall, provider, "connect")
    assert state(wall) == old
    app.state.skills.pending[provider].poll_at = 0
    assert post(wall, provider, "poll", ticket=qr["ticket"])["status"] == "connected"
    row = status(wall, provider)
    assert row["connected"] and row["installed"] and row["web_session"] and not row["receiving"]
    assert not lib.created and not lib.writes
    return lib


def enable(wall, provider="quark"):
    folder, = post(wall, provider, "folders")["folders"]
    result = post(wall, provider, "receive", library=folder["ticket"], enabled=True)
    assert not result["ai_enabled"]
    assert status(wall, provider)["receiving"]
    assert wall.get(CONFIG).json()["receiving_drives"] == [provider]


def pan(wall, monkeypatch, provider="quark", *, grade="4k"):
    async def primary(card, url, token, *, drives=None):
        if card.title == "连接测试":
            return []
        return [offer(card, grade, "1offline", provider)]
    configure(wall, monkeypatch, primary)


def tick(now=False, receiver=None):
    if now:
        with connect(app.state.setup.database) as db:
            db.execute("UPDATE fn_receive SET due=0 WHERE due IS NOT NULL")
    return asyncio.run((receiver or app.state.receiver).tick())


@pytest.mark.parametrize("provider", WEB)
def test_direct_scan_to_verified_receipt_without_model(wall, monkeypatch, provider):
    lib = portal(wall, monkeypatch, provider)
    enable(wall, provider)
    assert not lib.checked and not lib.created and not lib.writes
    pan(wall, monkeypatch, provider)
    job = subscribe(wall, TARGET)
    assert run()["status"] == "review"
    assert tick() and lib.writes == [(provider, "103", FILE)]
    assert lib.created == ["Movies", "盗梦空间 (2010) {tmdb-27205}"]
    assert wall.get(BASE + "/" + job).json()["status"] == "verifying"
    assert wall.post(f"{ADMIN}/requests/{job}/retry", json={}).status_code == 409
    # Simulate an ambiguous response and a restart before the file becomes visible.
    lib.visible = False
    store = app.state.setup
    receiver = fnos_receive.Receiver(app.state.jobs, fnos_skills.Center(store))
    tick(True, receiver)
    assert app.state.jobs.get(job)["status"] == "verifying"
    lib.visible = True
    tick(True, receiver)
    assert app.state.jobs.get(job)["status"] == "cloud_saved"
    assert "已转存" in status(wall, provider)["receipt"]["message"]
    app.state.jobs.changed(source=True)
    assert not tick(True) and len(lib.writes) == 1
    assert not app.state.jobs.claim()
    for endpoint in (BASE, SEARCH, CONFIG, API):
        response = wall.get(endpoint)
        assert SECRET not in response.text and "1offline" not in response.text
    assert SECRET.encode() not in app.state.setup.database.read_bytes()


@pytest.mark.parametrize("mode", ["old", "disabled", "changed", "other", "renamed", "cancelled", "missing", "two"])
def test_scope_and_conflicts_prevent_autosave(wall, monkeypatch, mode):
    lib = portal(wall, monkeypatch)
    pan(wall, monkeypatch, "baidu" if mode == "other" else "quark")
    if mode != "old":
        enable(wall)
    job = subscribe(wall, TARGET)
    run()
    if mode == "old":
        enable(wall)
    if mode in ("disabled", "changed"):
        post(wall, "quark", "receive", enabled=False)
        if mode == "changed":
            enable(wall)
    if mode == "renamed":
        lib.tree["0"] = [Entry("base", "电影库", True, identity="different")]
    if mode == "cancelled":
        lib.before = lambda: app.state.jobs.cancel(job)
    if mode == "missing":
        lib.files = [fnos_drive.File("2", "盗梦空间.2010.1080p.mkv", 123)]
    if mode == "two":
        lib.files.append(fnos_drive.File("2", "盗梦空间.2010.4K.mkv", 88))
    tick()
    assert not lib.writes
    if mode != "cancelled":
        assert not lib.created


def test_exclusive_existing_leaf_and_recheck_after_lower_quality(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch, grade="1080p")
    job = subscribe(wall, TARGET)
    run()
    lib.files = [fnos_drive.File("2", "盗梦空间.2010.1080p.mkv", 200)]
    tick()
    assert not lib.created and not lib.writes
    app.state.jobs.accept_quality(job, "1080p")
    title = "盗梦空间 (2010) {tmdb-27205}"
    lib.tree["base"].append(Entry("films", "Movies", True))
    lib.tree["films"] = [Entry("current", title, True)]
    tick()
    assert not lib.writes and not lib.created
    assert "已存在" in status(wall, "quark")["receipt"]["message"]


def test_manual_episode_uses_only_matched_file(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    show = dict(TARGET, id="tv-56", kind="tv", season=1, episode=2)
    app.state.jobs.remember(SimpleNamespace(items=[SimpleNamespace(**show)]))
    job = subscribe(wall, show)
    lib.files = [FILE, fnos_drive.File("3", "盗梦空间.2010.S02E02.4k.mkv", 88),
                 fnos_drive.File("4", "盗梦空间.2010.S01E02.4k.mkv", 999)]
    wall.post(f"{ADMIN}/requests/{job}/manual", json=dict(url="https://pan.quark.cn/s/example",
              label="盗梦空间 2010", files=[], code="xT9R")).raise_for_status()
    assert tick()
    assert lib.created == ["Shows", "盗梦空间 (2010) {tmdb-56}", "Season 01", "S01E02"]
    assert lib.writes[0][2] == lib.files[-1]


def test_invalid_folder_and_replayed_qr_never_authorize_writes(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    for ticket in ("", "f" * 32):
        body = dict(revision=state(wall)["revision"], drive="quark", enabled=True, library=ticket)
        assert wall.post(API + "/receive", json=body).status_code == 422
    assert not lib.created and not lib.writes
    post(wall, "quark", "disconnect")
    qr = post(wall, "quark", "connect")
    post(wall, "quark", "cancel", ticket=qr["ticket"])
    body = dict(revision=state(wall)["revision"], drive="quark", ticket=qr["ticket"])
    assert wall.post(API + "/poll", json=body).status_code == 410


def test_unselected_fallback_cannot_write(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch)
    select_drives(wall, "baidu")
    subscribe(wall, TARGET)
    assert run()["status"] == "review"
    assert tick()
    assert not lib.checked and not lib.created and not lib.writes


def test_cancel_during_long_poll_releases_same_drive(wall, monkeypatch):
    lib = Library("baidu")
    waiting, stopped = threading.Event(), threading.Event()

    async def slow(challenge):
        waiting.set()
        try:
            await asyncio.sleep(6)
            return await lib.poll(challenge)
        finally:
            stopped.set()

    monkeypatch.setattr(fnos_baidu_qr, "start", lib.login)
    monkeypatch.setattr(fnos_baidu_qr, "poll", slow)
    before = state(wall)
    qr = post(wall, lib.drive, "connect")
    app.state.skills.pending[lib.drive].poll_at = 0
    body = dict(revision=before["revision"], drive=lib.drive, ticket=qr["ticket"])
    with ThreadPoolExecutor(1) as pool:
        attempt = pool.submit(wall.post, API + "/poll", json=body)
        assert waiting.wait(3)
        post(wall, lib.drive, "cancel", ticket=qr["ticket"])
        assert stopped.wait(2)
        assert attempt.result(timeout=2).status_code == 410
    assert state(wall) == before
    assert post(wall, lib.drive, "connect")["ticket"] != qr["ticket"]


@pytest.mark.parametrize("case", ["pause", "replaced", "resubscribe", "expired", "revoke"])
def test_pause_before_write_and_reconcile_receipts_once(wall, monkeypatch, case):
    lib = portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch)
    job = subscribe(wall, TARGET)
    run()
    jobs = app.state.jobs

    def guard():
        with connect(app.state.setup.database) as db:
            db.execute("UPDATE fn_jobs SET next_run=0")
        assert not jobs.claim()
        if case == "pause":
            post(wall, "quark", "receive", enabled=False)
        if case == "replaced":
            lib.tree["0"] = [Entry("base", "电影库", True, identity="different")]

    lib.before = guard
    assert tick()
    if case in ("pause", "replaced"):
        assert not lib.writes
        assert jobs.get(job)["status"] == "cloud_check"
        assert not tick(True)
        return
    assert jobs.get(job)["status"] == "verifying"
    if case == "resubscribe":
        jobs.cancel(job)
        assert subscribe(wall, TARGET) == job
        assert tick()
        assert jobs.get(job)["status"] == "cloud_saved"
    else:
        if case == "revoke":
            post(wall, "quark", "receive", enabled=False)
            assert tick(True)
        else:
            lib.visible = False
            for _ in range(12):
                assert tick(True)
        assert jobs.get(job)["status"] == "cloud_check"
    assert not tick(True) and not jobs.claim() and len(lib.writes) == 1


@pytest.mark.parametrize("name", ["盗梦空间.2010.预告.4k.mkv", "盗梦空间2.2010.4k.mkv",
    "盗梦空间.2010.S01E12.4k.mkv", "盗梦空间.2009.4k.mkv", "盗梦空间.2010.1080p.mkv",
    "盗梦空间.2010.tmdb-991.4k.mkv", "盗梦空间.2010.4k.exe", "盗梦空间.外传.2010.4k.mkv"])
def test_strict_selection(name):
    card = fnos_catalog.Card(**TARGET)
    assert fnos_receive._choose(card, [fnos_drive.File("bad", name, 100)]) is None
