"""Owner-confirmed series numbering and non-authoritative share coverage hints."""
import json
import re
import time
from collections import defaultdict
from pathlib import PurePosixPath
from types import SimpleNamespace

from . import catalog, fnos_quality, providers


SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_absolute (
    follow TEXT NOT NULL REFERENCES fn_follows(id) ON DELETE CASCADE,
    season INTEGER NOT NULL, offset INTEGER NOT NULL, PRIMARY KEY (follow, season)
);
"""


def mappings(db, scope, card, *, override=None, aired_only=True):
    """An offset applies only to this follow's listed regular episodes, never a whole NAS."""
    if card.kind != "tv" or not card.year:
        return {}
    rows = db.execute("""SELECT id, target, episodes FROM fn_follows
        WHERE library=? AND film=? AND (id=? OR EXISTS(SELECT 1 FROM fn_absolute WHERE follow=fn_follows.id))""",
                      (scope, card.id, override[0] if override else None))
    table = defaultdict(set)
    for row in rows:
        target = json.loads(row["target"])
        if (target["title"], target["year"]) != (card.title, card.year):
            continue
        offsets = {r[0]: r[1] for r in db.execute(
            "SELECT season,offset FROM fn_absolute WHERE follow=?", (row["id"],))}
        if override and row["id"] == override[0]:
            offsets[override[1]] = override[2]
        for ep in json.loads(row["episodes"]):
            season, number = ep["season"], ep["episode"]
            if season in offsets and season > 0 and (ep["aired"] or not aired_only):
                table[season, number].add(number + offsets[season])
    return table


def absolute_series(db, scope, card):
    """Only return a one-to-one mapping, even if later TMDB revisions create overlap."""
    rows = mappings(db, scope, card)
    owners = defaultdict(set)
    for key, values in rows.items():
        for n in values:
            owners[n].add(key)
    return {n: key for key, values in rows.items() if len(values) == 1
            for n in values if 0 < n <= 99999 and len(owners[n]) == 1}


def absolute(db, scope, card):
    if card.kind != "tv" or not card.season or not card.episode:
        return None
    return next((n for n, pair in absolute_series(db, scope, card).items()
                 if pair == (card.season, card.episode)), None)


_ABSOLUTE = re.compile(r"(?:e(?:p(?:isode)?)?\s*|第\s*)?(\d{1,5})(?:\s*[集话話])?")
_SPECIAL = re.compile(r"特别|特別|番外|剧场|劇場|花絮|合并|合集版|预告|总集篇|總集篇|上下集|"
                      r"(?<![a-z])(?:ova|oad|ona|sp|special|op|ed|ncop|nced|extra|pv)(?![a-z])", re.I)


_MULTI = re.compile(r"(?:EP?|第)\s*\d+\s*[集话話]?\s*(?:[-+~&,、至–—]\s*(?:EP?|第)?|EP?|第)"
                    r"\s*\d+(?!\d|[ipk])", re.I)


def ambiguous(path, title=""):
    """A season marker does not turn a special or a combined file into one episode."""
    from . import fnos_extract as extract

    if not isinstance(path, str) or not path:
        return True
    text = path.replace(title, " ") if title else path
    return bool(extract._BONUS.search(text) or _SPECIAL.search(text) or _MULTI.search(text))


def _number(card, path, original=""):
    """Parse only single regular episodes with title and year evidence.

    Bare numbers are permitted in a named, dated folder. A season marker, an
    ambiguous parent, a range, an extra or an unknown numeric token vetoes it.
    """
    from . import fnos_extract as extract, fnos_sources as sources

    if (card.kind != "tv" or not card.year or not isinstance(path, str) or len(path) > 512
            or PurePosixPath(path).suffix.lower() not in sources._VIDEO or "\\" in path):
        return None
    parts = path.split("/")
    if not all(extract._safe(part) for part in parts):
        return None
    parts[-1] = PurePosixPath(parts[-1]).stem
    names = sorted({extract._tokens(n) for n in (card.title, original) if n}, key=len, reverse=True)
    named = dated = False
    for idx, part in enumerate(parts):
        leaf = idx == len(parts) - 1
        text = " " + extract._tokens(part) + " "
        for title in names:
            marker = f" {title} "
            if title and marker in text:
                text = text.replace(marker, " ", 1)
                named = True
                break
        if extract._BONUS.search(text) or _SPECIAL.search(text) or extract._SEASON.search(text):
            return None
        # Long-running shows can have EP2001 or 第2020话. These explicit
        # episode markers never supply year evidence or contradict a dated folder.
        dates = set()

        def remove_date(hit):
            if leaf and (re.search(r"(?:^|\s)(?:e(?:p(?:isode)?)?|第)\s*$", text[:hit.start()])
                         or re.match(r"\s*[集话話]", text[hit.end():])):
                return hit[0]
            dates.add(hit[0])
            return " "

        text = sources._YEAR.sub(remove_date, text)
        if dates and dates != {card.year}:
            return None
        dated |= bool(dates)
        rest = [w for w in text.split() if not extract._QUALITY.fullmatch(w)]
        if not leaf:
            if any(w not in {"全集", "合集", "动画", "动漫", "正片", "番剧", "剧集", "电视剧", "影视库",
                             "shows", "tv", "anime"} for w in rest):
                return None
            continue
        hit = _ABSOLUTE.fullmatch(" ".join(rest))
        if hit and named and dated and int(hit[1]) > 0:
            return int(hit[1])
    return None


