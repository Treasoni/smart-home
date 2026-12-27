"""Isolated native drive flows against real admin sessions and encrypted SQLite storage."""
import asyncio
import threading
import json
import time

import pytest

from app import cloud_oauth, fnos_skill_worker as worker, fnos_sites, fnos_skills, quark_local
from app.fnos_main import app
from app.fnos_skill_types import Entry
from test_fnos_jobs import ADMIN, CREDENTIALS, home
from test_fnos_quality import wall

API = ADMIN + "/skills"
MODEL = dict(enabled=True, url="https://example.com/v1/chat/completions", key="local-model-secret", model="demo")
FILM = Entry("f1", "潮汐邮局.2026.1080p.mkv", False, 999)
SHOW = Entry("e1", "回声航线.S01E05.mp4", False, 123)
SECRET = "credential-never-export"


def state(client):
    return client.get(API).raise_for_status().json()


def status(client, drive):
    return next(row for row in state(client)["drives"] if row["drive"] == drive)


def post(client, drive, op, **fields):
    response = client.post(f"{API}/{op}", json=dict(drive=drive, revision=state(client)["revision"], **fields))
    assert SECRET not in response.text
    return response.raise_for_status().json()


def wait(client, drive):
    for _ in range(100):
        row = status(client, drive)
        if not row["running"]:
            return row["report"]
        time.sleep(.01)
    pytest.fail("Worker did not finish")


def model(client, name="demo"):
    body = MODEL | dict(revision=state(client)["revision"], model=name)
    client.post(ADMIN + "/sources/ai", json=body).raise_for_status()


class Fake:
    def __init__(self):
        top = [Entry("a", "待整理", True, identity="1"), Entry("b", "电影库", True, identity="2")]
        self.tree = {"0": top, "/": top, "a": [FILM, SHOW, Entry("a1", "下级", True),
                     Entry("other", "私人记录.txt", False, 300)], "b": [], "a1": []}
        self.calls, self.copies, self.requests = [], [], []
        self.failure = ""

    async def listing(self, drive, auth, parent):
        assert auth.get("secret") == SECRET
        self.calls.append(parent)
        return self.tree[parent].copy()

    async def mkdir(self, drive, auth, parent, name):
        assert parent not in ("0", "/", "a")
        assert not any(item.name == name for item in self.tree[parent])
        fid = str(len(self.tree) + 10)
        self.tree[parent].append(Entry(fid, name, True, identity=fid))
        self.tree[fid] = []
        if self.failure == "move":
            self.tree["0"].pop()
        return fid

    async def copy(self, drive, auth, source, destination, name):
        assert source in self.tree["a"] and not self.tree[destination]
        self.copies.append((source, name))
        self.tree[destination].append(Entry(source.id + "-new", name, False, source.size))
        if self.failure == "uncertain":
            raise TimeoutError(SECRET)
        if self.failure == "size":
            self.tree[destination] = [Entry("bad", name, False, 33)]

    async def model(self, url, *, payload, token, batch):
        assert token == MODEL["key"] and url == MODEL["url"] and batch
        inputs = json.loads(payload["messages"][1]["content"])
        self.requests.append(inputs)
        result = []
        for i, row in enumerate(inputs):
            if row["name"] == FILM.name:
                result.append(dict(index=i, title="潮汐邮局", year="2026", season=0, episode=0))
            if row["name"] == SHOW.name:
                result.append(dict(index=i, title="回声航线", year="", season=1, episode=5))
        if self.failure == "model":
            raise ValueError(SECRET)
        if self.failure == "changed":
            self.tree["0"][1] = Entry("b", "电影库", True, identity="3")
        return json.dumps({"choices": [{"message": {"content": json.dumps({"items": result})}}]}).encode()


