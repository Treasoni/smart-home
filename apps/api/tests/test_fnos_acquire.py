"""No network. Exercise ticket boundaries, restart, cancellation and library switching."""
import asyncio
from dataclasses import replace
from pathlib import PurePosixPath
from types import SimpleNamespace

import pytest

from app import fnos_acquire, fnos_catalog, fnos_drive, fnos_jobs, fnos_live, setup_checks
from app.database import connect
from app.fnos_main import app
from test_fnos_jobs import (ADMIN, BASE, CONFIG, EDIT, MOVIE, NEXT, SEARCH, SHARE, admin, available,
                            count, home, run, subscribe)
from test_fnos_drive import DriveAPI
from test_fnos_pipeline import MOVIE as REAL, VIDEO, configure

LIVE = ADMIN + "/live"
DRIVES = ADMIN + "/drives"
LOGIN = ADMIN + "/libraries"


def test_review_queue_reserves_slots_for_115_and_authorized_drives():
    candidates = [SimpleNamespace(key=f"{drive}:{index}") for drive in ("baidu", "quark", "aliyun", "115")
                  for index in range(8)]
    store = SimpleNamespace(values={})
    ranked = fnos_acquire.prioritize(store, candidates)
    assert [item.key for item in ranked[:4]] == ["115:0", "quark:0", "baidu:0", "115:1"]
    store.values["FNOS_SAVE_115"] = '{"destination":"1"}'
    assert all(item.key.startswith("115:") for item in fnos_acquire.prioritize(store, candidates)[:8])


def manual(admin, key="115", card=NEXT):
    admin.post(SEARCH, json={"revision": 1, "mode": "manual"}).raise_for_status()
    job = subscribe(admin, card)
    url = {"115": "115.com", "quark": "pan.quark.cn", "baidu": "pan.baidu.com"}[key]
    share = dict(label="回声航线 2026", url=f"https://{url}/s/1stub", files=[
        "回声航线.2026.S01E13.mkv", "回声航线.2026.S02E13.预告.mkv", "合集/回声航线.2026.S02E13.mkv",
        "回声航线.2026.S02E13-E14.mkv", "回声航线.2025.S02E13.mkv", "回声航线.2026.S02E14.mkv",
    ]) if card == NEXT else SHARE
    admin.post(f"{ADMIN}/requests/{job}/manual", json=share).raise_for_status()
    item, = admin.get(SEARCH).json()["items"]
    candidate, = item["candidates"]
    assert candidate["drive"] == key
    path = ADMIN + "/candidates/" + candidate["id"]
    return job, path


def inspect(admin, path, revision):
    response = admin.post(path + "/inspect", json={"revision": revision})
    response.raise_for_status()
    selected, = response.json()["files"]
    return selected, {"ticket": selected["ticket"], "revision": revision, "authorized": True}


def check(admin, job):
    admin.post(f"{ADMIN}/requests/{job}/retry", json={}).raise_for_status()
    return run()["status"]


@pytest.mark.parametrize("provider", ["115", "quark", "baidu"])
def test_collection_episode_demo_never_uses_real_network(admin, monkeypatch, provider):
    monkeypatch.setattr(fnos_drive, "_client", lambda: pytest.fail("demo used a real client"))
    job, path = manual(admin, provider)
    selected, body = inspect(admin, path, 2)
    assert selected["path"] == "合集/回声航线.2026.S02E13.mkv"
    assert admin.post(path + "/save", json=body | {"destination": "/"}).status_code == 422
    assert admin.post(path + "/save", json=body).status_code == 202
    assert run()["status"] == "verifying" and count() == 0
    app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    assert check(admin, job) == "submitted" and count() == 1
    assert available(admin, NEXT)["status"] == "missing"
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_operations SET visible_at=1")
    assert check(admin, job) == "ready"
    assert available(admin, NEXT)["status"] == "present"
    assert available(admin, dict(NEXT, episode=14))["status"] == "missing"
    assert admin.post(path + "/save", json=body).status_code == 202
    assert count() == 1


@pytest.mark.parametrize("change", ["logout", "cancel", "expiry", "revision", "change_share"])
def test_inspection_ticket_dies_on_change(admin, change):
    job, path = manual(admin, "quark", MOVIE)
    _, body = inspect(admin, path, 2)
    if change == "logout":
        admin.post("/api/admin/logout", json={}).raise_for_status()
        admin.post("/api/admin/login", json={"password": "test-fnos-temporary"}).raise_for_status()
    elif change == "cancel":
        admin.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
    elif change == "expiry":
        tickets = app.state.jobs.tickets.entries
        _, binding, value = tickets[body["ticket"]]
        tickets[body["ticket"]] = (0, binding, value)
    elif change == "revision":
        admin.post(CONFIG, json=dict(EDIT, revision=2, library_id="animation")).raise_for_status()
    else:
        admin.post(f"{ADMIN}/requests/{job}/manual", json=SHARE).raise_for_status()
    assert admin.post(path + "/save", json=body).status_code == 409
    with connect(app.state.setup.database) as db:
        assert not db.execute("SELECT 1 FROM fn_saves").fetchone()


