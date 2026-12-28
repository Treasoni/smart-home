"""Snapshot matching and the isolated wall demo."""
import pytest
from pydantic import ValidationError

from app import fnos, setup_fnos

MOVIE = dict(kind="movie", title="潮汐邮局", tmdb_id=101, year="2026")
OLDER = dict(MOVIE, tmdb_id=102, year="2016")
SHOW = dict(kind="tv", title="回声航线", tmdb_id=201, year="2026")
NEXT = dict(SHOW, season=2, episode=13)
TARGETS = [MOVIE, OLDER, dict(SHOW, season=1, episode=13), dict(SHOW, season=2, episode=12), NEXT]


def probe(scenario="normal", imported=False):
    snapshot = setup_fnos.sample(scenario, imported)
    return [fnos.lookup(snapshot, fnos.Target(**target)) for target in TARGETS]


def test_same_title_different_year_and_same_number_different_seasons():
    rows = probe()
    assert [r.status for r in rows] == ["present", "missing", "present", "present", "missing"]
    assert [r.detail_path for r in rows] == [
        "/v/movie/tide-2026", None, "/v/tv/episode/orbit-s1-e13", "/v/tv/episode/orbit-s2-e12", None
    ]
    after = probe(imported=True)
    assert after[:4] == rows[:4]
    assert after[4].status == "present"
    assert after[4].detail_path == "/v/tv/episode/orbit-s2-e13"
    assert probe() == rows


def test_negative_paths_never_report_missing():
    for scenario in ("forbidden", "incomplete"):
        for row in probe(scenario, imported=True):
            assert row.status == "unverified"
            assert row.detail_path is None and row.entry == "none"
    rows = probe("no_deeplink")
    assert rows[0].status == "present"
    assert rows[0].entry == "home" and rows[0].home_path == "/v/"
    assert rows[1].entry == "none"
    assert all(row.detail_path is None for row in rows)
    assert [row.status for row in probe("ambiguous")] == ["present", "missing", "present", "present", "unverified"]


def snapshot(*items, **changes):
    return fnos.Snapshot(**{"library_id": "family", "complete": True, "visible": True,
                            "detail_supported": True, "items": items, **changes})


def film(**changes):
    return fnos.Item(**{**MOVIE, "guid": "title", "readable": True, **changes})


def test_library_status_is_never_inferred_from_empty_or_ambiguous_search_results():
    target = fnos.Target(**MOVIE)
    assert fnos.lookup(snapshot(), target).status == "missing"
    for library in [
        snapshot(complete=False), snapshot(visible=False), snapshot(film(), visible=False),
        snapshot(film(), complete=False), snapshot(film(readable=False)), snapshot(film(year="2016")),
        snapshot(film(tmdb_id=None)), snapshot(film(tmdb_id=333, title="潮 汐 邮 局")),
        snapshot(film(), film(guid="duplicate")),
    ]:
        result = fnos.lookup(library, target)
        assert result.status == "unverified"
        assert result.entry == "none" and result.detail_path is None
    # TMDB IDs live in separate namespaces for movies and series.
    assert fnos.lookup(snapshot(film(kind="tv")), target).status == "missing"
    assert fnos.lookup(snapshot(film(title="Tidal Letters")), target).status == "present"


def test_season_scope_incomplete_unreadable_and_duplicate_episodes():
    target = fnos.Target(**NEXT)
    ep = fnos.Episode(guid="ep13", season=2, episode=13, readable=True)

    def lookup(episodes, complete=True):
        item = fnos.Item(**SHOW, guid="series", episodes=episodes, episodes_complete=complete, readable=True)
        return fnos.lookup(snapshot(item), target).status

    assert lookup((), complete=False) == "unverified"
    assert lookup((ep.model_copy(update={"season": 0}),)) == "missing"
    assert lookup((ep.model_copy(update={"readable": False}),)) == "unverified"
    assert lookup((ep, ep)) == "unverified"
    assert lookup((ep, ep.model_copy(update={"season": 1}))) == "unverified"
    assert lookup((ep,)) == "present"


def test_season_in_a_separate_untagged_directory_is_not_proven_missing():
    target = fnos.Target(**NEXT)
    item = fnos.Item(**SHOW, guid="series", episodes_complete=True, readable=True)
    loose = item.model_copy(update={"guid": "loose", "tmdb_id": None, "episodes": (
        fnos.Episode(guid="ep13", season=2, episode=13, readable=True),
    )})
    assert fnos.lookup(snapshot(item, loose), target).status == "unverified"


@pytest.mark.parametrize("guid", ["//evil.example", ".", "..", "x?user=secret", "a/b", "a%2Fb", "", "a"*129])
def test_cannot_inject_a_remote_detail_path(guid):
    with pytest.raises(ValidationError):
        film(guid=guid)
