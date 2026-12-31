"""Subscriptions reuse authorized local/NAS and cloud snapshots, never expose private inventory."""
import json

import pytest

from app import fnos_inventory as inventory, fnos_steward as steward, fnos_drive_library as cloud
from app import fnos_library_scan as scan, fnos_drive_index as drive_index, fnos_series
from app.database import connect
from app.fnos_catalog import Card
from app.fnos_main import app
from test_fnos_receive import ADMIN, BASE, TARGET, enable, home, pan, pause_receiver, portal, run, subscribe, tick, wall

FILM = dict(title="盗梦空间", year="2010", season=0, episode=0, tmdb=27205)
MOVIE = Card(**TARGET)


def row(**updates):
    return dict(id="b" * 32, drive="baidu", quality="1080p", size=99, path="私人目录/盗梦空间.mkv",
                shared=True, film=FILM, subtitles=[".chs.srt"]) | updates


def put(db, store, film, key="a"):
    path = "私人目录/影片.720p.mp4"
    blob = steward.pack(store, dict(film, path=path, size=110, subtitles=[".zh.srt"]))
    db.execute("INSERT INTO fn_local_media VALUES(?,?,?,NULL)", (key * 32, "test", blob))


@pytest.mark.parametrize("kind,device", [("local", "local"), ("smb", "nas"), ("webdav", "nas")])
def test_local_edition_reused_without_network_and_cache_invalidated(wall, monkeypatch, kind, device):
    pan(wall, monkeypatch)
    store = app.state.setup
    records = {"test": dict(folder=dict(kind=kind), paused=False)}
    store.save({scan.KEY: json.dumps(records)})
    with connect(store.database) as db:
        put(db, store, FILM)
        result = inventory.lookup(db, store, MOVIE)
        assert result["quality"] == "720p" and result["provider"] == device
        assert "中文" in result["subtitles"] and "path" not in result
        assert inventory._map(db, store) is inventory._map(db, store)
    job = subscribe(wall, TARGET)
    assert app.state.jobs.get(job)["status"] == "ready"
    data = wall.get(ADMIN + "/desk/stock").json()
    assert data["total"] == 1 and data["items"][0]["higher"] == ["4k", "1080p"]
    assert "私人目录" not in str(data)
    with connect(store.database) as db:
        db.execute("DELETE FROM fn_local_media")
        assert inventory.lookup(db, store, MOVIE) is None
        put(db, store, dict(FILM, tmdb=None))
        assert inventory.lookup(db, store, MOVIE)
    records["test"]["paused"] = True
    store.save({scan.KEY: json.dumps(records)})
    with connect(store.database) as db:
        assert inventory.lookup(db, store, MOVIE) is None


def test_cross_cloud_keeps_best_version_and_checks_episode_identity(wall, monkeypatch):
    store = app.state.setup
    card = Card(id="tv-44", title="春日", year="2023", kind="tv", season=2, episode=9)
    film = dict(title=card.title, tmdb=None, year="2023", season=2, episode=9)
    rows = [row(film=film), row(film=film, drive="115", quality="4k", size=150),
            row(film=dict(film, year="2022", episode=1)), row(film=dict(film, tmdb=45, episode=2)),
            row(film=dict(film, title="春日续", episode=3)), row(film=dict(film, year="", episode=4)),
            row(film=dict(film, season=1), shared=False), row(film=None), row()]
    monkeypatch.setattr(cloud, "inventory", lambda *_: iter(rows))
    with connect(store.database) as db:
        result = inventory.series(db, store, card)
        assert list(result) == [(2, 9)] and result[2, 9]["provider"] == "115"
        assert (1, 9) in inventory.series(db, store, card, private=True)
        assert not inventory.lookup(db, store, card.model_copy(update={"episode": 10}))
        assert inventory.lookup(db, store, MOVIE)["provider"] == "baidu"


