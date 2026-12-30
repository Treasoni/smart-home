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
from test_fnos_jobs import ADMIN, AUTH, BASE, CONFIG, SEARCH, home, run, subscribe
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


def test_only_current_matching_provider_files_are_visible(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    checks = []

    async def primary(card, url, token, *, drives=None):
        return [offer(card, "4k", key) for key in ("valid", "gone", "error", "lower", "wrong", "empty")]

    async def inspect(drive, share, account):
        assert drive == "quark" and account.destination == "base" and SECRET in account.credential
        assert share.code == "xT9R"
        key = share.share_id
        checks.append(key)
        if key in ("gone", "error", "empty"):
            raise fnos_drive.DriveError(dict(gone="expired", error="network", empty="empty")[key])
        if key == "lower":
            return [fnos_drive.File("2", "盗梦空间.2010.1080p.mp4", 333)]
        if key == "wrong":
            return [fnos_drive.File("3", "盗梦空间.2015.4k.mp4", 234)]
        return [FILE]

    configure(wall, monkeypatch, primary)
    monkeypatch.setattr(fnos_drive, "shared_files", inspect)
    job = subscribe(wall, TARGET)
    assert run()["candidate_count"] == 6
    path = f"{BASE}/{job}/resources"
    assert wall.post(path, json={"url": "https://example.org"}).status_code == 422
    assert wall.post(path, json={}, headers={"origin": "https://example.org"}).status_code == 403
    assert not checks
    for attempt in range(2):
        reply = wall.post(path, json={})
        assert reply.json() == dict(items=[dict(provider="夸克网盘", quality="4k", size=FILE.size)],
                                    unchecked=1, removed=int(attempt == 0), unmatched=3, expires_in=60, review_count=1)
        assert wall.get(BASE + "/" + job).json()["candidate_count"] == 5
        assert all("/gone" not in c["url"] for c in wall.get(SEARCH).json()["items"][0]["candidates"])
    assert checks.count("gone") == 1 and checks.count("error") == 2
    assert not lib.created and not lib.writes and not lib.checked


def test_explicit_one_job_receiving_for_existing_subscription(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    pan(wall, monkeypatch)
    job = subscribe(wall, TARGET)
    enable(wall)
    assert run()["status"] == "review" and not tick()
    monkeypatch.setattr(fnos_drive, "shared_files", lib.inspect)
    path = f"{BASE}/{job}/resources"
    result = wall.post(path, json={}).json()
    assert result["items"] and result["receive"]["drives"] == ["quark"]
    assert not tick(True) and not lib.created
    endpoint = f"{ADMIN}/requests/{job}/receive"
    edit = dict(result["receive"], drive="quark", confirmed=True)
    del edit["drives"]
    for bad in [dict(edit, confirmed=False), dict(edit, confirmed=1), dict(edit, drive="115"),
                dict(edit, generation=edit["generation"] + 1), dict(edit, revision=edit["revision"] + 1)]:
        assert wall.post(endpoint, json=bad).status_code in (409, 422)
    assert not tick(True) and not lib.created
    wall.post(endpoint, json=edit).raise_for_status()
    assert wall.post(endpoint, json=edit).status_code == 409
    assert "receive" not in wall.post(path, json={}).json()
    assert tick() and len(lib.writes) == 1


def test_expired_during_automatic_receiving_is_removed(wall, monkeypatch):
    portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch)
    job = subscribe(wall, TARGET)
    assert run()["candidate_count"] == 1

    async def expired(*args):
        raise fnos_drive.DriveError("expired")

    monkeypatch.setattr(fnos_drive, "inspect", expired)
    assert tick()
    item = wall.get(BASE + "/" + job).json()
    assert item["status"] == "waiting" and item["candidate_count"] == 0
    assert not wall.get(SEARCH).json()["items"][0]["candidates"]


def test_resources_discard_stale_inspection(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch)
    job = subscribe(wall, TARGET)
    run()

    async def stale(*args):
        app.state.jobs.cancel(job)
        return [FILE]

    monkeypatch.setattr(fnos_drive, "shared_files", stale)
    reply = wall.post(f"{BASE}/{job}/resources", json={})
    assert reply.status_code == 409 and "items" not in reply.json()
    assert not lib.writes and not lib.created



@pytest.mark.parametrize("existing", [True, False])
def test_family_check_requires_current_job_grant_and_cannot_enable_one(wall, monkeypatch, existing):
    lib = portal(wall, monkeypatch)
    app.state.setup.save({"FNOS_PASSWORD": AUTH[1]})
    pan(wall, monkeypatch)
    if not existing:
        enable(wall)
    job = subscribe(wall, TARGET)
    if existing:
        enable(wall)
    run()
    monkeypatch.setattr(fnos_drive, "shared_files", lib.inspect)
    path = f"{BASE}/{job}/resources"
    wall.post("/api/admin/logout", json={}).raise_for_status()
    assert wall.post(path, json={}).status_code == 401
    response = wall.post(path, json={}, auth=AUTH)
    response.raise_for_status()
    data = response.json()
    assert "receive" not in data and "1offline" not in response.text and SECRET not in response.text
    assert (not data["items"]) == existing and data["unchecked"] == int(existing)
    assert bool(lib.checked) != existing
    assert wall.post(f"{ADMIN}/requests/{job}/receive", auth=AUTH, json={}).status_code == 401
    assert not lib.created and not lib.writes


@pytest.mark.parametrize("changed", [{}, {"id": 9876}, {"release_date": "2011-06-22"}, {"adult": True},
                                      {"title": "其他电影"}])
def test_original_filename_needs_matching_tmdb_record(wall, monkeypatch, changed):
    lib = portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch)
    job = subscribe(wall, TARGET)
    run()
    app.state.setup.save({"FNOS_TOKEN": "offline-test-token"})
    lib.files = [fnos_drive.File("42", "Inception.2010.2160p.mkv", 1100)]
    monkeypatch.setattr(fnos_drive, "shared_files", lib.inspect)
    hits = []

    async def detail(client, method, url, **params):
        hits.append(url)
        assert method == "GET" and url == "https://api.themoviedb.org/3/movie/27205?language=zh-CN"
        assert params["follow_redirects"] is False
        return dict(id=27205, title=TARGET["title"], release_date="2010-06-22",
                    original_title="Inception", adult=False) | changed

    monkeypatch.setattr(fnos_receive.providers, "_json", detail)
    data = wall.post(f"{BASE}/{job}/resources", json={}).json()
    assert len(data["items"]) == (0 if changed else 1)
    assert not lib.writes
    assert tick() and bool(lib.writes) == (not changed)
    if not changed:
        assert len(hits) == 1 and lib.writes[0][-1] == lib.files[0]


