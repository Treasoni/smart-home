from xml.etree import ElementTree as ET

import pytest

from app import catalog
from app.media_types import Selection

FILM = Selection(kind="movie", tmdb_id=78, title="雾海", original="Sea of Mist", year="2025")
SHOW = FILM.model_copy(update={"kind": "tv"})
KEY = "a" * 64


@pytest.mark.parametrize("path", ["雾海.2025.mp4", "Sea.of.Mist.2025.mkv", "雾海/正片.mp4", "雾海.1920x1080.mp4"])
def test_movie_selection_excludes_extras_and_unrelated_videos(path):
    assert catalog.select(FILM, [path, "雾海/预告.mp4", "雾海/Sample.mkv", "无关影片.mp4"]) == {path: None}


@pytest.mark.parametrize("paths", [
    ["雾海.2024.mp4"], ["雾海.S01E02.mp4"], ["无关.mp4"], ["雾海/预告.mp4"],
    ["雾海.1080p.mp4", "雾海.4K.mkv"], ["雾海2.mp4"], ["雾海.第01集.mp4"],
])
def test_movie_rejects_another_year_series_and_multiple_versions(paths):
    assert not catalog.select(FILM, paths)


def test_tv_plans_seasons_and_escapes_metadata(tmp_path):
    episodes = ["雾海/S01E02.mkv", "雾海/S01E01.mp4", "雾海/S02E01.mp4"]
    selected = catalog.select(SHOW, episodes + ["雾海/花絮.mp4"])
    assert list(selected.values()) == [(1, 1), (1, 2), (2, 1)]
    content = catalog.entries(SHOW, KEY, selected, {path: "http://api/test" for path in episodes})
    catalog.publish(tmp_path, SHOW, KEY, content)
    root = tmp_path / "Shows" / catalog.folder(SHOW, KEY)
    assert ET.parse(root / "tvshow.nfo").findtext("tmdbid") == "78"
    assert len(list((root / "Season 01").glob("*.strm"))) == 2
    assert len(list((root / "Season 02").glob("*.strm"))) == 1
    assert not catalog.select(SHOW, episodes + ["雾海/S02E01.mkv"])
    assert not catalog.select(SHOW, ["雾海/S01E01-E02.mp4"])
    assert catalog.select(SHOW, ["雾海/第2季/第03集.mp4"]) == {"雾海/第2季/第03集.mp4": (2, 3)}


def test_safe_paths_nfo_and_never_overwrite_existing_catalog(tmp_path):
    film = FILM.model_copy(update={"title": "../../海 & 风 <短片>: ? /" + "影" * 200})
    name = catalog.folder(film, KEY)
    assert "/" not in name and len(name.encode()) < 200
    content = catalog.entries(film, KEY, {"file.mp4": None}, {"file.mp4": "http://api/test"})
    catalog.publish(tmp_path, film, KEY, content)
    catalog.publish(tmp_path, film, KEY, content)
    root = tmp_path / "Movies" / name
    assert ET.parse(root / "movie.nfo").findtext("title") == film.title
    address = root / (name + ".strm")
    address.write_text("manual")
    with pytest.raises(FileExistsError):
        catalog.publish(tmp_path, film, KEY, content)
    assert address.read_text() == "manual"


def test_catalog_rejects_symlink(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    (tmp_path / "Movies").symlink_to(private, target_is_directory=True)
    with pytest.raises(ValueError):
        catalog.publish(tmp_path, FILM, KEY, {"movie.nfo": "not for private"})
    assert not list(private.iterdir())
