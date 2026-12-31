"""Large cloud libraries, incremental refresh, and restart safety. No real drive is used."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

from app import fnos_drive_library as library, fnos_skill_quark, fnos_steward
from app.database import connect
from app.fnos_main import app
from app.fnos_skill_types import Entry, SkillError
from test_fnos_drive_library import (D, FILM, SHOW, catalog, home, invalid, login, native, paths, portal, post,
                                     preview, state, status, tick, wait, wall, worker)
from test_fnos_skill_quark import AUTH, page, server


def inventory():
    with connect(app.state.setup.database) as db:
        return list(library.inventory(app.state.setup, db))


def test_no_tables():
    with sqlite3.connect(":memory:") as db:
        for func in (library.inventory, library.pending):
            assert not list(func(SimpleNamespace(), db))


def test_hundreds_of_folders_reuse_unchanged_files(wall, native, monkeypatch):
    native.tree["a"] = [Entry(f"d{i}", f"第{i}个电影目录", True) for i in range(425)]
    for i in range(425):
        native.tree[f"d{i}"] = [Entry(f"m{i}", f"海岸线{i}.2024.mkv", False, 1600)]
    initial = preview(wall)
    assert initial["count"] == 425 and initial["progress"]["folders"] == 426
    root = post(wall, D, "folders", ticket=paths(wall, D)["inbox"], offset=400)
    assert root["total"] == 425 and len(root["folders"]) == 25
    native.tree["d4"].append(Entry("new", "新片.2025.720p.mp4", False, 1000))
    post(wall, D, "collection", action="scan")
    after = wait(wall)
    assert after["count"] == 426 and after["progress"]["reused"] == 424
    assert not library.titles(app.state.skills) and not native.copies
    with connect(app.state.setup.database) as db:
        assert db.execute("select count(*) from fn_drive_parts").fetchone()[0] == 425
        assert not db.execute("select 1 from fn_drive_stage").fetchone()
        assert all("海岸线".encode() not in row[0] for row in db.execute("select payload from fn_drive_parts"))


def test_interrupt_resume_and_restart_preserve_previous_index_and_edits(wall, native, monkeypatch):
    preview(wall)
    original = next(i for i in catalog(wall) if i["path"] == FILM.name)
    post(wall, D, "collection/correct", item=original["id"], match=dict(title="海边来信", year="2025"))
    post(wall, D, "collection", action="show")
    was = library.titles(app.state.skills)
    native.tree["a"].append(Entry("healthy", "补充", True))
    native.tree["healthy"] = [Entry("fresh", "新增一部.2025.mkv", False, 222)]
    listing = native.listing

    async def fail(drive, auth, parent):
        if parent == "a1":
            raise SkillError("网盘读取中断")
        return await listing(drive, auth, parent)

    monkeypatch.setattr(native, "listing", fail)
    post(wall, D, "collection", action="watch")
    failure = wait(wall)
    assert failure["resume"] and not failure["automatic"] and failure["progress"]["folders"] == 2
    assert library.titles(app.state.skills) == was
    # Fresh process state, same encrypted credentials and staging database.
    monkeypatch.setattr(native, "listing", listing)
    app.state.setup._drive_snapshots.clear()
    library.initialize(app.state.skills)
    native.calls.clear()
    post(wall, D, "collection", action="scan")
    result = wait(wall)
    assert result["progress"]["resumed"] == 1 and not result["resume"]
    assert "healthy" not in native.calls and result["count"] == 3
    assert any(row["title"] == "海边来信" for row in library.titles(app.state.skills))
    post(wall, D, "collection", action="restart")
    assert wait(wall)["progress"]["resumed"] == 0 and "healthy" in native.calls


def test_first_scan_failure_does_not_block_other_roots_or_expose_future_results(wall, native, monkeypatch):
    listing = native.listing

    async def fail(drive, auth, parent):
        if parent == "a1":
            raise TimeoutError
        return await listing(drive, auth, parent)

    monkeypatch.setattr(native, "listing", fail)
    assert "超时" in preview(wall)["message"]
    invalid(wall, action="show")
    native.tree["b"] = [Entry("other", "另一部.2026.mkv", False, 300)]
    post(wall, D, "collection", action="add", source=paths(wall, D)["library"])
    assert wait(wall)["resume"]
    post(wall, D, "collection", action="show")
    assert [row["title"] for row in library.titles(app.state.skills)] == ["另一部"]
    monkeypatch.setattr(native, "listing", listing)
    post(wall, D, "collection", action="scan")
    assert wait(wall)["count"] == 3
    assert [row["title"] for row in library.titles(app.state.skills)] == ["另一部"]
    post(wall, D, "collection", action="show")
    assert len(library.titles(app.state.skills)) == 3


def test_single_blob_upgrade_keeps_manual_titles_and_migrates_after_scan(wall, native):
    preview(wall)
    original = next(i for i in catalog(wall) if i["path"] == FILM.name)
    post(wall, D, "collection/correct", item=original["id"], match=dict(title="海边来信", year="2025"))
    center = app.state.skills
    state = worker.profile(center.store, D)
    config, slot = state["collection"], state["slot"]
    rows = library._load(center, slot, config)
    old = {fid: {key: value for key, value in row.items() if key not in ("root", "single", "subtitles")}
           for fid, row in rows.items()}
    with connect(center.store.database) as db:
        library.index.clear(center.store, db, slot)
        db.execute("INSERT INTO fn_drive_index VALUES(?,?,?)",
                   (slot, config["scope"], center.store.box.encrypt(json.dumps(old).encode())))
    assert any(r["film"]["title"] == "海边来信" for r in inventory())
    post(wall, D, "collection", action="scan")
    assert wait(wall)["count"] == 2
    assert any(r["film"]["title"] == "海边来信" for r in inventory())
    with connect(center.store.database) as db:
        assert db.execute("select count(*) from fn_drive_parts").fetchone()[0] == 1  # two videos share a folder
        assert not db.execute("select 1 from fn_drive_index").fetchone()


def test_multiple_roots_share_only_after_review_and_can_remove_one(wall, native):
    preview(wall)
    post(wall, D, "collection", action="show")
    native.tree["b"] = [Entry("maybe", "不确定.mkv", False, 14), Entry("film", "另一部.2026.mkv", False, 3),
                        Entry("sub", "另一部.2026.zh.srt", False, 40), Entry("aux", "其他.srt", False, 30)]
    invalid(wall, action="add", source=paths(wall, D)["inbox"])
    post(wall, D, "collection", action="add", source=paths(wall, D)["library"])
    summary = wait(wall)
    assert summary["count"] == 3 and summary["review"] == 1
    assert [row["shared"] for row in summary["sources"]] == [True, False]
    assert len(library.titles(app.state.skills)) == 2
    assert len(inventory()) == 4 and any(row["film"] is None for row in inventory())
    assert next(r for r in inventory() if r["path"] == "另一部.2026.mkv")["subtitles"] == ["另一部.2026.zh.srt"]
    with connect(app.state.setup.database) as db:
        assert list(library.pending(app.state.setup, db)) == [dict(drive=D, count=1)]
    missing = next(row for row in catalog(wall) if row["path"].endswith("/不确定.mkv"))
    post(wall, D, "collection/correct", item=missing["id"], ignore=True)
    assert len(inventory()) == 3
    post(wall, D, "collection", action="show")
    assert len(library.titles(app.state.skills)) == 3
    invalid(wall, action="copy", copy=True, target=paths(wall, D)["library"])
    post(wall, D, "collection", action="forget", source=summary["sources"][0]["key"])
    assert len(library.titles(app.state.skills)) == len(inventory()) == 1
    assert status(wall, D)["collection"]["source"] == "/电影库"
    assert len(native.tree["b"]) == 4 and not native.copies


def test_arrival_refresh_avoids_other_folders_and_rechecks_consent(wall, native):
    preview(wall)
    post(wall, D, "collection", action="share_watch")
    assert wait(wall)["automatic"]
    center = app.state.skills
    root = worker.profile(center.store, D)["collection"]["source"]
    native.tree["a"].append(Entry("leaf", "新片", True))
    native.tree["leaf"] = [Entry("fresh", "新增.2024.mkv", False, 1000)]
    with connect(center.store.database) as db:
        library.received(center.store, db, D, [*root, ["leaf", "新片", ""]])
        library.received(center.store, db, D, [["b", "电影库", "2"]])
        assert db.execute("select count(*) from fn_drive_refresh").fetchone()[0] == 1
    native.calls.clear()
    wall.portal.call(center.tick)
    result = wait(wall)
    assert "新片所在目录" in result["message"] and result["count"] == 3
    assert "a1" not in native.calls and "leaf" in native.calls and not native.copies
    post(wall, D, "collection", action="pause")
    with connect(center.store.database) as db:
        library.received(center.store, db, D, root)
        assert not db.execute("select 1 from fn_drive_refresh").fetchone()


def test_cautious_skips_scheduled_copy_but_not_manual(wall, native):
    preview(wall)
    app.state.setup.save({fnos_steward.MODE: "cautious"})
    post(wall, D, "collection", action="watch", copy=True, target=paths(wall, D)["library"])
    assert wait(wall)["automatic"] and not native.copies
    native.tree["a"].append(Entry("new", "新片.2026.mp4", False, 345))
    assert tick(wall)["count"] == 3 and not native.copies
    post(wall, D, "collection", action="pause")
    post(wall, D, "collection", action="copy", copy=True)
    assert wait(wall)["copied"] == 3


@pytest.mark.parametrize("drive", worker.DRIVES)
def test_new_dedicated_root_does_not_reuse_existing_media_or_imply_sharing(wall, monkeypatch, drive):
    lib = portal(wall, monkeypatch, drive)
    original = lib.tree[lib.root].copy()
    lib.tree["base"] = [FILM]

    async def make(which, auth, parent, name):
        assert parent == lib.root and name == "影视墙新片"
        lib.tree[parent].append(Entry("target", name, True, identity="created"))
        lib.tree["target"] = []
        return "target"

    monkeypatch.setattr(worker.web_adapter(drive), "mkdir", make)
    post(wall, drive, "receive", dedicated=True, enabled=True)
    result = status(wall, drive)
    assert result["receiving"] and result["destination"] == "/影视墙新片" and not result.get("collection")
    post(wall, drive, "receive", enabled=False)
    invalid(wall, "receive", drive=drive, enabled=True, dedicated=True)
    assert lib.tree[lib.root][:-1] == original and lib.tree["base"] == [FILM] and not lib.writes
    assert not status(wall, drive)["receiving"]


def test_quark_personal_directory_over_500_checks_every_page(server):
    calls, responses = server
    files = [Entry(f"{i + 1:032x}", f"影片{i}.2025.mkv", False, 123) for i in range(530)]
    responses.extend(page("0", files[i:i+50], len(files)) for i in range(0, len(files), 50))
    assert asyncio.run(fnos_skill_quark.listing("quark", AUTH, "0")) == files
    assert len(calls) == 11