# Reject ordinary movie filenames (only a year and resolution) before
# normalizing every directory component in a full library snapshot.
_NUMBER_HINT = re.compile(r"(?:e(?:p(?:isode)?)?|第)\s*\d+|\d+\s*[集话話]|"
                          r"(?<![a-z\d])(?!(?:19|20)\d{2}(?!\d))\d{1,5}(?![a-z\d])", re.I)


def index_hint(path):
    """Index a possible absolute episode by title, without inventing a season.

    A hint can only participate in reconciliation through an approved mapping.
    Resolve once per snapshot, never once per missing episode in a long show.
    """
    from . import fnos_extract as extract, fnos_sources as sources

    if (not path or len(path) > 512 or not sources._YEAR.search(path) or catalog.EPISODE.search(path)
            or catalog.CHINESE_EPISODE.search(path) or not _NUMBER_HINT.search(path.rsplit("/", 1)[-1])):
        return None
    parents = path.split("/")
    parents[-1] = PurePosixPath(parents[-1]).stem
    for part in reversed(parents):
        text = extract._tokens(part)
        for hit in sources._YEAR.finditer(text):
            name = text[:hit.start()].strip()
            if name and len(name) <= 160:
                card = SimpleNamespace(title=name, year=hit[0], kind="tv")
                if number := _number(card, path):
                    return name, hit[0], number
    return None


def possible(card, path, original=""):
    """A number alone is never an approved translation."""
    return _number(card, path, original) is not None


def matches(card, path, absolute, original=""):
    return bool(type(absolute) is int and absolute > 0 and card.season and card.episode
                and _number(card, path, original) == absolute)


def shares(db, jobs, card):
    """Aggregate only live, episode-specific index hints. No share names or links in UI."""
    if card.kind != "tv":
        return {}
    from . import fnos_extract as extract, fnos_sources as sources

    pool = defaultdict(set)
    rows = db.execute("""SELECT j.id,j.season,j.episode,j.target,c.evidence FROM fn_jobs j
        JOIN fn_candidates c ON c.job=j.id WHERE j.library=? AND j.film=? AND j.season>0
        AND j.status='review' AND c.expires_at>? ORDER BY j.season,j.episode,c.rowid""",
                      (jobs.scope, card.id, time.time()))
    excluded = defaultdict(set)
    for row in db.execute("""SELECT e.job,e.evidence FROM fn_search_exclusions e JOIN fn_jobs j ON j.id=e.job
        WHERE j.library=? AND j.film=? AND e.until>?""", (jobs.scope, card.id, time.time())):
        excluded[row["job"]].add(jobs.store.box.decrypt(row["evidence"]).decode())
    numbers = {pair: n for n, pair in absolute_series(db, jobs.scope, card).items()}
    until, original = jobs.original_titles.get((card.id, card.title, card.year), (0, ""))
    if until <= time.monotonic():
        original = ""
    titles = [extract._tokens(n) for n in (card.title, original) if n]
    for row in rows:
        item = jobs._evidence(row)
        if (item.manual_only or item.verdict == "invalid" or not item.files or item.key in excluded[row["id"]]
                or item.key.partition(":")[0] not in providers.DRIVES):
            continue
        target = json.loads(row["target"])
        if (target["title"], target["year"]) != (card.title, card.year):
            continue
        pair = row["season"], row["episode"]
        for path in item.files:
            name = PurePosixPath(path).name
            if (PurePosixPath(path).suffix.lower() not in sources._VIDEO
                    or ambiguous(path, card.title)
                    or not fnos_quality.accepts(target.get("quality"), fnos_quality.resolution(name.replace(card.title, "")))):
                continue
            markers = catalog.EPISODE.findall(name) + catalog.CHINESE_EPISODE.findall(name)
            if len(markers) == 1 and tuple(map(int, markers[0])) == pair:
                normalized = " " + extract._tokens(path) + " "
                if (not any(n and f" {n} " in normalized for n in titles)
                        or set(sources._YEAR.findall(path.replace(card.title, ""))) - {card.year}):
                    continue
            elif pair not in numbers or _number(card, path, original) != numbers[pair]:
                continue
            pool[item.key].add(pair)
            break
    return pool


def coverage(db, jobs, card):
    """A tie breaker among otherwise valid offers, never authority to transfer."""
    return {key: len(pairs) for key, pairs in shares(db, jobs, card).items()}


def plan(episodes, pool):
    """Greedy set cover of remaining gaps. Assign an episode to at most one hint."""
    missing = {(e["season"], e["episode"]) for e in episodes if e["aired"] and e["status"] == "missing"}
    hints = []
    while missing and pool and len(hints) < 24:
        key = max(pool, key=lambda k: len(pool[k] & missing))
        assigned = pool[key] & missing
        if not assigned:
            break
        drive = key.partition(":")[0]
        hints.append({"provider": providers.DRIVES[drive][0], "episodes": sorted(assigned)})
        missing -= assigned
    return hints
