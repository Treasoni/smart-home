"""Read-only library tracking with protocol fixtures. No NAS or drive connections."""
import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import fnos_acquire as acquire, fnos_discovery, fnos_jobs, fnos_live
from app.database import connect
from app.fnos_main import app
from test_fnos_acquire import inspect
from test_fnos_drive import DriveAPI
from test_fnos_jobs import ADMIN, AUTH, BASE, SEARCH, admin, home, run, subscribe
from test_fnos_pipeline import MOVIE, VIDEO, configure

MOUNTS = ADMIN + "/mounts"


def mount(drive, enabled=True):
    store = app.state.setup
    edit = SimpleNamespace(drive=drive, enabled=enabled)
    store.save(acquire.mount_change(store, edit))
    assert not acquire.mount_change(store, edit)


def offer(admin):
    admin.get("/api/cinema/trending").raise_for_status()
    job = subscribe(admin, MOVIE)
    assert run()["status"] == "review"
    item, = admin.get(SEARCH).json()["items"]
    assert not item["watching"]
    candidate, = item["candidates"]
    return job, candidate["id"]


@pytest.mark.parametrize("provider", acquire.DRIVES)
def test_mounted_without_credentials_only_reads_selected_library(admin, monkeypatch, provider):
    drive, items = DriveAPI(provider), []
    revision = configure(admin, monkeypatch, drive, items)
    mount(provider)
    result = admin.post(ADMIN + "/drives", json=dict(drive=provider, enabled=False, revision=revision + 1))
    result.raise_for_status()
    settings = result.json()["drives"]
    assert [d["drive"] for d in settings if d["mounted"]] == [provider]
    assert not any(d["enabled"] for d in settings)
    assert not acquire.profile(app.state.setup, provider)

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected external search")

    # A precise PanSou result on a mounted drive need not consult other sites.
    monkeypatch.setattr(fnos_discovery, "entries", lambda _: [dict(kind="json", name="test", enabled=True)])
    monkeypatch.setattr(fnos_discovery.sites, "search", forbidden)
    job, candidate = offer(admin)
    jobs = app.state.jobs
    monkeypatch.setattr(fnos_discovery, "find", forbidden)
    jobs.retry(job)
    stale = jobs.claim()
    jobs.watch(candidate)
    jobs.watch(candidate)
    asyncio.run(jobs.process(stale))
    item, = jobs.listing(admin=True)
    assert item["watching"] and item["status"] == "queued" and not item["candidates"]
    assert "watching" not in admin.get(BASE).json()["items"][0]
    clock = [int(time.time())]
    monkeypatch.setattr(fnos_jobs, "time", SimpleNamespace(time=lambda: clock[0], monotonic=time.monotonic))
    first = run()
    assert first["status"] == "submitted" and first["next_run"] == first["updated_at"] + 15
    assert not jobs.claim()

    # Lose all in-memory tickets, wait through a missed polling interval, then
    # deny access. Missing or unreadable data must never imply arrival.
    jobs = app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    clock[0] = first["next_run"]
    second = run()
    assert second["status"] == "submitted" and second["next_run"] == first["next_run"] + 30
    with monkeypatch.context() as patch:
        async def offline(*args):
            raise OSError

        patch.setattr(fnos_live, "_snapshot", offline)
        jobs.retry(job)
        assert run()["status"] == "checking"
    items.append({"Id": "media", "Name": MOVIE["title"], "Type": "Movie", "ParentId": "lib",
                  "PlayAccess": "None", "ProductionYear": 2020, "ProviderIds": {"Tmdb": "817"}})
    jobs.retry(job)
    assert run()["status"] == "checking" and jobs.listing(admin=True)[0]["watching"]
    items[0]["PlayAccess"] = "Full"
    jobs.retry(job)
    assert run()["status"] == "ready"
    jobs.watch(candidate)
    assert not jobs.listing(admin=True)[0]["watching"] and not jobs.claim()
    assert not drive.requests


def test_watch_invalidates_pending_confirmation_and_resumes_search_only_on_request(admin, monkeypatch):
    drive = DriveAPI("quark")
    drive.folders[""] = [VIDEO]
    configure(admin, monkeypatch, drive, [])
    job, candidate = offer(admin)
    jobs, store = app.state.jobs, app.state.setup
    with pytest.raises(HTTPException) as error:
        jobs.watch(candidate)
    assert error.value.status_code == 409
    mount("quark")
    assert acquire.profile(store, "quark")
    path = ADMIN + "/candidates/" + candidate
    _, ticket = inspect(admin, path, store.revision)
    jobs.watch(candidate)
    assert admin.post(path + "/save", json=ticket).status_code == 409
    assert admin.post(path + "/inspect", json={"revision": store.revision}).status_code == 409
    assert admin.post(f"{ADMIN}/requests/{job}/manual", json={
        "url": "https://pan.quark.cn/s/fixture42", "label": "测试电影 2020",
    }).status_code == 409
    mount("quark", False)
    assert acquire.profile(store, "quark") and not acquire.mounted(store)
    assert run()["status"] == "submitted"
    jobs.unwatch(job)
    jobs.unwatch(job)
    assert run()["status"] == "review"
    replacement, = jobs.listing(admin=True)[0]["candidates"]
    assert replacement["id"] != candidate
    with pytest.raises(HTTPException):
        jobs.watch(candidate)
    mount("quark")
    jobs.watch(replacement["id"])
    jobs.cancel(job)
    assert not jobs.claim() and not jobs.listing(admin=True)
    assert subscribe(admin, MOVIE) == job and run()["status"] == "review"
    assert not drive.writes


