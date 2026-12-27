"""No network. Exercise the durable worker and administrator / family boundaries."""
import asyncio
from dataclasses import replace

import pytest

from fastapi import HTTPException

from app import fnos_acquire as acquire, fnos_bundle_demo as demo, fnos_bundles as bundles, fnos_drive, fnos_jobs
from app.database import connect
from app.fnos_main import app
from app.fnos_requests import Destination
from test_fnos_jobs import (ADMIN, AUTH, BASE, CONFIG, EDIT, MOVIE, NEXT, SEARCH, admin, available,
                            count, home, subscribe)
from test_fnos_follows import SEASON, follow


def setup(admin, provider="115", target=NEXT, follow_season=False):
    admin.post(SEARCH, json={"revision": 1, "mode": "manual"}).raise_for_status()
    if follow_season:
        follow(admin, SEASON)
        job = admin.get(BASE).json()["items"][0]["id"]
    else:
        job = subscribe(admin, target)
    sample = f"{ADMIN}/requests/{job}/sample-bundle"
    response = admin.post(sample, json={"revision": 2, "drive": provider})
    assert response.status_code == 200, response.text
    candidate, = admin.get(SEARCH).json()["items"][0]["candidates"]
    path = ADMIN + "/candidates/" + candidate["id"]
    response = admin.post(path + "/inspect", json={"revision": 2, "bundle": True})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["demo"] and result["bundle"] == {"staging": demo.STAGING, "bytes": 10 * 1024**3, "count": 4}
    file, = result["files"]
    if target == NEXT:
        assert file["name"] == "回声航线.2026.S02E13.mkv"
        assert file["path"] == "回声航线.2026/Season 02/E13.mkv"
    return job, path, {"revision": 2, "bundle": True, "authorized": True, "ticket": file["ticket"]}


def start(admin, *args, **kwargs):
    job, path, body = setup(admin, *args, **kwargs)
    for _ in range(2):
        response = admin.post(path + "/save", json=body)
        assert response.status_code == 202, response.text
    task, = admin.get(SEARCH).json()["bundles"]
    return job, task["id"]


def record():
    with connect(app.state.setup.database) as db:
        return db.execute("SELECT * FROM fn_bundles").fetchone()


def step():
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_bundles SET next_run=0 WHERE next_run IS NOT NULL")
    asyncio.run(app.state.jobs.bundles.tick())
    return record()


def until(phase):
    for _ in range(20):
        row = record()
        if row["phase"] == phase:
            return row
        assert row["next_run"] is not None, dict(row) | {"plan": "..."}
        step()
    pytest.fail(f"worker did not reach {phase}")


def drive(uid):
    return demo.Demo(app.state.setup, uid)


def change(uid, edit):
    disk = drive(uid)
    data = disk.read()
    edit(data)
    with connect(app.state.setup.database) as db:
        disk._save(db, data)


@pytest.mark.parametrize("provider", ["115", "quark", "baidu"])
@pytest.mark.parametrize("target", [MOVIE, NEXT])
def test_move_only_the_target_cleanup_and_verify_index(admin, monkeypatch, target, provider):
    monkeypatch.setattr(fnos_drive, "_client", lambda: pytest.fail("real drive in simulation"))
    job, uid = start(admin, provider, target, follow_season=target == NEXT)
    baseline = drive(uid).read()[demo.STAGING]
    for _ in range(20):
        # Reconstruct the server before every stage, including between writes and verification.
        app.state.jobs = fnos_jobs.Jobs(app.state.setup)
        row = step()
        if row["phase"] == "done":
            break
        assert row["next_run"] is not None, row["message"]
    assert row["phase"] == "done" and row["removed"] == 3
    contents = drive(uid).read()
    selected, = contents[demo.DESTINATION]
    assert contents == {demo.DESTINATION: [selected], demo.STAGING: baseline}
    assert selected.path == ("回声航线.2026.S02E13.mkv" if target == NEXT else "第七个秋天.2025.mkv")
    assert count() == 1 and available(admin, target)["status"] == "missing"
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_operations SET visible_at=0")
    app.state.jobs.retry(job)
    asyncio.run(app.state.jobs.process(app.state.jobs.claim()))
    assert app.state.jobs.get(job)["status"] == "ready"
    assert count() == 1 and available(admin, target)["status"] == "present"
    if target == NEXT:
        assert available(admin, dict(NEXT, episode=14))["status"] == "missing"
        assert admin.get(BASE).json()["follows"][0]["status"] == "caught_up"
    family = admin.get(BASE).text
    assert all(x not in family for x in (uid, "1simulation", "模拟临时区", selected.path, "ticket", "bundles"))
    assert selected.path.encode() not in app.state.setup.database.read_bytes()
    assert admin.post(f"{ADMIN}/bundles/{uid}/retry", json={"revision": 2}).status_code == 409


