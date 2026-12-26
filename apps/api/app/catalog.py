"""Publish a read-only Jellyfin view without copying the underlying video."""
import os
import re
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as XML

from .media_types import Selection

EPISODE = re.compile(r"(?i)S(\d{1,2})[ ._-]*E(\d{1,4})(?!\d)")
CHINESE_EPISODE = re.compile(r"第\s*(\d{1,2})\s*季.*?第\s*(\d{1,4})\s*集")
EXTRA = re.compile(r"(?i)(?:^|[/ ._-])(sample|trailer|extras?|preview)(?:[/ ._-]|$)|花絮|预告|样本")


def _text(value: str) -> str:
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def select(film: Selection, paths: list[str]) -> dict[str, tuple[int, int] | None]:
    """Reject ambiguous versions, bonus clips and files not attributable to this title."""
    titles = {_text(film.title), _text(film.original)} - {""}
    result = {}
    episodes = set()
    for path in sorted(paths):
        stem = str(PurePosixPath(path).with_suffix(""))
        searchable = f" {_text(stem)} "
        if EXTRA.search(stem) or not any(f" {title} " in searchable for title in titles):
            continue
        episode = EPISODE.findall(PurePosixPath(stem).name) or CHINESE_EPISODE.findall(stem)
        if film.kind == "movie":
            dates = re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d|[xX×]\d)", stem)
            if episode or re.search(r"第\s*\d+\s*集", stem) or (film.year and dates and film.year not in dates):
                continue
            if result:
                return {}
            result[path] = None
        elif len(episode) == 1:
            season, index = episode[0]
            number = int(season), int(index)
            if number in episodes or re.search(r"(?i)E\d+(?:-E?|E)\d+", stem):
                return {}
            episodes.add(number)
            result[path] = number
        elif episode:
            return {}
    return result


def library(kind: str) -> str:
    return "Movies" if kind == "movie" else "Shows"


def folder(film: Selection, key: str) -> str:
    # User-supplied strings are never used directly as filesystem components.
    clean = re.sub(r'[^\w .-]', " ", film.title)
    title = " ".join(clean.split())[:40].strip(" .-") or "Video"
    year = f" ({film.year})" if film.year else ""
    return f"{title}{year} [tmdbid-{film.tmdb_id}] [sh-{key[:12]}]"


def _nfo(film: Selection) -> str:
    root = XML.Element("movie" if film.kind == "movie" else "tvshow")
    XML.SubElement(root, "title").text = film.title
    if film.year:
        XML.SubElement(root, "year").text = film.year
    XML.SubElement(root, "tmdbid").text = str(film.tmdb_id)
    XML.SubElement(root, "uniqueid", type="tmdb", default="true").text = str(film.tmdb_id)
    return XML.tostring(root, encoding="unicode")


def entries(film: Selection, key: str, files: dict, urls: dict[str, str]) -> dict[str, str]:
    name = folder(film, key)
    if film.kind == "movie":
        path, = files
        return {name + ".strm": urls[path], "movie.nfo": _nfo(film)}
    result = {"tvshow.nfo": _nfo(film)}
    for path, (season, index) in files.items():
        stem = f"Season {season:02d}/{name} S{season:02d}E{index:02d}"
        result[stem + ".strm"] = urls[path]
        result[stem + ".nfo"] = (
            f"<episodedetails><title>第 {index} 集</title><season>{season}</season>"
            f"<episode>{index}</episode></episodedetails>"
        )
    return result


def publish(root: Path, film: Selection, key: str, content: dict[str, str]) -> None:
    # Build outside the two library paths. Neither a partial file nor a partial
    # season should become visible to a running Jellyfin filesystem watcher.
    parent = root / library(film.kind)
    parent.mkdir(exist_ok=True, parents=True)
    if parent.is_symlink() or root.is_symlink():
        raise ValueError("Invalid catalog root")
    target = parent / folder(film, key)
    if target.is_symlink():
        raise ValueError("Invalid catalog destination")
    if target.exists():
        # Idempotent retries are allowed. Never overwrite an existing file.
        if not target.is_dir():
            raise FileExistsError
        for name, value in content.items():
            path = target / name
            if (path.is_symlink() or path.parent.is_symlink() or not path.is_file()
                    or path.stat().st_size != len(value.encode()) or path.read_bytes() != value.encode()):
                raise FileExistsError
        return
    with tempfile.TemporaryDirectory(dir=root, prefix=".incoming-") as staging:
        tree = Path(staging) / "item"
        for name, value in content.items():
            path = tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8")
        os.rename(tree, target)
