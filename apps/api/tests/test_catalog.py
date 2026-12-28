from xml.etree import ElementTree as ET

import pytest

from app import catalog
from app.media_types import Selection


@pytest.mark.parametrize("kind,root_tag", [("movie", "movie"), ("tv", "tvshow")])
def test_nfo_escapes_metadata_and_identifies_title(kind, root_tag):
    film = Selection(kind=kind, title="A & B <test>", year="2026", tmdb_id=12)
    root = ET.fromstring(catalog._nfo(film))
    assert root.tag == root_tag
    assert root.findtext("title") == film.title
    assert root.findtext("year") == film.year
    assert root.findtext("tmdbid") == "12"
    assert root.findtext("uniqueid[@type='tmdb'][@default='true']") == "12"
    assert ET.fromstring(catalog._nfo(film.model_copy(update={"year": ""}))).find("year") is None