def test_bundle_requires_separate_scoped_authorization(admin):
    _, path, body = setup(admin)
    assert admin.post(path + "/save", json=body | {"authorized": False}).status_code == 422
    assert admin.post(path + "/save", json=body | {"folder": "unsafe"}).status_code == 422
    assert admin.post(path + "/save", json=body | {"bundle": False}).status_code == 409
    assert not record()
    admin.post(path + "/save", json=body).raise_for_status()
    uid = record()["id"]
    admin.post("/api/admin/logout", json={}).raise_for_status()
    assert admin.get(SEARCH, auth=AUTH).status_code == 401
    assert admin.post(f"{ADMIN}/bundles/{uid}/retry", json={"revision": 2}, auth=AUTH).status_code == 401
    assert admin.post(path + "/save", json=body, auth=AUTH).status_code == 401


@pytest.mark.parametrize("phase", ["saving", "renaming", "moving", "cleaning", "removing", "finishing"])
def test_unexpected_file_never_deleted(admin, phase):
    _, uid = start(admin)
    until(phase)
    foreign = bundles.Entry("extra", "我的文件.txt", 3)
    def insert(folders):
        root = next((k for k in folders if k not in (demo.DESTINATION, demo.STAGING)), demo.STAGING)
        folders[root].append(foreign)
    change(uid, insert)
    before = drive(uid).read()
    for _ in range(4):
        step()
    assert drive(uid).read() == before
    if phase != "finishing":
        assert admin.get(SEARCH).json()["bundles"][0]["phase"] == "paused"


@pytest.mark.parametrize("problem", ["destination", "changed_id", "changed_folder", "changed_size", "cancel"])
def test_changed_destination_or_ownership_stops_cleanup(admin, problem):
    job, uid = start(admin)
    until("cleaning")
    def sabotage(folders):
        if problem == "destination":
            folders[demo.DESTINATION].clear()
        elif problem == "changed_folder":
            folders[demo.STAGING][-1] = replace(folders[demo.STAGING][-1], id="unknown")
        elif problem != "cancel":
            row = folders[demo.DESTINATION][0]
            folders[demo.DESTINATION][0] = replace(row, id="other") if problem == "changed_id" else replace(row, size=33)
    change(uid, sabotage)
    if problem == "cancel":
        admin.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
    before = drive(uid).read()
    step()
    state, = admin.get(SEARCH).json()["bundles"]
    assert state["phase"] == "paused" and drive(uid).read() == before
    result = admin.post(f"{ADMIN}/bundles/{uid}/retry", json={"revision": 2})
    assert result.status_code == (409 if problem == "cancel" else 200)
    step()
    assert drive(uid).read() == before


@pytest.mark.parametrize("action", ["submit", "rename", "move", "remove"])
def test_lost_result_reconciles_without_duplicate_write(admin, monkeypatch, action):
    _, uid = start(admin)
    original = getattr(demo.Demo, action)
    writes = []
    async def lose(self, *args, **kwargs):
        await original(self, *args, **kwargs)
        writes.append(args[2])
        raise fnos_drive.DriveError("network")
    monkeypatch.setattr(demo.Demo, action, lose)
    until("done")
    assert len(writes) == (4 if action == "remove" else 1)
    assert len(drive(uid).read()[demo.DESTINATION]) == count() == 1


