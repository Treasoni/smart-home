"""Organizer integration tests with local fake drives, encrypted storage and real admin sessions."""
import asyncio
import threading
import time

import pytest

from app import fnos_drive_library as library, fnos_skill_worker as worker, fnos_skills
from app.fnos_main import app
from app.fnos_skill_types import Entry
from test_fnos_jobs import AUTH, CONFIG, EDIT, home
from test_fnos_quality import wall
from test_fnos_receive import enable, portal
from test_fnos_skills import API, FILM, SECRET, SHOW, login, model, native, paths, post, state, status

D = "quark"


def wait(client, drive=D):
    for _ in range(150):
        current = status(client, drive)
        if not current["running"]:
            return current["collection"]
        time.sleep(.01)
    pytest.fail("Scan still running")


def preview(client, drive=D):
    login(client, drive)
    post(client, drive, "collection", action="preview", source=paths(client, drive)["inbox"])
    return wait(client, drive)


def catalog(client, drive=D, **options):
    return post(client, drive, "collection/items", **options)["items"]


def tick(client):
    center = app.state.skills
    slot = worker.profile(center.store, D)["slot"]
    data = center.journal.read(slot)
    data["catalog"]["due"] = 0
    center.journal.put(slot, data)
    client.portal.call(center.tick)
    return wait(client)


def invalid(client, operation="collection", **kwargs):
    data = dict(drive=D, revision=state(client)["revision"]) | kwargs
    assert client.post(API + "/" + operation, json=data).status_code == 422


@pytest.mark.parametrize("drive", worker.DRIVES)
def test_recursive_review_private_until_explicitly_shared(wall, native, drive):
    native.tree["a1"] = [Entry("r", "改错片名.mkv", False, 2), Entry("z", "潮汐邮局.2026.4k.mp4", False, 112),
                         Entry("not", "下载中.2025.mp4", False, 1), Entry("side", "下载中.2025.mp4.aria2", False, 5),
                         Entry("cam", "IMG_20261221.mp4", False, 99), Entry("extra", "预告.2026.mp4", False, 99)]
    result = preview(wall, drive)
    assert result["count"] == 3 and result["review"] == 1 and not result["automatic"]
    center = app.state.skills
    assert library.titles(center) == []
    rows = catalog(wall, drive, review=True)
    assert len(rows) == 1 and rows[0]["path"] == "下级/改错片名.mkv"
    assert catalog(wall, drive, offset=1, review=True) == []
    assert len(catalog(wall, drive, query="潮汐")) == 2
    assert not native.copies and not native.requests and "b" not in native.calls
    match = dict(title="海边来信", year="2025", season=2, episode=5, tmdb=330)
    post(wall, drive, "collection/correct", item=rows[0]["id"], match=match)
    assert not catalog(wall, drive, review=True)
    post(wall, drive, "collection", action="show")
    exposed = library.titles(center)
    assert len(exposed) == 4 and len(set(item["id"] for item in exposed)) == 4
    assert {i["quality"] for i in exposed if i["title"] == "潮汐邮局"} == {"4k", "1080p"}
    assert all(set(item) == {"drive", "id", "size", "quality", *match} for item in exposed)
    assert any(match.items() <= item.items() for item in exposed)
    assert all(s not in str(exposed) for s in [SECRET, "改错片名", "下级", ".mp4", ".mkv"])
    for value in [SECRET, "海边来信", "改错片名", "潮汐邮局", "下级"]:
        assert value.encode() not in center.store.database.read_bytes()
    post(wall, drive, "collection", action="scan")
    assert wait(wall, drive)["count"] == 4
    restarted = fnos_skills.Center(center.store)
    assert library.titles(restarted) == exposed
    post(wall, drive, "collection/correct", item=rows[0]["id"], ignore=True)
    assert len(library.titles(center)) == 3
    post(wall, drive, "collection/correct", item=rows[0]["id"], ignore=False)
    assert len(library.titles(center)) == 4
    native.tree["a1"][0] = Entry("newfile", "改错片名.mkv", False, 2)
    post(wall, drive, "collection", action="scan")
    assert wait(wall, drive)["count"] == 3 and len(catalog(wall, drive, review=True)) == 1
    post(wall, drive, "collection", action="hide")
    assert library.titles(center) == []
    post(wall, drive, "collection", action="remove")
    assert "collection" not in status(wall, drive) and not native.copies and not native.requests


