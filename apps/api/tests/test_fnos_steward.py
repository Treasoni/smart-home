"""Hermes-style retrieval and review safeguards. Offline, isolated databases only."""
from dataclasses import replace

import pytest

from app import fnos_drive as drive, fnos_receive as receive, fnos_sources as sources, fnos_steward as steward
from app.database import connect
from app.fnos_catalog import Card
from app.fnos_main import app
from test_fnos_receive import (ADMIN, FILE, TARGET, configure, enable, home, pause_receiver, portal, run,
                               subscribe, tick, wall)
from test_fnos_quality import offer

MOVIE = Card(**TARGET)
SERIES = Card(id="tv-91", kind="tv", title="星海小队", year="2020", season=2, episode=1)
URL = "https://pan.quark.cn/s/1offline"


def test_approved_alias_fallback_never_grants_automatic_saving(wall, monkeypatch):
    lib = portal(wall, monkeypatch)
    enable(wall)
    sent = []
    exact = []

    async def primary(card, url, token, **options):
        if card.title == "连接测试":
            return []
        sent.append(card.title)
        if card.title == "稻梦空尖" or exact:
            return [offer(card, "4k", "1offline")]
        return []

    configure(wall, monkeypatch, primary)
    job = subscribe(wall, TARGET)
    assert run()["status"] == "waiting"
    assert sent and set(sent) == {MOVIE.title}
    path = ADMIN + "/desk/" + job
    data = wall.get(path).json()
    wall.post(path, json=dict(generation=data["generation"], revision=data["revision"],
                              action="alias", value="稻梦空尖", confirmed=True)).raise_for_status()
    assert run()["status"] == "review"
    assert sent[-1] == "稻梦空尖"
    assert tick(True) and not lib.checked and not lib.created
    with app.state.jobs.transaction() as db:
        _, item = app.state.jobs.active_offers(db, job)[0]
        assert item.manual_only
        assert not steward.aliases(db, app.state.setup, MOVIE.model_copy(update={"year": "2012"}))
        app.state.jobs.recheck(db, app.state.jobs._get(db, job))
    sent.clear()
    exact.append(True)
    assert run()["status"] == "review"
    assert sent == [MOVIE.title]


def test_search_order_bounded_and_encrypted_timeline(wall):
    names = ["别名一", "别名二", "别名三", "别名四"]
    assert steward.search_order(names, 2, "smart") == [names[2]]
    assert steward.search_order(names, 3, "auto") == [names[3], *names[:2]]
    store = app.state.setup
    job = subscribe(wall, TARGET)
    with connect(store.database) as db:
        for n in range(100):
            for _ in range(2):
                steward.log(db, store, job, "test", f"处理事件记录{n}")
        rows = [r[0] for r in db.execute("SELECT info FROM fn_activity WHERE job=? ORDER BY id", (job,))]
        assert len(rows) == 80 and "处理事件".encode() not in b"".join(rows)
        assert steward.unpack(store, rows[0])["message"] == "处理事件记录20"


@pytest.mark.parametrize("bad", ["https://bad.test", "网盘 提取码 1234", "电影.mkv", "a@b", "12345678", "【】"])
def test_private_data_is_not_a_query(bad):
    with pytest.raises(ValueError):
        steward.alias_text(bad)


def test_scoring_and_same_digest_deduplication_are_separate_from_matching():
    first = replace(FILE, digest="a" * 32)
    other = replace(first, id="2", subtitles=(".chs.srt",))
    assert receive._choose(MOVIE, [first, other]) is None
    assert receive._choose(MOVIE, [first, other], strategy="auto") is other
    assert not receive._choose(MOVIE, [first, replace(other, size=11)], strategy="auto")
    assert not receive._choose(MOVIE, [first, replace(other, digest="")], strategy="auto")
    weight, clues = steward.score(MOVIE, FILE.name, "4k", matched=True, subs=other.subtitles, cover=5)
    assert weight > steward.score(MOVIE, FILE.name, "4k", matched=True)[0]
    assert any("中文" in c for c in clues) and any("覆盖 5" in c for c in clues)
    assert weight > steward.score(MOVIE, FILE.name + " 机翻", "4k", matched=True, subs=other.subtitles)[0]


def test_subtitle_pairing_does_not_guess_ambiguous_stems():
    def names(*values):
        return [drive._Entry(str(i), name, False, 1, "") for i, name in enumerate(values)]
    assert drive._sidecars(names("剧.mkv", "剧.2.mkv", "剧.2.chs.srt", "其他.srt", "剧.en.ass")) == {
        "剧.mkv": (".en.ass",), "剧.2.mkv": (".chs.srt",)}
    assert not drive._sidecars(names("剧.mkv", "剧.mp4", "剧.chs.srt"))


@pytest.mark.parametrize("count", [101, 1000])
def test_manifest_finds_last_episode_beyond_first_page(count):
    target = SERIES.model_copy(update={"episode": count})
    names = [f"星海小队.2020.S02E{i:03}.1080p.mkv" for i in range(1, count + 1)]
    group = {"quark": [dict(url=URL, note="星海小队 2020", files=names)]}
    item, = sources._collect(target, group, "")
    assert item.files == [names[-1]] and item.qualities == ["1080p"]


def test_approved_absolute_maps_only_single_regular_episode():
    names = [f"星海小队.2020.EP{i}.1080p.mkv" for i in range(1, 175)]
    group = {"quark": [dict(url=URL, note="星海小队 2020", files=names)]}
    item, = sources._collect(SERIES, group, "", absolute=137)
    assert item.files == [names[136]] and item.mapped == 137
    files = [drive.File(str(i), name, 10000) for i, name in enumerate(names)]
    assert not receive._choose(SERIES, files)
    assert receive._choose(SERIES, files, absolute=137) is files[136]
    group["quark"][0]["note"] = "星海小队 2020 第三季"
    assert not sources._collect(SERIES, group, "", absolute=137)
    for suffix in ["OVA", "合并", "E02", "SP"]:
        name = "星海小队.2020.S02E01" + suffix + ".1080p.mkv"
        assert not receive._choose(SERIES, [drive.File("x", name, 12345)])