def test_never_adopt_by_name_after_lost_creation_receipt(admin, monkeypatch):
    _, uid = start(admin)
    original = demo.Demo.mkdir
    async def lose(self, *args, **kwargs):
        await original(self, *args, **kwargs)
        raise fnos_drive.DriveError("network")
    monkeypatch.setattr(demo.Demo, "mkdir", lose)
    step()
    before = drive(uid).read()
    assert len(before[demo.STAGING]) == 2
    assert step()["next_run"] is None
    assert drive(uid).read() == before and count() == 0


def test_cancellation_between_preflight_and_write_blocks_dispatch(admin, monkeypatch):
    job, uid = start(admin)
    until("created")
    original = demo.Demo.submit
    async def cancel(self, *args, **kwargs):
        admin.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
        await original(self, *args, **kwargs)
    before = drive(uid).read()
    monkeypatch.setattr(demo.Demo, "submit", cancel)
    assert step()["next_run"] is None
    assert drive(uid).read() == before and not count()


def test_switch_library_and_back_does_not_cross_scopes(admin):
    job, uid = start(admin)
    until("created")
    before = drive(uid).read()
    admin.post(CONFIG, json=dict(EDIT, revision=2, library_id="animation")).raise_for_status()
    assert not admin.get(SEARCH).json()["bundles"]
    assert admin.post(f"{ADMIN}/bundles/{uid}/retry", json={"revision": 3}).status_code == 409
    step()
    admin.post(CONFIG, json=dict(EDIT, revision=3)).raise_for_status()
    assert step()["next_run"] is None
    assert drive(uid).read() == before and not count()


@pytest.mark.parametrize("provider,destination,staging", [
    ("115", "321", "321"), ("quark", "a" * 32, "A" * 32), ("baidu", "/Media", "/media/TMP"),
    ("baidu", "/媒体/电影", "/媒体"), ("baidu", "/影片", "/"), ("115", "456", "0"),
])
def test_staging_must_be_separate_and_non_root(admin, monkeypatch, provider, destination, staging):
    monkeypatch.setattr(acquire, "live", lambda _: True)
    edit = Destination(revision=1, drive=provider, destination=destination, staging=staging,
                       enabled=True, credential="BDUSS=test-only")
    with pytest.raises(HTTPException) as problem:
        acquire.drive_change(app.state.setup, edit)
    assert problem.value.status_code == 422


def test_cancel_before_move_allows_new_selection_but_never_old_cleanup(admin):
    job, uid = start(admin)
    until("saving")
    before = drive(uid).read()
    admin.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
    assert subscribe(admin, NEXT) == job
    state, = admin.get(SEARCH).json()["bundles"]
    assert state["phase"] == "paused" and not state["retryable"]
    assert admin.post(f"{ADMIN}/bundles/{uid}/retry", json={"revision": 2}).status_code == 409
    admin.post(f"{ADMIN}/requests/{job}/sample-bundle", json={"revision": 2, "drive": "quark"}).raise_for_status()
    step()
    assert drive(uid).read() == before


def test_never_repeat_async_remove_while_old_entries_are_still_visible(admin):
    _, uid = start(admin)
    until("cleaning")
    before = drive(uid).read()
    assert step()["phase"] == "removing"
    after = drive(uid).read()
    with connect(app.state.setup.database) as db:
        drive(uid)._save(db, before)
    row = step()
    assert row["phase"] == "removing" and row["next_run"] and drive(uid).read() == before
    with connect(app.state.setup.database) as db:
        drive(uid)._save(db, after)
    until("done")
    assert len(drive(uid).read()[demo.DESTINATION]) == 1


def test_same_name_and_size_replacement_in_staging_halts_all_deletion(admin):
    _, uid = start(admin)
    until("cleaning")
    def swap(folders):
        for key, rows in folders.items():
            if key not in (demo.STAGING, demo.DESTINATION):
                for index, entry in enumerate(rows):
                    if not entry.folder:
                        rows[index] = replace(entry, id="unrelated")
                        return
        pytest.fail("fixture has no temporary files")
    change(uid, swap)
    before = drive(uid).read()
    assert step()["next_run"] is None and drive(uid).read() == before