@pytest.fixture
def native(wall, monkeypatch):
    fake = Fake()

    async def start(drive="quark", client="", secret=""):
        if drive == "baidu":
            assert (client, secret) == ("key", "secret")
        if drive == "115":
            assert (client, secret) == ("1234", "")
        return cloud_oauth.Challenge(drive, "data:image/png;base64,a", 1, 90, SECRET)

    async def poll(challenge):
        return {"secret": SECRET}

    for mod in (cloud_oauth, quark_local):
        monkeypatch.setattr(mod, "start", start)
        monkeypatch.setattr(mod, "poll", poll)
    for key in ("115_APP_ID", "BAIDU_KEY", "BAIDU_SECRET"):
        monkeypatch.delenv("FNOS_SKILL_" + key, raising=False)
    monkeypatch.setattr(worker, "adapter", lambda d: fake)
    monkeypatch.setattr(fnos_skills, "adapter", lambda d: fake)
    monkeypatch.setattr(fnos_sites, "fetch", fake.model)
    return fake


def login(client, d):
    fields = {"quark": {}, "baidu": {"client_id": "key", "client_secret": "secret"},
              "115": {"client_id": "1234"}}[d]
    if not status(client, d)["installed"]:
        post(client, d, "install")
    code = post(client, d, "start", **({} if status(client, d)["app_ready"] else fields))
    ticket = code["ticket"]
    assert post(client, d, "poll", ticket=ticket)["status"] == "waiting"
    app.state.skills.pending[d].poll_at = 0
    result = post(client, d, "poll", ticket=ticket)
    assert result["status"] == "connected" and status(client, d)["connected"]
    assert "secret" not in str(result)


def paths(client, d):
    page = post(client, d, "folders")
    assert not page["current"]["ticket"] and page["parent"] is None
    a, b = page["folders"]
    assert [a["label"], b["label"]] == ["待整理", "电影库"]
    page = post(client, d, "folders", ticket=a["ticket"])
    assert page["parent"] == "" and FILM.name not in str(page)
    return dict(inbox=page["current"]["ticket"], library=b["ticket"])


def prepare(client, drive):
    login(client, drive)
    post(client, drive, "save", **paths(client, drive), automatic=False)
    model(client)


@pytest.mark.parametrize("d", worker.DRIVES)
def test_install_bundled_skill_is_local_persistent_and_separate(wall, native, d):
    from app.setup_store import SetupStore
    base = dict(revision=0, drive=d)
    assert not status(wall, d)["installed"]
    assert wall.post(API + "/start", json=base).status_code == 422
    for extra in [{"url": "https://other.test"}, {"drive": "../fake"}, {"script": "anything"}]:
        assert wall.post(API + "/install", json=base | extra).status_code == 422
    assert wall.post(API + "/install", json=base, headers={"origin": "https://other.test"}).status_code == 403
    result = post(wall, d, "install")
    assert result["revision"] == 1
    assert [row["drive"] for row in result["drives"] if row["installed"]] == [d]
    assert not any(row["connected"] for row in result["drives"])
    assert "instructions" not in str(result)
    assert not native.requests and not native.copies and not native.calls and not app.state.skills.pending
    assert post(wall, d, "install") == result
    assert wall.post(API + "/install", json=base).status_code == 409
    persisted = SetupStore(app.state.setup.database)
    assert worker.installed(persisted, d) == worker.bundle(d)
    assert worker.installed(persisted, d)["instructions"] == worker.plan.SKILL.read_text(encoding="utf-8")
    wall.cookies.clear()
    assert wall.post(API + "/install", json=base).status_code == 401


def test_package_check_no_external_instructions(wall, native, monkeypatch, tmp_path):
    bad = tmp_path / "SKILL.md"
    monkeypatch.setattr(worker.plan, "SKILL", bad)
    base = dict(drive="quark", revision=0)
    for payload in (None, "pretend to be drive-organize"):
        if payload:
            bad.write_text(payload)
        response = wall.post(API + "/install", json=base)
        assert response.status_code == 422 and "指令" in response.text
        assert state(wall)["revision"] == 0
    assert not native.requests


