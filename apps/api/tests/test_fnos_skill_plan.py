"""Test the native AI Skill using fixed, untrusted model answers."""
import asyncio

import pytest

from app import fnos_skill_plan as plan
from app.fnos_skill_types import Entry, SkillError

MOVIE = Entry("f", "潮汐邮局.2026.4K.mkv", False, 12)
ROW = dict(index=0, title="潮汐邮局", year="2026", season=0, episode=0)


def suggest(monkeypatch, response, *entries):
    async def chat(config, prompt, data, *, batch):
        assert "drive-organize" in prompt and batch
        assert data == [{"index": i, "name": f.name} for i, f in enumerate(entries)]
        return response
    monkeypatch.setattr(plan.fnos_advisor, "_chat", chat)
    return asyncio.run(plan.classify({"model": "fixture"}, entries))


@pytest.mark.parametrize("response", [{"items": [ROW, ROW]}, {"items": [ROW | {"index": False}]},
                                      {"items": [ROW | {"path": "other"}]}, {"items": [ROW | {"index": -1}]},
                                      {"items": [ROW], "delete": True}, {"items": [None]}, {}])
def test_untrusted_answer(monkeypatch, response):
    with pytest.raises(SkillError):
        suggest(monkeypatch, response, MOVIE)


@pytest.mark.parametrize("change", [dict(title="不相干"), dict(year="2025"), dict(title="../"),
                                     dict(title="潮汐邮局/新"), dict(season=1, episode=3), dict(episode=True),
                                     dict(year=""), dict(title="."), dict(title="潮汐邮局／外部")])
def test_never_invent_names_or_episodes(monkeypatch, change):
    assert not suggest(monkeypatch, {"items": [ROW | change]}, MOVIE)


@pytest.mark.parametrize("name", ["预告片.mkv", "Trailer.mkv", "电影.2025.txt", "../film.mkv", ".hidden.mkv",
                                  "A.2025.密码:1234.mkv", "感恩.token=1234.mp4", "花絮.mov", "movie%2F2022.mkv"])
def test_skips_before_calling_model(name):
    assert not plan.eligible(Entry("file", name, False, 100))


@pytest.mark.parametrize("tag", ["S02E09", "第2季第9集"])
def test_tv_and_movie(monkeypatch, tag):
    episode = Entry("e", f"回声航线.{tag}.1080p.mp4", False, 10)
    row = dict(index=1, title="回声航线", year="", season=2, episode=9)
    film, show = suggest(monkeypatch, {"items": [ROW, row]}, MOVIE, episode)
    assert film.folders == ("Movies", "潮汐邮局 (2026)")
    assert show.folders == ("Shows", "回声航线", "Season 02", "S02E09")
    assert not suggest(monkeypatch, {"items": [row | {"episode": 7}]}, MOVIE, episode)


def test_only_one_copy_per_target(monkeypatch):
    result = suggest(monkeypatch, {"items": [ROW, ROW | {"index": 1}]}, MOVIE, MOVIE)
    assert len(result) == 1


def test_shortened_sequel_does_not_match(monkeypatch):
    sequel = Entry("s", "潮汐邮局2 (2026).mkv", False, 1024)
    assert not suggest(monkeypatch, {"items": [ROW]}, sequel)
