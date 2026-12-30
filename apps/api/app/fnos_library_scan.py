"""Read-only discovery and non-destructive import of completed downloads."""
import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import PurePosixPath as Path

from . import catalog, fnos_storage as storage
from .database import connect
from .fnos_sources import _PRIVATE, _VIDEO, _YEAR

KEY = "FNOS_FOLDERS"
# Bound work even if a remote server returns a cycle. Never publish partial scans.
LIMIT = 50000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_local_media(
 id TEXT PRIMARY KEY, source TEXT NOT NULL, info BLOB NOT NULL, job TEXT);
CREATE INDEX IF NOT EXISTS fn_local_source ON fn_local_media(source);
CREATE TABLE IF NOT EXISTS fn_local_inbox(
 source TEXT NOT NULL, item TEXT NOT NULL, version TEXT NOT NULL,
 observed INTEGER NOT NULL, target TEXT, PRIMARY KEY(source, item));
CREATE TABLE IF NOT EXISTS fn_local_imported(
 source TEXT NOT NULL, item TEXT NOT NULL, version TEXT NOT NULL, info BLOB NOT NULL, PRIMARY KEY(source, item));
"""
_CAMERA = re.compile(r"(?i)^(?:img|vid|dsc|pxl|mvimg|gopr|mmexport|wechat|dcim|camera|screen[-_ ]?record(?:ing)?"
                     r"|相机|屏幕录制|录屏|录像|微信视频)(?:[-_. \d]|$)|^\d{6,}")
_LINK = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]*://|^[/\\]|\.(?:strm|m3u8?|url|lnk|exe|html?|torrent)$)")
_MULTI = re.compile(r"(?i)(?:E|EP|第)\d+集?\s*(?:[-+~,、至]\s*(?:E|EP|第)?|E|第)\d+(?!\d|[pk])")
_GENERIC = re.compile(r"(?i)^(?:movie|video|main|feature|film|正片|电影|影片)$")
_SEASON = re.compile(r"(?i)^(?:season\s*|S|第)(\d{1,2})季?$")
_EP = re.compile(r"(?i)^(?:E(?:P)?|第)?(\d{1,4})(?:集|$|[ ._-])")
_MARK = re.compile(r"(?i)(?:[ ._-]+|^)(?:[48]K|(?:2160|1080|720)p|BluRay|WEB[- .]?DL|HDTV|HEVC|x26[45]|H[.]?26[45]|REMUX)\b")
_TEMP = (".part", ".tmp", ".crdownload", ".aria2", ".!qb", ".download", ".partial")


@dataclass(frozen=True)
class Film:
    title: str
    year: str
    season: int = 0
    episode: int = 0

    @property
    def identity(self):
        return catalog._text(self.title), self.year, self.season, self.episode

    def destination(self, path):
        title = re.sub(r'[^\w .-]', ' ', self.title)[:50].strip(' .-') or 'Video'
        name = f"{title} ({self.year})" if self.year else title
        suffix = Path(path).suffix.lower()
        if not self.episode:
            return f"Movies/{name}/{name}{suffix}"
        return f"Shows/{name}/Season {self.season:02}/{name} S{self.season:02}E{self.episode:02}{suffix}"


def _nfo(fs, path):
    with fs.open(path) as stream:
        raw = stream.read(131073)
    if len(raw) > 131072 or re.search(br"<!\s*(?:DOCTYPE|ENTITY)", raw, re.I) or b"\0" in raw:
        return {}
    try:
        node = ET.fromstring(raw.decode("utf-8-sig"))
    except (UnicodeError, ET.ParseError, ValueError):
        return {}
    if node.tag not in ("movie", "episodedetails"):
        return {}
    keys = ("title", "showtitle", "originaltitle", "year", "season", "episode", "premiered", "releasedate")
    if any(len(node.findall(k)) > 1 or any(len(e) for e in node.findall(k)) for k in keys):
        return {"invalid": True}
    info = {k: (node.findtext(k) or "").strip() for k in keys}
    info["type"] = node.tag
    if node.tag == "movie":
        info["title"] = info["title"] or info["originaltitle"]
        dates = {info[k][:4] for k in ("premiered", "releasedate") if _YEAR.fullmatch(info[k][:4])}
        if info["year"]:
            dates.add(info["year"])
        if len(dates) > 1:
            return {"invalid": True}
        info["year"] = next(iter(dates), "")
    return info


def _name(label):
    return _MARK.split(label)[0].replace(".", " ").replace("_", " ").strip(" -()（）[]【】")


def identify(path: str, info: dict, manual="", *, single=True):
    file = Path(path)
    stem = file.stem
    if (info.get("invalid") or catalog.EXTRA.search(path) or _LINK.search(stem) or _MULTI.search(stem)
            or any(_CAMERA.search(name) for name in (*file.parent.parts, stem))):
        return None
    markers = list(catalog.EPISODE.finditer(stem)) + list(catalog.CHINESE_EPISODE.finditer(stem))
    if len(markers) > 1:
        return None
    parent = file.parent
    folder = _SEASON.fullmatch(parent.name)
    base = parent.parent.name if folder else parent.name
    label = stem
    season = episode = 0
    if markers:
        season, episode = map(int, markers[0].groups())
        label = stem[:markers[0].start()].strip(" .-_") or base
    elif folder and (match := _EP.match(stem)):
        season, episode, label = int(folder[1]), int(match[1]), base
    if info.get("episode"):
        if not re.fullmatch(r"\d{1,4}", info["episode"]) or not re.fullmatch(r"\d{1,2}", info.get("season", "")):
            return None
        pair = int(info["season"]), int(info["episode"])
        if episode and pair != (season, episode):
            return None
        season, episode = pair
        label = label if markers or folder else base
    if ((markers and not episode) or (folder and (not episode or int(folder[1]) != season))
            or (info.get("type") == "movie" and episode)
            or (info.get("type") == "episodedetails" and not episode)):
        return None
    year = info.get("year", "")
    dates = set(_YEAR.findall(label))
    if year:
        if not _YEAR.fullmatch(year):
            return None
        dates.add(year)
    label = _name(_YEAR.split(label)[0])
    # A single main feature may be named "movie.mkv" inside a dated folder.
    # Do not infer a film from a generic year bucket or a folder of unrelated clips.
    folder_name = _name(_YEAR.split(base)[0])
    if folder_name and (single or episode) and _YEAR.search(base):
        if _GENERIC.fullmatch(label) or catalog._text(label) == catalog._text(folder_name):
            dates.update(_YEAR.findall(base))
            label = folder_name
        elif dates and dates != set(_YEAR.findall(base)):
            return None
    if len(dates) > 1:
        return None
    year = next(iter(dates), "")
    title = info.get("showtitle" if episode else "title") or manual
    if not title and not (year or episode):
        # A bare filename is not enough evidence to share private footage.
        return None
    title = title or label
    title = " ".join(title.strip(" .-_()（）[]【】").split())
    if (not title or not title.isprintable() or not catalog._text(title) or len(title) > 160
            or _CAMERA.search(title) or _LINK.search(title) or _PRIVATE.search(title) or catalog.EXTRA.search(title)):
        return None
    return Film(title, year, season, episode)


def walk(fs, overrides=None, *, unknown=None):
    stack = [""]
    visited = 0
    while stack:
        parent = stack.pop()
        files = fs.list(parent)
        visited += len(files)
        if visited > LIMIT or len(Path(parent).parts) > 25:
            raise storage.StorageError("文件过多或目录太深，请分开添加较小的文件夹")
        names = {e.name for e in files if not e.is_dir}
        videos = [name for name in names if Path(name).suffix.lower() in _VIDEO and not catalog.EXTRA.search(name)]
        sidecars = {}
        for name in names:
            key = name.casefold()
            sidecars[key] = None if key in sidecars else name
        for entry in files:
            name = entry.name
            rel = str(Path(parent, name))
            if name.startswith((".", "@", "#")) or name.lower().endswith(_TEMP):
                continue
            if entry.is_dir:
                stack.append(rel)
                continue
            if (not entry.size or Path(name).suffix.lower() not in _VIDEO
                    or any(name.casefold() + s in sidecars for s in _TEMP)):
                continue
            info = {}
            for sidecar in [Path(name).stem + ".nfo", "movie.nfo" if len(videos) == 1 else ""]:
                found = sidecars.get(sidecar.casefold(), "")
                if found is None:
                    info = {"invalid": True}
                    break
                if found:
                    info = _nfo(fs, str(Path(parent, found)))
                    break
            override = (overrides or {}).get(rel, {})
            manual = override.get("title", "") if override.get("version") == entry.version else ""
            single = len(videos) == 1
            film = identify(rel, info, manual, single=single)
            if (not film and unknown is not None and len(unknown) < 20
                    and identify(rel, info, "待确认", single=single)):
                unknown.append({"path": rel, "version": entry.version})
            yield rel, entry, film


def show_preview(config):
    with storage.connect(config["folder"]) as fs:
        fs.check()
        result = {"count": 0, "size": 0, "review": 0, "sample": [], "unknown": []}
        for path, entry, film in walk(fs, config.get("overrides"), unknown=result["unknown"]):
            if film:
                result["count"] += 1
                result["size"] += entry.size
                if len(result["sample"]) < 6:
                    result["sample"].append(asdict(film))
            else:
                result["review"] += 1
        if config.get("target"):
            with storage.connect(config["target"]) as target:
                result["free"] = target.check()
        return result


def initialize(store):
    with connect(store.database) as db:
        db.executescript(_SCHEMA)


def _key(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:32]


def _matches(db, scope):
    result = {}
    for row in db.execute("SELECT id,target FROM fn_jobs WHERE library=? AND status!='cancelled'", (scope,)):
        target = json.loads(row["target"])
        key = (catalog._text(target["title"]), target["year"], target.get("season") or 0, target.get("episode") or 0)
        result[key] = row["id"] if key not in result else None
    return result


def scan_folder(store, source, config, scope, cancelled):
    """Publish a complete index snapshot in one transaction. Offline folders keep their last snapshot."""
    docs = []
    review = 0
    imported = {}
    if config.get("target"):
        # Original NFO and administrator labels may have no year. The source
        # might already have been removed by the downloader after copying.
        with connect(store.database) as db:
            imported = {r["item"]: r for r in db.execute(
                "SELECT item,version,info FROM fn_local_imported WHERE source=?", (source,))}
    with storage.connect(config.get("target") or config["folder"]) as fs:
        fs.check()
        for path, entry, film in walk(fs, config.get("overrides") if not config.get("target") else None):
            if cancelled():
                return
            saved = imported.get(_key(path))
            if saved and saved["version"] == entry.version:
                film = Film(**json.loads(store.box.decrypt(saved["info"])))
            if not film:
                review += 1
                continue
            record = dict(**asdict(film), path=path, version=entry.version, size=entry.size)
            docs.append((_key(source, path, entry.version), source, store.box.encrypt(json.dumps(record).encode()), film))
    if cancelled():
        return
    with connect(store.database) as db:
        jobs = _matches(db, scope)
        db.execute("DELETE FROM fn_local_media WHERE source=?", (source,))
        db.executemany("INSERT INTO fn_local_media VALUES(?,?,?,?)",
                       ((key, sid, info, jobs.get(film.identity)) for key, sid, info, film in docs))
    return len(docs), review


def organize(store, source, config, cancelled, progress):
    now = int(time.time())
    copied = pending = conflicts = review = 0
    with storage.connect(config["folder"]) as src, storage.connect(config["target"]) as dest:
        free = dest.check()
        for rel, entry, film in walk(src, config.get("overrides")):
            if cancelled():
                return
            if not film:
                review += 1
                continue
            item = _key(rel)
            with connect(store.database) as db:
                seen = db.execute("SELECT * FROM fn_local_inbox WHERE source=? AND item=?", (source, item)).fetchone()
                if not seen or seen["version"] != entry.version:
                    db.execute("INSERT OR REPLACE INTO fn_local_inbox VALUES(?,?,?,?,NULL)",
                               (source, item, entry.version, now))
                    pending += 1
                    continue
                if seen["target"]:
                    continue
                # Only watch the downloader's completed directory. Also require
                # two observations and skip known in-progress sidecars.
                if now - seen["observed"] < 60 or now - entry.mtime < 60:
                    pending += 1
                    continue
            if free is not None and free < entry.size:
                raise storage.StorageError("片库空间不足，请释放空间或更换目标文件夹")
            path = film.destination(rel)
            progress(f"正在复制《{film.title}》")
            try:
                result = storage.copy(src, rel, dest, path, expected=entry, cancelled=cancelled)
            except storage.Cancelled:
                return
            except storage.Conflict:
                conflicts += 1
                continue
            if result.size != entry.size or src.stat(rel).version != entry.version:
                raise storage.StorageError("复制期间原文件发生变化，请核对后重试")
            if free is not None:
                free -= entry.size
            with connect(store.database) as db:
                db.execute("INSERT OR REPLACE INTO fn_local_imported VALUES(?,?,?,?)",
                           (source, _key(path), result.version, store.box.encrypt(json.dumps(asdict(film)).encode())))
                db.execute("UPDATE fn_local_inbox SET target=? WHERE source=? AND item=?", (_key(path), source, item))
            copied += 1
    return f"已复制 {copied} 部，等待下载完成 {pending} 部，待核对 {review} 部，同名保留 {conflicts} 部"