@pytest.mark.parametrize("drive", worker.DRIVES)
def test_verified_copies_keep_originals_versions_and_do_not_resubmit(wall, native, drive):
    variant = Entry("new", "潮汐邮局.2026.4k.mkv", False, 2999)
    native.tree["a"].append(variant)
    assert preview(wall, drive)["count"] == 3
    post(wall, drive, "collection", action="copy", copy=True, target=paths(wall, drive)["library"])
    result = wait(wall, drive)
    assert result["copied"] == 3 and not result["automatic"] and not native.requests
    assert {r.name for r in native.tree["b"]} == {"Movies", "Shows"}
    assert all(source in native.tree["a"] for source, _ in native.copies)
    assert all(row["receipt"] == "copied" for row in catalog(wall, drive))
    movie = next(r for r in native.tree["b"] if r.name == "Movies")
    children = native.tree[native.tree[movie.id][0].id]
    assert len(children) == 2 and {c.name.split("-")[0] for c in children} == {"1080p", "4k"}
    post(wall, drive, "collection", action="copy", copy=True)
    assert wait(wall, drive)["copied"] == 0 and len(native.copies) == 3


def test_auto_existing_and_new_require_stable_observations_pause_disconnect(wall, native):
    preview(wall)
    center = app.state.skills
    post(wall, D, "collection", action="watch", copy=True, target=paths(wall, D)["library"])
    assert wait(wall)["copied"] == 2
    post(wall, D, "collection", action="show")
    native.tree["a"].append(Entry("n", "下一集.S02E03.mp4", False, 768))
    wall.portal.call(center.tick)
    assert len(library.titles(center)) == 2
    first = tick(wall)
    assert first["count"] == 3 and first["pending"] == 1 and not first["copied"]
    assert tick(wall)["copied"] == 1
    assert not tick(wall)["copied"] and len(native.copies) == 3
    post(wall, D, "collection", action="pause")
    assert not wait(wall)["automatic"]
    native.tree["a"].append(Entry("add", "追加.2026.mkv", False, 555))
    tick(wall)
    assert len(library.titles(center)) == 3 and not native.requests
    post(wall, D, "disconnect")
    assert library.titles(center) == []
    login(wall, D)
    assert "collection" not in status(wall, D)


def test_no_implicit_ai_disclosure_or_overlapping_output(wall, native):
    login(wall, D)
    model(wall)
    post(wall, D, "save", **paths(wall, D), automatic=False)
    assert "collection" not in status(wall, D)
    invalid(wall, action="preview", source="")
    invalid(wall, action="preview", source="a")
    selected = paths(wall, D)
    post(wall, D, "collection", action="preview", source=selected["inbox"])
    assert wait(wall)["count"] == 2
    invalid(wall, action="copy", target=selected["library"], copy=True)
    selected = paths(wall, D)
    invalid(wall, action="copy", target=selected["library"], copy=True)
    invalid(wall, action="copy", target=selected["inbox"], copy=True)
    invalid(wall, action="watch", target=selected["library"])
    invalid(wall, action="copy", copy=False)
    invalid(wall, "collection/correct", item="0" * 32, match={"title": "无效"})
    invalid(wall, "collection/correct", item=catalog(wall)[0]["id"], match={"title": "../secret"})
    post(wall, D, "collection", action="watch")
    assert wait(wall)["automatic"] and not status(wall, D)["automatic"]
    assert not native.requests and not native.copies
    wall.cookies.clear()
    assert wall.post(API + "/collection/items", json={"revision": 0, "drive": D}).status_code == 401


def test_partial_scan_keeps_snapshot_and_pauses(wall, native, monkeypatch):
    preview(wall)
    post(wall, D, "collection", action="show")
    initial = library.titles(app.state.skills)
    native.tree["a"].pop(0)
    monkeypatch.setattr(library, "MAX_FOLDERS", 1)
    post(wall, D, "collection", action="watch")
    result = wait(wall)
    assert not result["automatic"] and "已暂停" in result["message"]
    assert library.titles(app.state.skills) == initial