def test_private_stock_blocks_duplicate_write_without_disclosing_to_household(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    pan(wall, monkeypatch)
    monkeypatch.setattr(cloud, "inventory", lambda *_: iter([row(shared=False)]))
    job = subscribe(wall, TARGET)
    assert run()["status"] == "review"
    assert tick(True) and not lib.created and not lib.writes
    listing = wall.get(BASE)
    assert job in listing.text and "私人目录" not in listing.text and "baidu" not in listing.text
    assert wall.get(ADMIN + "/desk/stock").json()["items"][0]["higher"] == []


def test_private_to_shared_reindexes_by_revision(wall, monkeypatch):
    store = app.state.setup
    item = row(shared=False)
    monkeypatch.setattr(cloud, "inventory", lambda *_: iter([item.copy()]))
    with connect(store.database) as db:
        assert not inventory.lookup(db, store, MOVIE)
        assert inventory.lookup(db, store, MOVIE, private=True)
    item["shared"] = True
    store.save({steward.MODE: "auto"})
    with connect(store.database) as db:
        assert inventory.lookup(db, store, MOVIE)


SHOW = Card(id="tv-3109", title="星海小队", year="2020", kind="tv")


def _numbering(db):
    episodes = [dict(season=2, episode=n, aired=True) for n in range(1, 10)]
    db.execute("""INSERT INTO fn_follows(id,library,film,target,mode,season,picks,episodes,next_run)
                  VALUES('test','wall',?,?,'all',0,'[]',?,0)""",
               (SHOW.id, SHOW.model_dump_json(), json.dumps(episodes)))
    db.execute("INSERT INTO fn_absolute VALUES('test',2,36)")


@pytest.mark.parametrize("kind,selected", [("local", False), ("smb", True), ("webdav", False)])
def test_unresolved_episodes_require_mapping_and_respect_nfo_and_edits(
        wall, tmp_path, monkeypatch, kind, selected):
    store = app.state.setup
    root = tmp_path / "library"
    show = root / "星海小队 (2020)"
    show.mkdir(parents=True)
    monkeypatch.setenv("FNOS_MEDIA_ROOT", str(root))
    for name in ("037.mp4", "第38话.mkv", "EP39.mp4", "040.mp4", "041.mp4", "042.mp4", "043.mp4",
                 "星海小队.2020.S02E08.OVA.mkv", "037-040.mp4"):
        (show / name).write_bytes(b"test")
    (show / "037.zh.srt").write_text("fixture")
    (show / "041.nfo").write_text("<episodedetails><showtitle>星海小队</showtitle><year>2020</year>"
                                  "<season>3</season><episode>9</episode></episodedetails>")
    (show / "043.nfo").write_text("<episodedetails><episode>5</episode><episode>7</episode></episodedetails>")
    local = dict(kind="local", root="library", path=show.name if selected else "")
    config = dict(folder=dict(local, kind=kind), paused=False)
    # Exercise the common scanner over an isolated fixture, never log in to a NAS.
    real = scan.storage.connect
    monkeypatch.setattr(scan.storage, "connect", lambda _: real(local))

    def path(name):
        return name if selected else show.name + "/" + name

    with real(local) as fs:
        config["overrides"] = {
            path("040.mp4"): dict(version=fs.stat(path("040.mp4")).version,
                                  match=dict(title=SHOW.title, year=SHOW.year, season=3, episode=8)),
            path("042.mp4"): dict(version=fs.stat(path("042.mp4")).version, ignored=True)}
    store.save({scan.KEY: json.dumps({"test": config})})
    scan.scan_folder(store, "test", config, "wall", lambda: False)
    with connect(store.database) as db:
        raw = list(db.execute("SELECT info FROM fn_local_series"))
        assert raw and all(b"037.mp4" not in data and SHOW.title.encode() not in data for data, in raw)
        assert set(inventory.series(db, store, SHOW)) == {(3, 8), (3, 9)}
        _numbering(db)
        current = inventory.series(db, store, SHOW)
        assert set(current) == {(2, 1), (2, 2), (2, 3), (3, 8), (3, 9)}
        assert current[2, 1]["provider"] == ("local" if kind == "local" else "nas")
        assert "中文" in current[2, 1]["subtitles"] and "path" not in current[2, 1]
        db.execute("DELETE FROM fn_absolute")
        assert set(inventory.series(db, store, SHOW)) == {(3, 8), (3, 9)}
        db.execute("INSERT INTO fn_absolute VALUES('test',2,36)")
    (show / "037.mp4").unlink()
    scan.scan_folder(store, "test", config, "wall", lambda: False)
    with connect(store.database) as db:
        assert (2, 1) not in inventory.series(db, store, SHOW)


def test_cloud_root_hints_never_override_edits_or_leak_private_stock(wall, monkeypatch):
    store = app.state.setup
    root = [["family", "星海小队 (2020)", "1"]]
    private = [["other", "星海小队 (2020)", "1"]]
    root_id, hidden = map(drive_index.root_key, (root, private))
    config = dict(shared=True, source=root, extra=[private], private=[hidden])
    common = dict(film=None, quality="1080p", size=100, root=root_id)
    rows = [("first", dict(common, path="037.mp4")), ("second", dict(common, root=hidden, path="038.mp4")),
            ("edited", dict(common, path="039.mp4", edited=True, film=dict(
                title=SHOW.title, year=SHOW.year, season=3, episode=7)))]
    monkeypatch.setattr(drive_index, "collections", lambda *_: [("quark", config, rows)])
    hints = []
    parse = fnos_series.index_hint
    monkeypatch.setattr(fnos_series, "index_hint", lambda path: hints.append(path) or parse(path))
    with connect(store.database) as db:
        _numbering(db)
        assert set(inventory.series(db, store, SHOW)) == {(2, 1), (3, 7)}
        assert set(inventory.series(db, store, SHOW, private=True)) == {(2, 1), (2, 2), (3, 7)}
        assert len(hints) == 4
        card = SHOW.model_copy(update={"season": 2, "episode": 2})
        assert inventory.lookup(db, store, card, private=True)["id"] == "second"
        assert not inventory.lookup(db, store, card)
        assert len(hints) == 4
    config["shared"] = False
    store.save({steward.MODE: "auto"})
    with connect(store.database) as db:
        assert not inventory.series(db, store, SHOW)
        assert (2, 1) in inventory.series(db, store, SHOW, private=True)


def test_uncommitted_inventory_snapshot_cannot_survive_rollback(wall):
    store = app.state.setup
    store.save({scan.KEY: json.dumps({"test": dict(folder=dict(kind="local"))})})
    with connect(store.database) as db:
        put(db, store, FILM)
        assert inventory.lookup(db, store, MOVIE)
        db.rollback()
        put(db, store, dict(FILM, tmdb=1, title="另一部影片"))
        assert not inventory.lookup(db, store, MOVIE)
