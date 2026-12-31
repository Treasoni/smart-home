"""Read-only discovery and non-destructive import of completed downloads."""
import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import PurePosixPath as Path

from . import catalog, fnos_quality, fnos_series, fnos_storage as storage
from .database import connect
from .fnos_sources import _PRIVATE, _VIDEO, _YEAR

KEY = "FNOS_FOLDERS"
# Bound work even if a remote server returns a cycle. Never publish partial scans.
LIMIT = 50000
PAGE = 100
_SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_local_media(
 id TEXT PRIMARY KEY, source TEXT NOT NULL, info BLOB NOT NULL, job TEXT);
CREATE TABLE IF NOT EXISTS fn_local_generation(id INTEGER PRIMARY KEY, seq INTEGER NOT NULL);
INSERT OR IGNORE INTO fn_local_generation VALUES(1,0);
CREATE TRIGGER IF NOT EXISTS fn_local_replaced AFTER DELETE ON fn_local_media
BEGIN UPDATE fn_local_generation SET seq=seq+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS fn_local_added AFTER INSERT ON fn_local_media
BEGIN UPDATE fn_local_generation SET seq=seq+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS fn_local_edited AFTER UPDATE OF info, source ON fn_local_media
BEGIN UPDATE fn_local_generation SET seq=seq+1 WHERE id=1; END;
CREATE INDEX IF NOT EXISTS fn_local_source ON fn_local_media(source);
CREATE TABLE IF NOT EXISTS fn_local_series(
 id TEXT PRIMARY KEY, source TEXT NOT NULL, info BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS fn_local_series_source ON fn_local_series(source);
CREATE TRIGGER IF NOT EXISTS fn_local_series_replaced AFTER DELETE ON fn_local_series
BEGIN UPDATE fn_local_generation SET seq=seq+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS fn_local_series_added AFTER INSERT ON fn_local_series
BEGIN UPDATE fn_local_generation SET seq=seq+1 WHERE id=1; END;
CREATE TRIGGER IF NOT EXISTS fn_local_series_edited AFTER UPDATE ON fn_local_series
BEGIN UPDATE fn_local_generation SET seq=seq+1 WHERE id=1; END;
-- A rolled-back sequence can be reused by another writer. This nonce cannot.
CREATE TABLE IF NOT EXISTS fn_local_stamp(id INTEGER PRIMARY KEY, version BLOB NOT NULL);
INSERT OR IGNORE INTO fn_local_stamp VALUES(1, randomblob(16));
CREATE TRIGGER IF NOT EXISTS fn_local_changed AFTER UPDATE OF seq ON fn_local_generation
BEGIN UPDATE fn_local_stamp SET version=randomblob(16) WHERE id=1; END;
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
_BUCKET = re.compile(r"(?i)^(?:movies?|videos?|TV|shows?|downloads?|inbox|电影|影片|剧集|电视剧|动漫|已完成|下载|合集"
                     r"|待整理|网盘|网盘下载|影视库|转存|已下载|新下载)$")
_TMDB = re.compile(r"(?i)[{\[]\s*tmdb(?:id)?[ ._-]*(\d+)\s*[}\]]")
_SEASON = re.compile(r"(?i)(?:^|[ ._-]+)(?:season\s*|S)(\d{1,2})$|第\s*([\d一二三四五六七八九十两]{1,3})\s*季$")
_EP = re.compile(r"(?i)^(?:E(?:P)?|第)?\s*(\d{1,4})(?:\s*集|$|[ ._-])")
_TAGGED_EP = re.compile(r"(?i)(?:\bEP?|第)\s*(\d{1,4})(?:\s*集|$|[ ._-])")
_MARK = re.compile(r"(?i)(?:[ ._-]+|^|\[|【)(?:[48]K|(?:2160|1080|720)p|UHD|FHD|BluRay|WEB[- .]?DL|HDTV|HEVC|x26[45]|H[.]?26[45]|REMUX)(?![a-z0-9])")
_TEMP = (".part", ".tmp", ".crdownload", ".aria2", ".!qb", ".download", ".partial")
_SUBTITLE = re.compile(r"(?i)(?:[._-](?:[a-z]{2,3}|hans|hant|forced|default|简体|繁体|简中|繁中|中文|英文|中英|双语|中英双语|强制)){0,3}\.(?:srt|vtt|ass|ssa|sup)$")


def incomplete(name: str, siblings) -> bool:
    """Siblings are case-folded names from a single directory listing."""
    key = name.casefold()
    return key.endswith(_TEMP) or any(key + s in siblings for s in _TEMP)


@dataclass(frozen=True)
class Film:
    title: str
    year: str
    season: int = 0
    episode: int = 0
    tmdb: int | None = None

    @property
    def identity(self):
        return self.tmdb or catalog._text(self.title), self.year, self.season, self.episode

    def destination(self, path, *, variant=""):
        raw = re.sub(r'[^\w .-]', ' ', self.title)[:50].encode()[:145]
        title = raw.decode("utf-8", "ignore").strip(" .-") or "Video"
        name = f"{title} ({self.year})" if self.year else title
        if self.tmdb:
            name += f" {{tmdb-{self.tmdb}}}"
        marker = re.sub(r"[^a-zA-Z0-9_-]", "", variant)[:24]
        suffix = (f" - {marker}" if marker else "") + Path(path).suffix.lower()
        if not self.episode:
            return f"Movies/{name}/{name}{suffix}"
        return f"Shows/{name}/Season {self.season:02}/{name} S{self.season:02}E{self.episode:02}{suffix}"


def _tmdb(ids):
    """Return 0 for conflicting or malformed IDs; None when none are present."""
    values = set(ids)
    if not values:
        return None
    number = values.pop()
    if values or not re.fullmatch(r"[1-9][0-9]{0,9}", number) or int(number) > 2147483647:
        return 0
    return int(number)


def _nfo(fs, path):
    with fs.open(path) as stream:
        raw = stream.read(131073)
    if len(raw) > 131072 or re.search(br"<!\s*(?:DOCTYPE|ENTITY)", raw, re.I) or b"\0" in raw:
        return {}
    try:
        node = ET.fromstring(raw.decode("utf-8-sig"))
    except (UnicodeError, ET.ParseError, ValueError):
        return {}
    if node.tag not in ("movie", "episodedetails", "tvshow"):
        return {}
    keys = ("title", "showtitle", "originaltitle", "year", "season", "episode", "premiered", "releasedate")
    if any(len(node.findall(k)) > 1 or any(len(e) for e in node.findall(k)) for k in keys):
        return {"invalid": True}
    info = {k: (node.findtext(k) or "").strip() for k in keys}
    info["type"] = node.tag
    if node.tag in ("movie", "tvshow"):
        # A uniqueid on an episodic NFO refers to the episode, never the show.
        ids = [tag for tag in node.findall("uniqueid") if tag.get("type", "").casefold() == "tmdb"]
        ids.extend(node.findall("tmdbid"))
        info["tmdb"] = _tmdb((tag.text or "").strip() for tag in ids)
        if info["tmdb"] == 0 or any(len(tag) for tag in ids):
            return {"invalid": True}
        info["title"] = info["title"] or info["originaltitle"]
        dates = {info[k][:4] for k in ("premiered", "releasedate") if _YEAR.fullmatch(info[k][:4])}
        if info["year"]:
            dates.add(info["year"])
        if len(dates) > 1:
            return {"invalid": True}
        info["year"] = next(iter(dates), "")
    return info


def _aliases(info):
    return {catalog._text(info.get(key) or "") for key in ("title", "originaltitle")} - {""}


def _with_show(info, show):
    if not show:
        return info
    if (show.get("type") != "tvshow" or info.get("type") == "movie"
            or (info.get("showtitle") and _aliases(show) and catalog._text(info["showtitle"]) not in _aliases(show))):
        return {"invalid": True}
    return dict(info, type="episodedetails", showtitle=show.get("title") or info.get("showtitle", ""),
                originaltitle=show.get("originaltitle", ""), tmdb=show.get("tmdb"), year=show.get("year", ""))


def _name(label):
    return _MARK.split(label)[0].replace(".", " ").replace("_", " ").strip(" -()（）[]【】")


def _season(value):
    if value.isdecimal():
        return int(value)
    digits = "一二三四五六七八九"
    value = value.replace("两", "二")
    if re.fullmatch(r"[一二三四五六七八九]?十[一二三四五六七八九]?", value):
        tens, _, units = value.partition("十")
        return (digits.index(tens) + 1 if tens else 1) * 10 + (digits.index(units) + 1 if units else 0)
    return digits.index(value) + 1 if len(value) == 1 and value in digits else None


def _eligible(path):
    file = Path(path)
    return (file.suffix.lower() in _VIDEO and not catalog.EXTRA.search(path) and not _PRIVATE.search(path)
            and not _LINK.search(file.stem) and not _MULTI.search(file.stem)
            and not any(_CAMERA.search(name) for name in (*file.parent.parts, file.stem)))


def correction(path: str, *, title: str, year: str = "", season: int = 0, episode: int = 0,
               tmdb: int | None = None) -> Film | None:
    """A reviewed match may resolve inconsistent metadata, never bypass file exclusions."""
    if (not _eligible(path) or (year and not re.fullmatch(r"(18|19|20)[0-9]{2}", year))
            or type(season) is not int or type(episode) is not int
            or not (0 <= season <= 99 and 0 <= episode <= 9999) or (season and not episode)
            or (tmdb is not None and (type(tmdb) is not int or not 0 < tmdb <= 2147483647))):
        return None
    title = " ".join(title.strip(" .-_()（）[]【】").split())
    if (not title or not title.isprintable() or not catalog._text(title) or len(title) > 160
            or _CAMERA.search(title) or _LINK.search(title) or _PRIVATE.search(title) or catalog.EXTRA.search(title)):
        return None
    return Film(title, year, season, episode, tmdb)


def identify(path: str, info: dict, manual="", *, single=True):
    file = Path(path)
    stem = _TMDB.sub("", file.stem).strip()
    if info.get("invalid") or not _eligible(path):
        return None
    markers = list(catalog.EPISODE.finditer(stem)) + list(catalog.CHINESE_EPISODE.finditer(stem))
    if len(markers) > 1:
        return None
    parent = file.parent
    folder = _SEASON.search(parent.name)
    season_hint = _season(folder[1] or folder[2]) if folder else None
    base = (parent.name[:folder.start()].strip(" .-_") or parent.parent.name) if folder else parent.name
    folder_ids = _TMDB.findall(base)
    tmdb = _tmdb(_TMDB.findall(file.stem) + folder_ids +
                 ([str(info["tmdb"])] if info.get("tmdb") is not None else []))
    if tmdb == 0:
        return None
    base = _TMDB.sub("", base).strip()
    label = stem
    season = episode = 0
    if markers:
        season, episode = map(int, markers[0].groups())
        label = stem[:markers[0].start()].strip(" .-_") or base
    elif folder and (match := _EP.match(stem)) and not _YEAR.fullmatch(match[1]):
        season, episode, label = season_hint, int(match[1]), base
    elif base and (match := _TAGGED_EP.search(stem)):
        season, episode = season_hint if folder else 1, int(match[1])
        label = stem[:match.start()].strip(" .-_") or base
    if info.get("episode"):
        if not re.fullmatch(r"\d{1,4}", info["episode"]) or not re.fullmatch(r"\d{1,2}", info.get("season", "")):
            return None
        pair = int(info["season"]), int(info["episode"])
        if episode and pair != (season, episode):
            return None
        season, episode = pair
        label = label if markers or folder else base
    if ((markers and not episode) or (folder and (not episode or season_hint != season))
            or (info.get("type") == "movie" and episode)
            or (info.get("type") == "episodedetails" and not episode)):
        return None
    year = info.get("year", "")
    dates = set(_YEAR.findall(label))
    if year:
        if not _YEAR.fullmatch(year):
            return None
        dates.add(year)
    trusted_name = bool(_YEAR.search(label) or episode or _TMDB.search(file.stem))
    label = _name(_YEAR.split(label)[0])
    nfo_title = info.get("showtitle" if episode else "title")
    aliases = {catalog._text(value) for value in (nfo_title, info.get("originaltitle")) if value}
    # A single main feature may be named "movie.mkv" inside a dated folder.
    # Do not infer a film from a generic year bucket or a folder of unrelated clips.
    folder_name = _name(_YEAR.split(base)[0])
    if folder_name and not _BUCKET.fullmatch(folder_name) and (_YEAR.search(base) or folder or folder_ids):
        if (_GENERIC.fullmatch(label) and (single or episode)) or catalog._text(label) == catalog._text(folder_name):
            dates.update(_YEAR.findall(base))
            label = folder_name
            trusted_name = True
        elif {catalog._text(label), catalog._text(folder_name)} <= aliases:
            dates.update(_YEAR.findall(base))
        else:
            # A dated folder with the wrong release name is ambiguous even
            # when the year agrees. Only an explicit reviewed match can decide.
            return None
    if len(dates) > 1:
        return None
    year = next(iter(dates), "")
    if (trusted_name and nfo_title and label and not _GENERIC.fullmatch(label)
            and catalog._text(label) not in aliases):
        return None
    title = nfo_title or manual
    if not title and not (year or episode or tmdb):
        # A bare filename is not enough evidence to share private footage.
        return None
    if not title and (_GENERIC.fullmatch(label) or _BUCKET.fullmatch(label)):
        return None
    return correction(path, title=title or label, year=year, season=season, episode=episode, tmdb=tmdb)


def _subtitles(parent, files, videos, siblings):
    """Pair a subtitle only with the longest matching, unambiguous video stem."""
    stems = {}
    for name in videos:
        stem = Path(name).stem.casefold()
        stems[stem] = None if stem in stems else name
    result = {}
    for entry in files:
        name = entry.name
        if (entry.is_dir or not entry.size or incomplete(name, siblings) or not siblings.get(name.casefold())
                or not _SUBTITLE.fullmatch(Path(name).suffix) or _PRIVATE.search(name)):
            continue
        stem = Path(name).stem
        for _ in range(4):
            if stem.casefold() in stems:
                video = stems[stem.casefold()]
                suffix = name[len(stem):]
                if video and _SUBTITLE.fullmatch(suffix):
                    result.setdefault(str(Path(parent, video)), []).append((entry, suffix))
                break
            stem = re.sub(r"[._-][^._-]+$", "", stem)
    return result


def walk(fs, overrides=None, *, unknown=None, subtitles=None, imported=None, include_ignored=False):
    for rel, entry, film, _ in _walk(fs, overrides, unknown=unknown, subtitles=subtitles, imported=imported,
                                     include_ignored=include_ignored):
        yield rel, entry, film


def _walk(fs, overrides=None, *, unknown=None, subtitles=None, imported=None, include_ignored=False):
    stack = [("", {})]
    visited = 0
    while stack:
        parent, show = stack.pop()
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
        if "tvshow.nfo" in sidecars:
            match = sidecars["tvshow.nfo"]
            show = _nfo(fs, str(Path(parent, match))) if match else {"invalid": True}
        if subtitles is not None:
            subtitles.clear()
            subtitles.update(_subtitles(parent, files, videos, sidecars))
        for entry in files:
            name = entry.name
            rel = str(Path(parent, name))
            if name.startswith((".", "@", "#")) or name.lower().endswith(_TEMP):
                continue
            if entry.is_dir:
                stack.append((rel, show if _SEASON.search(name) else {}))
                continue
            if not entry.size or Path(name).suffix.lower() not in _VIDEO or incomplete(name, sidecars):
                continue
            info = {}
            sidecar_present = "tvshow.nfo" in sidecars
            for sidecar in [Path(name).stem + ".nfo", "movie.nfo" if len(videos) == 1 else ""]:
                found = sidecars.get(sidecar.casefold(), "")
                sidecar_present |= found != ""
                if found is None:
                    info = {"invalid": True}
                    break
                if found:
                    info = _nfo(fs, str(Path(parent, found)))
                    break
            info = _with_show(info, show)
            override = (overrides or {}).get(rel, {})
            if override.get("version") != entry.version:
                override = {}
            if override.get("ignored") and not include_ignored:
                continue
            single = len(videos) == 1
            saved = (imported or {}).get(_key(rel))
            if "match" in override:
                film = correction(rel, **override["match"])
            elif saved and saved["version"] == entry.version:
                film = saved["film"]
            else:
                # Keep old title-only overrides subject to normal evidence checks.
                film = identify(rel, info, override.get("title", ""), single=single)
            if (not film and not override.get("ignored") and unknown is not None and len(unknown) < 20
                    and identify(rel, info, "待确认", single=single)):
                unknown.append({"path": rel, "version": entry.version})
            # Never reinterpret corrections, NFOs or previously reviewed imports as
            # raw episode numbers. Invalid sidecars also require explicit review.
            protected = bool(sidecar_present or show or "match" in override or override.get("title")
                             or saved and saved["version"] == entry.version)
            yield rel, entry, film, protected


def show_preview(config, page=0, query="", unresolved=False, imported=None):
    with storage.connect(config["folder"]) as fs:
        fs.check()
        result = {"count": 0, "size": 0, "review": 0, "sample": [], "unknown": [], "rows": [],
                  "page": page, "total": 0, "skipped": 0, "ignored": 0}
        query = query.strip().casefold()
        overrides = config.get("overrides") or {}
        for path, entry, film in walk(fs, overrides, unknown=result["unknown"], imported=imported, include_ignored=True):
            saved = overrides.get(path, {})
            ignored = saved.get("version") == entry.version and saved.get("ignored", False)
            if ignored:
                result["ignored"] += 1
            elif film:
                result["count"] += 1
                result["size"] += entry.size
                if len(result["sample"]) < 6:
                    result["sample"].append(asdict(film))
            else:
                result["review"] += 1
                if not _eligible(path):
                    result["skipped"] += 1
                    continue
            if (unresolved and (film or ignored)) or (query and query not in path.casefold()
                                        and not (film and query in film.title.casefold())):
                continue
            if page * PAGE <= result["total"] < (page + 1) * PAGE:
                result["rows"].append(dict(path=path, version=entry.version, match=asdict(film) if film else None, ignored=ignored,
                                           quality=fnos_quality.resolution(entry.name), size=entry.size))
            result["total"] += 1
        result["more"] = result["total"] > (page + 1) * PAGE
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
        if match := re.fullmatch(r"(?:movie|tv)-([1-9][0-9]{0,9})", target.get("id", "")):
            exact = (int(match[1]), *key[1:])
            result[exact] = row["id"] if exact not in result else None
    return result


def imports(store, source):
    """Keep reviewed labels after the downloader removes the original file."""
    with connect(store.database) as db:
        result = {}
        for row in db.execute("SELECT item,version,info FROM fn_local_imported WHERE source=?", (source,)):
            data = json.loads(store.box.decrypt(row["info"]))
            path = data.pop("copied_path", "")
            result[row["item"]] = dict(version=row["version"], film=Film(**data), path=path)
        return result


def scan_folder(store, source, config, scope, cancelled):
    """Publish a complete index snapshot in one transaction. Offline folders keep their last snapshot."""
    docs, numbered = [], []
    review = 0
    folder = config.get("target") or config["folder"]
    root = Path(folder.get("path", "")).name
    imported = imports(store, source) if config.get("target") else None
    overrides = config.get("target_overrides" if config.get("target") else "overrides")
    with storage.connect(config.get("target") or config["folder"]) as fs:
        fs.check()
        subtitles = {}
        for path, entry, film, protected in _walk(fs, overrides, imported=imported, subtitles=subtitles):
            if cancelled():
                return
            hint = None
            if not protected and (not film or not film.tmdb) and _eligible(path):
                hint = fnos_series.index_hint(path)
                if not hint and root and "/" not in path and _eligible(root + "/" + path):
                    hint = fnos_series.index_hint(root + "/" + path)
            if not film:
                review += 1
                if not hint:
                    continue
            # Never expose unresolved rows through the public media/playback table.
            record = dict(path=path, version=entry.version, size=entry.size, edited=protected, numbering=hint,
                          subtitles=[suffix for _, suffix in subtitles.get(path, [])])
            if film:
                record.update(asdict(film))
            payload = store.box.encrypt(json.dumps(record).encode())
            row = (_key(source, path, entry.version), source, payload)
            if film:
                docs.append((*row, film))
            else:
                numbered.append(row)
    if cancelled():
        return
    with connect(store.database) as db:
        jobs = _matches(db, scope)
        db.execute("DELETE FROM fn_local_series WHERE source=?", (source,))
        db.executemany("INSERT INTO fn_local_series VALUES(?,?,?)", numbered)
        db.execute("DELETE FROM fn_local_media WHERE source=?", (source,))
        db.executemany("INSERT INTO fn_local_media VALUES(?,?,?,?)",
                       ((key, sid, info, jobs.get(film.identity)) for key, sid, info, film in docs))
    return len(docs), review


def _observe(observations, source, seen, rel, entry, now):
    """A missing or changed version must survive another scan before copying."""
    key = _key(rel)
    previous = seen.get(key)
    if not previous or previous["version"] != entry.version:
        observations.append((source, key, entry.version, now))
        return None
    if now - previous["observed"] < 60 or now - entry.mtime < 60:
        return None
    return previous


def _same_bytes(src, rel, entry, dest, path, existing, cancelled):
    if existing.size != entry.size:
        return False
    with src.open(rel, expected=entry) as left, dest.open(path, expected=existing) as right:
        remaining = entry.size
        while remaining:
            if cancelled():
                raise storage.Cancelled("已暂停整理")
            block = left.read(min(storage.BLOCK, remaining))
            if not block or block != right.read(len(block)):
                return False
            remaining -= len(block)
    return src.stat(rel).version == entry.version and dest.stat(path).version == existing.version


def _destination(src, rel, entry, dest, imported, editions, film, cancelled):
    grade = fnos_quality.resolution(entry.name) or ""
    path = film.destination(rel, variant=grade)
    # Only assign secondary names alongside known imports. A pre-existing
    # unmanaged file must never be overwritten or treated as our own.
    owned = imported.get(_key(path))
    if owned and owned["film"].identity != film.identity:
        raise storage.Conflict("同名文件待核对")
    occupied = False
    candidates = editions.get(film.identity, {})
    if owned and path not in candidates:  # Legacy imports only had an opaque path hash.
        candidates = {path: owned["version"], **candidates}
    for existing_path, version in candidates.items():
        try:
            existing = dest.stat(existing_path)
        except storage.Missing:
            continue
        if existing.version != version:
            if path == existing_path:
                raise storage.Conflict("同名文件待核对")
            continue
        occupied |= path == existing_path
        if _same_bytes(src, rel, entry, dest, existing_path, existing, cancelled):
            return existing_path, True
    if not occupied:
        return path, False
    return film.destination(rel, variant=f"{grade or 'v'}-{_key(rel, entry.version)[:10]}"), False


def _remember(store, source, rel, entry, target, imported=None, saved=None):
    with connect(store.database) as db:
        if saved:
            payload = dict(**asdict(saved["film"]), copied_path=saved["path"])
            db.execute("INSERT OR REPLACE INTO fn_local_imported VALUES(?,?,?,?)",
                       (source, target, saved["version"], store.box.encrypt(json.dumps(payload).encode())))
            imported[target] = saved
        db.execute("UPDATE fn_local_inbox SET target=? WHERE source=? AND item=? AND version=?",
                   (target, source, _key(rel), entry.version))


def organize(store, source, config, cancelled, progress, *, observe_only=False):
    now = int(time.time())
    copied = pending = conflicts = review = duplicates = captions = 0
    with connect(store.database) as db:
        seen = {row["item"]: row for row in db.execute("SELECT * FROM fn_local_inbox WHERE source=?", (source,))}
    imported = imports(store, source)
    editions = {}
    for saved in imported.values():
        if saved["path"]:
            editions.setdefault(saved["film"].identity, {})[saved["path"]] = saved["version"]
    observations = []
    subtitles = {}
    with storage.connect(config["folder"]) as src, storage.connect(config["target"]) as dest:
        dest.check()
        for rel, entry, film in walk(src, config.get("overrides"), subtitles=subtitles):
            if cancelled():
                return
            if not film:
                review += 1
                continue
            paired = []
            for sub, suffix in subtitles.get(rel, []):
                relative = str(Path(rel).with_name(sub.name))
                state = _observe(observations, source, seen, relative, sub, now)
                if state and not state["target"]:
                    paired.append((relative, sub, suffix))
            previous = _observe(observations, source, seen, rel, entry, now)
            if not previous:
                pending += 1
                continue
            target = previous["target"]
            if observe_only:
                if not target or paired:
                    pending += 1
                continue
            try:
                if target:
                    duplicate = target.startswith("duplicate:")
                    target = target.removeprefix("duplicate:")
                    saved = imported.get(target)
                    if not saved:
                        continue
                    # A correction to an already imported video changes its
                    # catalog entry only. No duplicate or rename on the NAS.
                    override = config.get("overrides", {}).get(rel, {})
                    relabel = not duplicate and override.get("version") == entry.version and film != saved["film"]
                    if not relabel and not paired:
                        continue
                    path = saved["path"] or saved["film"].destination(rel)
                    if _key(path) != target or dest.stat(path).version != saved["version"]:
                        conflicts += 1
                        continue
                    if relabel:
                        _remember(store, source, rel, entry, target, imported, dict(saved, film=film, path=path))
                        editions.get(saved["film"].identity, {}).pop(path, None)
                        editions.setdefault(film.identity, {})[path] = saved["version"]
                else:
                    path, duplicate = _destination(src, rel, entry, dest, imported, editions, film, cancelled)
                    if duplicate:
                        _remember(store, source, rel, entry, "duplicate:" + _key(path))
                        duplicates += 1
                    else:
                        progress(f"正在复制《{film.title}》")
                        result = storage.copy(src, rel, dest, path, expected=entry, cancelled=cancelled)
                        if result.size != entry.size or src.stat(rel).version != entry.version:
                            raise storage.StorageError("复制期间原文件发生变化，请核对后重试")
                        _remember(store, source, rel, entry, _key(path), imported,
                                  dict(version=result.version, film=film, path=path))
                        editions.setdefault(film.identity, {})[path] = result.version
                        copied += 1
                for relative, sub, suffix in paired:
                    subtitle = str(Path(path).with_suffix("")) + suffix
                    try:
                        storage.copy(src, relative, dest, subtitle, expected=sub, cancelled=cancelled)
                    except (storage.Conflict, storage.Missing):
                        conflicts += 1
                        continue
                    _remember(store, source, relative, sub, _key(subtitle))
                    captions += 1
            except storage.Cancelled:
                return
            except (storage.Conflict, storage.Missing):
                conflicts += 1
    if observations and not cancelled():
        with connect(store.database) as db:
            db.executemany("INSERT OR REPLACE INTO fn_local_inbox VALUES(?,?,?,?,NULL)", observations)
    if observe_only:
        return f"谨慎模式已暂停自动复制，待整理或仍在下载 {pending} 部，待核对 {review} 部"
    return (f"已复制 {copied} 部、字幕 {captions} 个，等待下载完成 {pending} 部，"
            f"待核对 {review} 部，重复跳过 {duplicates} 部，冲突保留 {conflicts} 个")
