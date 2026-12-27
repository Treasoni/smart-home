"""Authenticated, non-demo fnOS pipeline with local HTTP transports and a real database."""
import asyncio
import json
from dataclasses import replace

import httpx2
import pytest

from app import fnos_jobs
from app.fnos_main import app
from test_fnos_bundle_drive import Entry, Stage
from test_fnos_drive import DRIVES, OTHER, SHARE
from test_fnos_jobs import ADMIN, AUTH, BASE, INDEX, SEARCH, admin, count, home, run, subscribe
from test_fnos_pipeline import LIVE, MOVIE, TMDB_TOKEN, VIDEO, configure

KEPT = Entry("135", VIDEO.name, OTHER.size, "ab12")
PREEXISTING = Entry("891", "家庭原文件.txt", 4096)


class MovieStage(Stage):
    def __init__(self, provider):
        super().__init__(provider)
        self.approved = None  # Production before_write persists its intent in SQLite.
        self.retained_id = KEPT.id
        self.folders[""][0] = replace(OTHER, name=KEPT.path, digest=KEPT.digest)
        self.owned[self.root].append(PREEXISTING)

    def shared(self):
        super().shared()
        self.owned[self.temp][0] = KEPT

    def change(self, operation, data):
        if operation != "move":
            return super().change(operation, data)
        if self.key == "115":
            assert data == {"fid[0]": KEPT.id, "pid": self.account.destination}
        elif self.key == "quark":
            assert data == {"filelist": [KEPT.id], "action_type": 1, "exclude_fids": [],
                            "to_pdir_fid": self.account.destination}
        else:
            assert json.loads(data["filelist"]) == [{"path": self.temp + "/" + KEPT.path,
                                                     "dest": self.account.destination, "newname": KEPT.path}]
        self.owned[self.temp].remove(KEPT)
        self.owned[self.account.destination].append(KEPT)


def start(admin, monkeypatch, drive, items):
    revision = configure(admin, monkeypatch, drive, items)
    config = {"revision": revision, "drive": drive.key, "enabled": True, "staging": drive.root,
              "credential": drive.account.credential, "destination": drive.account.destination}
    response = admin.post(ADMIN + "/drives", json=config)
    response.raise_for_status()
    revision = response.json()["revision"]
    assert admin.get("/api/cinema/trending").json()["source"] == "tmdb"
    job = subscribe(admin, MOVIE)
    assert run()["status"] == "review" and not drive.requests
    candidate, = admin.get(SEARCH).json()["items"][0]["candidates"]
    base = f"{ADMIN}/candidates/{candidate['id']}"
    inspected = admin.post(base + "/inspect", json={"revision": revision, "bundle": True})
    assert inspected.status_code == 200, inspected.text
    listing = inspected.json()
    assert not listing["demo"] and listing["bundle"]["count"] == 3
    assert listing["bundle"]["staging"] == drive.root
    file, = listing["files"]
    assert file["name"] == KEPT.path and "id" not in file
    body = dict(revision=revision, ticket=file["ticket"], authorized=True, bundle=True)
    assert admin.post(base + "/save", json=dict(body, authorized=False)).status_code == 422
    assert admin.post(base + "/save", json=dict(body, bundle=False)).status_code == 409
    for _ in range(2):
        assert admin.post(base + "/save", json=body).status_code == 202
    assert not drive.writes
    task, = admin.get(SEARCH).json()["bundles"]
    assert task["phase"] == "queued" and not task["demo"]
    drive.set_task("fnos-" + task["id"])
    return job, task["id"], revision


def advance(admin, uid, revision):
    admin.post(f"{ADMIN}/bundles/{uid}/retry", json={"revision": revision}).raise_for_status()
    asyncio.run(app.state.jobs.bundles.tick())
    state, = admin.get(SEARCH).json()["bundles"]
    return state


@pytest.mark.parametrize("provider", DRIVES)
@pytest.mark.parametrize("lost_reply", [False, True], ids=["normal", "lost-replies"])
def test_confirm_bundle_extract_once_and_wait_for_library(admin, monkeypatch, provider, lost_reply, caplog):
    items = []
    drive = MovieStage(provider)
    job, uid, revision = start(admin, monkeypatch, drive, items)
    assert advance(admin, uid, revision)["phase"] == "creating"
    if lost_reply:
        # Even a timed-out move, save or removal can have reached the provider.
        drive.failed_response = httpx2.ReadTimeout("private-session")
    for _ in range(14):
        state = advance(admin, uid, revision)
        assert state["phase"] != "paused", state
        if state["phase"] == "done":
            break
        app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    assert state["phase"] == "done" and state["removed"] == 2
    assert drive.owned == {drive.root: [PREEXISTING], drive.account.destination: [KEPT]}
    assert len(drive.writes) == 6 and drive.writes.count(drive.endpoint) == 1
    assert admin.get(f"{BASE}/{job}").json()["status"] == "submitted" and count() == 0
    items.append({"Id": "private-media", "Name": MOVIE["title"], "Type": "Movie", "ParentId": "lib",
                  "PlayAccess": "Full", "ProductionYear": 2020, "ProviderIds": {"Tmdb": "817"}})
    admin.post(f"{ADMIN}/requests/{job}/retry", json={}).raise_for_status()
    assert run()["status"] == "ready" and not app.state.jobs.claim()
    admin.post("/api/admin/logout", json={}).raise_for_status()
    family = admin.get(BASE, auth=AUTH)
    assert family.json()["items"][0]["status"] == "ready" and "bundles" not in family.json()
    wall = admin.post("/api/cinema/fnos/availability", json={"targets": [MOVIE]}, auth=AUTH)
    assert wall.json()["results"][0]["status"] == "present" and wall.json()["home_url"] == LIVE["url"] + "/v/"
    for secret in (SHARE.share_id, SHARE.code, INDEX["token"], TMDB_TOKEN, LIVE["token"],
                   "private-test", "private-media", KEPT.path, drive.task.path):
        assert secret not in family.text + wall.text + caplog.text
        assert secret.encode() not in app.state.setup.database.read_bytes()


@pytest.mark.parametrize("provider", DRIVES)
def test_foreign_file_blocks_entire_cleanup_after_extraction(admin, monkeypatch, provider):
    drive = MovieStage(provider)
    _, uid, revision = start(admin, monkeypatch, drive, [])
    for phase in ("creating", "saving", "moving", "cleaning"):
        assert advance(admin, uid, revision)["phase"] == phase
    foreign = Entry("875", "无关文件.mp4", 1256)
    drive.owned[drive.nested].append(foreign)
    assert advance(admin, uid, revision)["phase"] == "paused"
    assert advance(admin, uid, revision)["phase"] == "paused"
    assert len(drive.writes) == 3
    assert foreign in drive.owned[drive.nested] and drive.owned[drive.account.destination] == [KEPT]