def test_same_quality_translations_require_review_for_automatic_save():
    card = fnos_catalog.Card(**TARGET)
    original = fnos_drive.File("2", "Inception.2010.2160p.mkv", 1100)
    assert fnos_receive._choose(card, [FILE, original], "Inception") is None
    assert fnos_receive._choose(card, [original], "Inception") == original


@pytest.mark.parametrize("original", ["INCEPTION", "Ｉｎｃｅｐｔｉｏｎ"])
def test_normalized_alias_is_not_a_second_file(original):
    card = fnos_catalog.Card(**dict(TARGET, title="Inception"))
    movie = fnos_drive.File("2", "Inception.2010.2160p.mkv", 1100)
    assert list(fnos_receive.matching_files(card, [movie], original)) == [("4k", movie)]
    assert fnos_receive._choose(card, [movie], original) == movie
    other = fnos_drive.File("3", movie.name, movie.size, "其他版本/" + movie.name)
    assert fnos_receive._choose(card, [movie, other], original) is None


@pytest.mark.parametrize("path", [
    "盗梦空间.2010.4k.tmdb_999.mkv", "盗梦空间.2010.4k.TMDBID_999.mkv",
    "【TMDB_ID=９９９】/盗梦空间.2010.4k.tmdb-27205.mkv", "盗梦空间.2010.4k.试看.mp4",
    "盗梦空间.2010.4k.片花.mkv", "盗梦空间.2010.外传.4k.mkv", "混剪/Inception.2010.4K.mkv",
    "盗梦空间.2010.4k.剪辑.mp4", "盗梦空间.2010.4k/稻梦空涧.2010.4k.mkv",
    "盗梦空间.2010.4k/a9dK0sQz.2010.4k.mkv",
])
def test_conflicting_or_unidentified_files_are_not_confirmed_or_saved(path):
    card = fnos_catalog.Card(**TARGET)
    movie = fnos_drive.File("1", path.split("/")[-1], 2_000_000_000, path)
    assert not list(fnos_receive.matching_files(card, [movie], "Inception"))
    assert fnos_receive._choose(card, [movie], "Inception") is None


@pytest.mark.parametrize("folder,expected", [
    ("S01E01", True), ("第1季", True), ("S02E01", False), ("S01E02", False),
    ("第二季", False), ("Season 02", False), ("第1季/第2集", False),
])
def test_conflicting_folder_cannot_override_episode(folder, expected):
    card = fnos_catalog.Card(id="tv-321", title="夜色", kind="tv", year="2010", season=1, episode=1)
    name = "夜色.2010.S01E01.4k.mkv"
    episode = fnos_drive.File("1", name, 123, folder + "/" + name)
    assert bool(fnos_receive._choose(card, [episode])) is expected


def test_real_title_and_matching_identifiers_do_not_look_like_extras():
    card = fnos_catalog.Card(**dict(TARGET, title="星际外传"))
    name = "星际外传.2010.4k.导演剪辑版.mkv"
    movie = fnos_drive.File("1", name, 123, "星际外传 {tmdb_27205}/" + name)
    assert fnos_receive._choose(card, [movie]) == movie
