"""Video filename markers and NFO metadata used by the wall organizer."""
import re
import unicodedata
from xml.etree import ElementTree as XML

from .media_types import Selection

EPISODE = re.compile(r"(?i)S(\d{1,2})[ ._-]*E(\d{1,4})(?!\d)")
CHINESE_EPISODE = re.compile(r"第\s*(\d{1,2})\s*季.*?第\s*(\d{1,4})\s*集")
EXTRA = re.compile(r"(?i)(?:^|[/ ._-])(sample|trailer|extras?|preview)(?:[/ ._-]|$)|花絮|预告|样本")


def _text(value: str) -> str:
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def _nfo(film: Selection) -> str:
    root = XML.Element("movie" if film.kind == "movie" else "tvshow")
    XML.SubElement(root, "title").text = film.title
    if film.year:
        XML.SubElement(root, "year").text = film.year
    XML.SubElement(root, "tmdbid").text = str(film.tmdb_id)
    XML.SubElement(root, "uniqueid", type="tmdb", default="true").text = str(film.tmdb_id)
    return XML.tostring(root, encoding="unicode")