def test_login_ticket_is_scoped_and_nas_password_not_retained(admin, monkeypatch):
    async def authorize(url, username, password):
        assert (username, password) == ("family", "temporary-password")
        return "temporary-authorization"

    async def libraries(url, token):
        assert token == "temporary-authorization"
        return [{"id": "films", "name": "电影"}]

    async def probe(config):
        assert config.token == "temporary-authorization"

    async def tmdb(*args):
        return None

    monkeypatch.setattr(fnos_live, "authorize", authorize)
    monkeypatch.setattr(fnos_live, "libraries", libraries)
    monkeypatch.setattr(fnos_live, "probe", probe)
    monkeypatch.setattr(setup_checks, "verify", tmdb)
    admin.post(CONFIG, json=dict(EDIT, revision=1, tmdb_enabled=True, tmdb_token="test")).raise_for_status()
    assert admin.post(LIVE, json={"enabled": True, "revision": 2}).status_code == 409
    admin.post(SEARCH, json={"revision": 2, "mode": "manual"}).raise_for_status()
    draft = dict(revision=3, url="https://nas.test/v/", username="family", password="temporary-password")
    discovery = admin.post(LOGIN, json=draft)
    assert discovery.json()["libraries"][0]["name"] == "电影" and "temporary-" not in discovery.text
    connect_body = dict(revision=3, enabled=True, url=draft["url"], ticket=discovery.json()["ticket"], library="films")
    assert admin.post(LIVE, json=dict(connect_body, url="https://another.test")).status_code == 409
    resp = admin.post(LIVE, json=connect_body)
    assert resp.json()["live"]["enabled"] and "temporary-" not in resp.text
    assert "temporary-password" not in str(app.state.setup.values)
    assert b"temporary-" not in app.state.setup.database.read_bytes()
    assert admin.post(SEARCH, json={"revision": 4, "mode": "demo"}).status_code == 409
    assert admin.post(CONFIG, json=dict(EDIT, revision=4)).status_code == 409
    assert admin.post(BASE, json=MOVIE).status_code == 422
    drive = dict(drive="115", revision=4, enabled=True, destination="721", credential="test=private-cookie")
    assert admin.post(DRIVES, json=dict(drive, destination="0")).status_code == 422
    assert "private-cookie" not in admin.post(DRIVES, json=drive).text
    assert admin.post(DRIVES, json=dict(drive, revision=5, destination="722", credential="")).status_code == 422
    saved = admin.post(LIVE, json=dict(revision=5, enabled=False)).json()
    assert not saved["live"]["enabled"] and not any(row["enabled"] for row in saved["drives"])
    assert "temporary-" not in str(app.state.setup.values) and "private-cookie" not in str(app.state.setup.values)


def queued(admin, monkeypatch):
    drive = DriveAPI("115")
    drive.folders[""] = [VIDEO]
    rev = configure(admin, monkeypatch, drive, [])
    admin.get("/api/cinema/trending").raise_for_status()
    job = subscribe(admin, REAL)
    run()
    candidate, = admin.get(SEARCH).json()["items"][0]["candidates"]
    path = ADMIN + "/candidates/" + candidate["id"]
    _, body = inspect(admin, path, rev)
    admin.post(path + "/save", json=body).raise_for_status()
    return drive, job, rev


@pytest.mark.parametrize("interrupt", ["cancel", "settings", "restart", "conflict"])
def test_commit_boundary_and_recovery(admin, monkeypatch, interrupt):
    drive, job, revision = queued(admin, monkeypatch)
    jobs = app.state.jobs
    if interrupt == "conflict":
        drive.destination = [replace(VIDEO, id="51")]
        assert run()["status"] == "waiting" and not drive.writes
        assert check(admin, job) == "review"
        return

    async def intercept(*args, before_write):
        if interrupt == "restart":
            assert before_write()
            raise asyncio.CancelledError
        if interrupt == "cancel":
            jobs.cancel(job)
        else:
            app.state.setup.save({"FNOS_SAVE_115": ""})
            jobs.changed()
        assert not before_write()
        return fnos_drive.Outcome("failed", "invalid")

    monkeypatch.setattr(fnos_drive, "save", intercept)
    if interrupt == "restart":
        with pytest.raises(asyncio.CancelledError):
            run()
        app.state.jobs = fnos_jobs.Jobs(app.state.setup)
        assert check(admin, job) == "verifying"
        with connect(app.state.setup.database) as db:
            plan = fnos_acquire.Plan.read(app.state.setup, jobs._save(db, job))
            assert not plan.share.share_id and not plan.share.code
        drive.destination = [replace(VIDEO, id="49")]
        assert check(admin, job) == "submitted" and not drive.writes
    else:
        run()
        with connect(app.state.setup.database) as db:
            assert not jobs._save(db, job)
        assert not drive.writes


@pytest.mark.parametrize("path", [
    "第七个秋天.2025.S02E13.mkv", "第七个秋天 2015.mp4", "第七个秋天.2025.mkv.exe",
    "第七个秋天 2025 预告.mkv", "其他电影.2025.mp4", "第七个秋天.2025/其他电影.mkv",
])
def test_reject_non_movie_or_wrong_title(path):
    assert not fnos_acquire.match(fnos_catalog.Card(**MOVIE), fnos_drive.File("1", PurePosixPath(path).name, 55, path))