def test_pause_during_read_prevents_writes_and_hides_immediately(wall, native, monkeypatch):
    preview(wall)
    post(wall, D, "collection", action="show")
    selected = paths(wall, D)
    listing = native.listing
    hold, started = threading.Event(), threading.Event()

    async def slow(drive, auth, parent):
        if parent == "a":
            started.set()
            await asyncio.to_thread(hold.wait, 5)
        return await listing(drive, auth, parent)

    monkeypatch.setattr(native, "listing", slow)
    post(wall, D, "collection", action="watch", copy=True, target=selected["library"])
    try:
        assert started.wait(2)
        post(wall, D, "collection", action="pause")
        post(wall, D, "collection", action="hide")
        assert not library.titles(app.state.skills)
    finally:
        hold.set()
    assert not wait(wall)["automatic"] and not native.copies


def test_uncertain_reply_is_never_retried(wall, native):
    preview(wall)
    native.failure = "uncertain"
    post(wall, D, "collection", action="watch", copy=True, target=paths(wall, D)["library"])
    result = wait(wall)
    assert not result["automatic"] and SECRET not in str(result)
    assert catalog(wall)[0]["receipt"] == "pending"
    native.failure = ""
    post(wall, D, "collection", action="copy", copy=True)
    assert wait(wall)["copied"] == 1
    assert [copy[0] for copy in native.copies] == [FILM, SHOW]


@pytest.mark.parametrize("drive", worker.DRIVES)
def test_group_correction_revalidates_every_file_then_copies_with_correct_title(wall, native, drive):
    videos = [Entry("ep1", "错名二.mp4", False, 78), Entry("ep2", "错名十.mkv", False, 386)]
    native.tree["a"] = videos.copy()
    assert preview(wall, drive)["review"] == 2
    original = catalog(wall, drive)
    changes = [
        dict(item=row["id"], match=dict(title="海边来信", year="2026", season=2, episode=i, tmdb=12))
        for i, row in enumerate(original, 5)
    ]
    native.tree["a"][1] = Entry("replacement", videos[1].name, False, videos[1].size)
    invalid(wall, "collection/group", drive=drive, edits=changes)
    assert catalog(wall, drive) == original
    native.tree["a"] = videos.copy()
    post(wall, drive, "collection/group", edits=changes)
    assert [r["film"] for r in catalog(wall, drive)] == [c["match"] for c in changes]
    selected = paths(wall, drive)
    post(wall, drive, "collection", action="copy", copy=True, target=selected["library"])
    assert wait(wall, drive)["copied"] == 2
    shows = native.tree["b"][0]
    title = native.tree[shows.id][0]
    season = native.tree[title.id][0]
    assert [shows.name, title.name, season.name] == ["Shows", "海边来信 (2026) {tmdb-12}", "Season 02"]
    assert [leaf.name[:6] for leaf in native.tree[season.id]] == ["S02E05", "S02E06"]
    assert [name for _, name in native.copies] == (
        ["海边来信 (2026) {tmdb-12} S02E05.mp4", "海边来信 (2026) {tmdb-12} S02E06.mkv"]
        if drive == "baidu" else [entry.name for entry in videos])
    for item in changes:
        item["match"]["title"] = "第二次纠正"
    post(wall, drive, "collection/group", edits=changes)
    post(wall, drive, "collection", action="copy", copy=True)
    assert not wait(wall, drive)["copied"] and len(native.copies) == 2


def test_nested_change_rejects_cross_folder_and_stale_paths(wall, native):
    native.tree["a1"] = [Entry("nested", "待确认.mp4", False, 999)]
    assert preview(wall)["review"] == 1
    rows = catalog(wall)
    changes = [
        dict(item=row["id"], match=dict(title="海边来信", season=1, episode=i))
        for i, row in enumerate([rows[0], rows[-1]], 1)
    ]
    invalid(wall, "collection/group", edits=changes)
    invalid(wall, "collection/group", edits=[changes[0], changes[0]])
    native.tree["a"][2] = Entry("a1", "下级", True, identity="changed")
    invalid(wall, "collection/correct", **changes[1])
    assert catalog(wall) == rows and not native.copies