def test_watch_rejects_demo_wrong_library_and_expired_evidence(admin, monkeypatch):
    with pytest.raises(HTTPException):
        mount("115")
    assert admin.post(f"{ADMIN}/requests/demo/unwatch", json={"revision": 1}).status_code == 409
    configure(admin, monkeypatch, DriveAPI("115"), [])
    mount("115")
    mount("baidu")
    job, candidate = offer(admin)
    jobs, store = app.state.jobs, app.state.setup
    config = acquire.live(store)
    assert acquire.mounted(store) == {"115", "baidu"}
    store.save({"FNOS_LIVE": config.model_copy(update={"library_id": "other"}).model_dump_json()})
    assert not acquire.mounted(store) and not jobs.listing(admin=True)
    with pytest.raises(HTTPException) as error:
        jobs.watch(candidate)
    assert error.value.status_code == 404
    store.save({"FNOS_LIVE": config.model_copy(update={"token": "renewed"}).model_dump_json()})
    assert acquire.mounted(store) == {"115", "baidu"}
    with connect(store.database) as db:
        db.execute("UPDATE fn_candidates SET expires_at=0 WHERE job=?", (job,))
    with pytest.raises(HTTPException) as error:
        jobs.watch(candidate)
    assert error.value.status_code == 409 and not jobs.listing(admin=True)[0]["watching"]


def test_watch_during_pansou_request_prevents_subsequent_site_queries(admin, monkeypatch):
    configure(admin, monkeypatch, DriveAPI("baidu"), [])
    mount("baidu")
    job, candidate = offer(admin)
    jobs = app.state.jobs

    async def intercept(*args):
        jobs.watch(candidate)
        return []

    async def forbidden(*args):
        pytest.fail("should not try fallback sites after tracking starts")

    monkeypatch.setattr(fnos_discovery, "entries", lambda _: [dict(kind="json", name="test", enabled=True)])
    monkeypatch.setattr(fnos_discovery.sources, "search", intercept)
    monkeypatch.setattr(fnos_discovery.sites, "search", forbidden)
    jobs.retry(job)
    assert run()["status"] == "queued"
    assert run()["status"] == "submitted"


def test_mount_routes_reject_stale_revisions_and_family_account(admin, monkeypatch):
    revision = configure(admin, monkeypatch, DriveAPI("115"), [])
    payload = dict(revision=revision, drive="115", enabled=True)
    assert admin.post(MOUNTS, json=dict(payload, drive="other")).status_code == 422
    assert admin.post(MOUNTS, json=dict(payload, credential="stub")).status_code == 422
    response = admin.post(MOUNTS, json=payload)
    response.raise_for_status()
    revision = response.json()["revision"]
    assert admin.post(MOUNTS, json=payload).status_code == 409
    job, candidate = offer(admin)
    watch = f"{ADMIN}/candidates/{candidate}/watch"
    unwatch = f"{ADMIN}/requests/{job}/unwatch"
    for path in (watch, unwatch):
        assert admin.post(path, json={"revision": revision - 1}).status_code == 409
        admin.post(path, json={"revision": revision}).raise_for_status()
        admin.post(path, json={"revision": revision}).raise_for_status()
        assert admin.get(SEARCH).json()["items"][0]["watching"] == (path == watch)
    response = admin.post(ADMIN + "/live", json={"revision": revision, "enabled": False})
    response.raise_for_status()
    assert not app.state.setup.values.get(acquire.MOUNTS)
    assert not any(d["mounted"] for d in response.json()["drives"])
    admin.post("/api/admin/logout", json={}).raise_for_status()
    for path in (MOUNTS, watch, unwatch):
        body = payload if path == MOUNTS else {"revision": revision}
        assert admin.post(path, json=body, auth=AUTH).status_code == 401


def test_removed_bundled_pansou_never_reuses_saved_endpoint_or_token(monkeypatch):
    store = SimpleNamespace(values={"FNOS_PANSOU_BUNDLED": "1", "FNOS_PANSOU_URL": "https://other.test",
                                    "FNOS_PANSOU_TOKEN": "external-token"})
    monkeypatch.delenv("FNOS_BUNDLED_PANSOU_URL", raising=False)
    assert fnos_discovery._pan(store) == ("", "")
    monkeypatch.setenv("FNOS_BUNDLED_PANSOU_URL", "https://other.test")
    assert fnos_discovery._pan(store) == ("", "")
    monkeypatch.setenv("FNOS_BUNDLED_PANSOU_URL", "http://pansou:8888")
    assert fnos_discovery._pan(store) == ("http://pansou:8888", "")