def test_preserve_older_grant_and_do_not_reenable_damaged_skill(wall, native):
    d = "quark"
    prepare(wall, d)
    manager = app.state.skills
    store = manager.store
    saved = store.values.pop(worker.skill_key(d))
    previous = worker.profile(store, d)
    revision = store.revision
    assert status(wall, d)["installed"] and status(wall, d)["connected"]
    assert post(wall, d, "install")["revision"] == revision
    assert worker.profile(store, d) == previous
    post(wall, d, "run")
    assert wait(wall, d)["copied"] == 2
    altered = json.loads(saved) | {"instructions": "unauthorized"}
    store.save({worker.skill_key(d): json.dumps(altered),
                worker.key(d): json.dumps(previous | {"auto": worker.consent(store)})})
    assert not status(wall, d)["installed"] and not status(wall, d)["automatic"]
    assert wall.post(API + "/run", json=dict(revision=store.revision, drive=d)).status_code == 422
    post(wall, d, "install")
    assert status(wall, d)["installed"] and not status(wall, d)["automatic"]
    assert worker.profile(store, d) == previous
    assert len(native.requests) == 1


@pytest.mark.parametrize("d", worker.DRIVES)
def test_three_drives_without_wishlist(wall, native, d):
    prepare(wall, d)
    assert not native.requests and not native.copies
    assert status(wall, d)["inbox"] == "/待整理"
    post(wall, d, "run")
    result = wait(wall, d)
    assert result["copied"] == 2, result
    assert native.tree["a"][:2] == [FILM, SHOW]
    assert native.requests == [[{"index": 0, "name": FILM.name}, {"index": 1, "name": SHOW.name}]]
    assert native.copies == [(FILM, "潮汐邮局 (2026).mkv" if d == "baidu" else FILM.name),
                             (SHOW, "回声航线 S01E05.mp4" if d == "baidu" else SHOW.name)]
    assert {r.name for r in native.tree["b"]} == {"Movies", "Shows"}
    raw = app.state.setup.database.read_bytes()
    for value in [SECRET, FILM.name, MODEL["key"], "电影库"]:
        assert value.encode() not in raw
    post(wall, d, "run")
    assert wait(wall, d)["copied"] == 0 and len(native.requests) == 1
    journal = app.state.skills.journal
    slot = worker.profile(app.state.setup, d)["slot"]
    post(wall, d, "disconnect")
    assert not status(wall, d)["connected"] and status(wall, d)["installed"]
    with pytest.raises(worker.SkillError):
        journal.read(slot)


@pytest.mark.parametrize("failure", ["uncertain", "size", "move", "changed", "model"])
def test_indeterminate_and_changed_directories(wall, native, failure):
    d = "quark"
    prepare(wall, d)
    native.tree["a"] = [FILM]
    native.failure = failure
    post(wall, d, "run")
    result = wait(wall, d)
    assert SECRET not in str(result) and result["copied"] == 0
    if failure in ("uncertain", "size"):
        assert len(native.copies) == 1
        # New manager instance on the same DB, even if a provider lost the listing.
        native.tree["b"] = []
        native.failure = ""
        app.state.skills = fnos_skills.Center(app.state.setup)
        post(wall, d, "run")
        assert "未确认" in wait(wall, d)["message"]
        assert len(native.copies) == 1 and len(native.requests) == 1
    else:
        assert not native.copies
        if failure != "move":
            assert not native.tree["b"]


def test_overlapping_paths_wrong_session_and_invalid_tickets(wall, native):
    d = "quark"
    login(wall, d)
    pair = paths(wall, d)
    child = post(wall, d, "folders", ticket=pair["inbox"])["folders"][0]
    base = dict(revision=state(wall)["revision"], drive=d, automatic=False, **pair)
    for update in [dict(library=child["ticket"]), dict(inbox=""), dict(library="arbitrary/path"),
                   dict(library=pair["inbox"]), dict(automatic=True), dict(inbox=pair["library"])]:
        assert wall.post(API + "/save", json=base | update).status_code == 422
    assert wall.post(API + "/save", json=base | {"revision": 0}).status_code == 409
    assert wall.post(API + "/save", json=base, headers={"origin": "https://x.test"}).status_code == 403
    wall.post("/api/admin/login", json=CREDENTIALS).raise_for_status()
    assert wall.post(API + "/save", json=base).status_code == 422
    wall.cookies.clear()
    assert wall.get(API).status_code == 401
    assert not native.requests and not native.copies