def test_saved_folder_preview_requires_separate_sharing_and_scans_new_files(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    invalid(wall, action="preview_saved")
    enable(wall)
    lib.tree["base"] = [FILM]
    invalid(wall, action="preview_saved", source="manual")
    invalid(wall, action="preview_saved", copy=True)
    post(wall, D, "collection", action="preview_saved")
    result = wait(wall)
    assert result["source"] == status(wall, D)["destination"] and result["count"] == 1
    assert not (result["shared"] or result["automatic"] or result["copy"])
    assert wall.get("/api/cinema/local/cloud").json()["items"] == []
    invalid(wall, action="preview_saved")
    invalid(wall, action="share_watch", copy=True)
    invalid(wall, action="share_watch", target="other")
    post(wall, D, "collection", action="share_watch")
    result = wait(wall)
    assert result["shared"] and result["automatic"] and not result["copy"]
    assert len(wall.get("/api/cinema/local/cloud").json()["items"]) == 1
    lib.tree["base"].append(SHOW)
    assert tick(wall)["count"] == 2
    result = wall.get("/api/cinema/local/cloud")
    assert len(result.json()["items"]) == 2 and "电影库" not in result.text and SECRET not in result.text
    post(wall, D, "collection", action="hide")
    assert wall.get("/api/cinema/local/cloud").json()["items"] == []
    assert status(wall, D)["receiving"] and not lib.created and not lib.writes


def test_changed_saved_folder_is_not_scanned_or_shared(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    lib.tree[lib.root] = [Entry("base", "电影库", True, identity="replaced")]
    lib.tree["base"] = [SHOW]
    post(wall, D, "collection", action="preview_saved")
    assert not wait(wall).get("scanned")
    invalid(wall, action="share_watch")
    assert not lib.created and not lib.writes and not library.titles(app.state.skills)


def test_existing_version_leaf_never_reused(wall, native):
    native.tree["a"] = [FILM]
    preview(wall)
    post(wall, D, "collection", action="copy", copy=True, target=paths(wall, D)["library"])
    assert wait(wall)["copied"] == 1
    original = list(native.copies)
    post(wall, D, "disconnect")
    preview(wall)
    post(wall, D, "collection", action="copy", copy=True, target=paths(wall, D)["library"])
    assert wait(wall)["conflicts"] == 1 and native.copies == original


def test_cloud_endpoint_is_opt_in_authenticated_metadata_only(wall, native):
    url = "/api/cinema/local/cloud"
    wall.post(CONFIG, json=EDIT).raise_for_status()
    preview(wall)
    assert wall.get(url).raise_for_status().json() == {"items": []}
    post(wall, D, "collection", action="show")
    credentials = dict(wall.cookies)
    wall.cookies.clear()
    assert wall.get(url).status_code == 401
    assert wall.get(url, auth=("cinema", "wrong")).status_code == 401
    response = wall.get(url, auth=AUTH).raise_for_status()
    assert "no-store" in response.headers["cache-control"]
    assert len(response.json()["items"]) == 2
    movie, show = response.json()["items"]
    assert movie["year"] == "2026" and movie["quality"] == "1080p"
    assert show["year"] == "" and (show["season"], show["episode"]) == (1, 5)
    assert all(set(item) == {"id", "drive", "title", "year", "season", "episode", "quality", "size", "tmdb"}
               for item in (movie, show))
    assert all(value not in response.text for value in (FILM.name, SHOW.name, SECRET, "待整理", "identity", "token"))
    assert wall.get(API, auth=AUTH).status_code == 401
    wall.cookies.update(credentials)
    post(wall, D, "collection", action="hide")
    wall.cookies.clear()
    assert wall.get(url, auth=AUTH).raise_for_status().json() == {"items": []}


def test_selected_movie_folder_supplies_context_but_ancestors_do_not(wall, native):
    native.tree["a1"] = [Entry("main", "正片.mkv", False, 200)]
    native.tree["a"][2] = Entry("a1", "海边来信 (2026)", True)
    login(wall, D)
    root = paths(wall, D)["inbox"]
    child = post(wall, D, "folders", ticket=root)["folders"][0]
    post(wall, D, "collection", action="preview", source=child["ticket"])
    assert wait(wall)["count"] == 1
    item = catalog(wall)[0]
    assert item["film"]["title"] == "海边来信" and item["path"] == "正片.mkv"


def test_duplicate_identity_does_not_create_extra_version(wall, native):
    native.tree["a1"] = [FILM, SHOW]
    assert preview(wall)["count"] == 2
    post(wall, D, "collection", action="watch", copy=True, target=paths(wall, D)["library"])
    assert wait(wall)["copied"] == len(native.copies) == 2