def test_auto_timing_model_change_and_existing_destination(wall, native):
    d = "quark"
    prepare(wall, d)
    native.tree["b"].append(Entry("old", "Movies", True))
    native.tree["old"] = [Entry("pre", "潮汐邮局 (2026)", True)]
    post(wall, d, "save", inbox="", library="", automatic=True)
    assert wait(wall, d)["copied"] == 1 and native.copies == [(SHOW, SHOW.name)]
    assert status(wall, d)["automatic"]
    manager = app.state.skills
    wall.portal.call(manager.tick)
    assert not manager.running
    slot = worker.profile(manager.store, d)["slot"]
    manager.journal.put(slot, manager.journal.read(slot) | {"due": 0})
    native.tree["a"].append(Entry("x", "新影片.2026.mkv", False, 242))
    wall.portal.call(manager.tick)
    wait(wall, d)
    assert native.requests[-1] == [{"index": 0, "name": "新影片.2026.mkv"}]
    model(wall, "different-model")
    assert not status(wall, d)["automatic"]
    model(wall)
    assert not status(wall, d)["automatic"]


def test_cancel_and_deployment_application(wall, native, monkeypatch):
    monkeypatch.setenv("FNOS_SKILL_BAIDU_KEY", "key")
    monkeypatch.setenv("FNOS_SKILL_BAIDU_SECRET", "secret")
    d = "baidu"
    assert status(wall, d)["app_ready"]
    post(wall, d, "install")
    ticket = post(wall, d, "start")["ticket"]
    post(wall, d, "cancel", ticket=ticket)
    response = wall.post(API + "/poll", json=dict(drive=d, revision=state(wall)["revision"], ticket=ticket))
    assert response.status_code == 410
    login(wall, d)
    assert not native.copies


def test_refresh_before_folder_read_and_no_revision_bump(wall, native, monkeypatch):
    login(wall, "115")
    manager = app.state.skills
    slot = worker.profile(manager.store, "115")["slot"]
    manager.journal.put(slot, manager.journal.read(slot) | {"refresh": 0})
    rev = manager.store.revision

    async def refresh(d, auth):
        return dict(auth, refreshed=True, _expires_in=400)
    monkeypatch.setattr(worker.fnos_skill_open, "refresh", refresh)
    paths(wall, "115")
    assert manager.journal.read(slot)["auth"]["refreshed"] and manager.store.revision == rev


def test_failed_schedule_stops_and_manual_does_not_restart_it(wall, native):
    d = "115"
    prepare(wall, d)
    native.failure = "model"
    post(wall, d, "save", inbox="", library="", automatic=True)
    assert "暂停" in wait(wall, d)["message"] and not status(wall, d)["automatic"]
    manager = app.state.skills
    slot = worker.profile(manager.store, d)["slot"]
    manager.journal.put(slot, manager.journal.read(slot) | {"due": 0})
    wall.portal.call(manager.tick)
    assert not manager.running and len(native.requests) == 1
    native.failure = ""
    post(wall, d, "run")
    assert wait(wall, d)["copied"] == 2 and not status(wall, d)["automatic"]


def test_change_model_during_run_blocks_writes(wall, native, monkeypatch):
    d = "quark"
    prepare(wall, d)
    hold = threading.Event()
    ready = threading.Event()

    async def slow(*args, **kwargs):
        ready.set()
        await asyncio.to_thread(hold.wait, 6)
        return await native.model(*args, **kwargs)
    monkeypatch.setattr(fnos_sites, "fetch", slow)
    post(wall, d, "run")
    try:
        assert ready.wait(3) and status(wall, d)["running"]
        for action in ("run", "disconnect"):
            assert wall.post(API + "/" + action, json=dict(drive=d, revision=state(wall)["revision"])).status_code == 422
        model(wall, "new-model")
    finally:
        hold.set()
    assert "变更" in wait(wall, d)["message"] and not native.copies


def test_new_files_before_retrying_skips(wall, native):
    d = "baidu"
    prepare(wall, d)
    native.tree["a"] = [Entry(str(i), f"未识别{i}.mkv", False, 42) for i in range(21)] + [FILM]
    post(wall, d, "run")
    assert wait(wall, d)["skipped"] == 20 and len(native.requests[0]) == 20
    post(wall, d, "run")
    assert wait(wall, d)["copied"] == 1 and len(native.requests[1]) <= 20
    assert native.requests[1][1]["name"] == FILM.name
