"""Reconcile subscriptions with existing, versioned local, NAS and cloud snapshots."""
import json
from pathlib import PurePosixPath
from collections import OrderedDict, defaultdict

from . import catalog, fnos_library_scan as scan, fnos_quality, fnos_series, fnos_steward


def _local(db, store):
    config = store.values.get(scan.KEY)
    if not config:
        return
    records = json.loads(config)
    if not records or not db.execute("SELECT 1 FROM sqlite_master WHERE name='fn_local_media'").fetchone():
        return
    revision = db.execute("SELECT version FROM fn_local_stamp WHERE id=1").fetchone()
    stamp = (config, revision[0])
    previous = getattr(store, "_local_inventory", None)
    if previous and previous[0] == stamp:
        yield from previous[1]
        return
    rows = []
    for key, source, data in db.execute("""SELECT id,source,info FROM fn_local_media
                                         UNION ALL SELECT id,source,info FROM fn_local_series"""):
        record = records.get(source)
        if not record or record.get("paused"):
            continue
        film = fnos_steward.unpack(store, data)
        folder = record.get("target") or record["folder"]
        rows.append(dict(id=key, drive="local" if folder["kind"] == "local" else "nas",
                         film=film if film.get("title") else None, path=film["path"], size=film["size"], shared=True,
                         edited=film.get("edited", True), numbering=film.get("numbering"),
                         quality=fnos_quality.resolution(PurePosixPath(film["path"]).name),
                         subtitles=film.get("subtitles", [])))
    store._local_inventory = (stamp, rows)
    yield from rows


def all_items(db, store, *, private=False):
    from . import fnos_drive_library as cloud
    yield from _local(db, store)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='fn_drive_index'").fetchone():
        for item in cloud.inventory(store, db):
            if private or item["shared"]:
                yield item


def _extract(card, item, mapping):
    film = item.get("film") or {}
    tmdb = film.get("tmdb")
    if tmdb and tmdb != card.number:
        return None
    if card.kind == "tv" and not item.get("edited") and fnos_series.ambiguous(item.get("match_path") or item["path"], card.title):
        return None
    if not item.get("edited") and (hint := item.get("numbering")):
        # A filename parser may have defaulted EP37 to S01E37. An absolute
        # episode is never evidence of season one without a confirmed rule.
        title, year, number = hint
        if card.kind == "tv" and title == catalog._text(card.title) and year == card.year:
            return mapping.get(number)
        return None
    if not film or bool(film.get("episode")) != (card.kind == "tv"):
        return None
    if not tmdb and (not card.year or card.year != film.get("year")
                     or catalog._text(film["title"]) != catalog._text(card.title)):
        return None
    return film.get("season", 0), film.get("episode", 0)


def _entry(item):
    return dict(provider=item["drive"], quality=item.get("quality") or None, size=item["size"],
                id=item["id"], shared=item["shared"], subtitles=fnos_steward.subtitles(item.get("subtitles")),
                subtitle_checked="subtitles" in item)


def _priority(item):
    return (fnos_quality.rank(item["quality"]), -item["size"])


def _map(db, store):
    """Reuse one in-memory lookup across hundreds of episodes, scoped to live grants."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    local = db.execute("SELECT version FROM fn_local_stamp WHERE id=1").fetchone()[0] if "fn_local_stamp" in tables else None
    heads = tuple(map(tuple, db.execute("SELECT * FROM fn_drive_head ORDER BY slot"))) if "fn_drive_head" in tables else ()
    slots = tuple(r[0] for r in db.execute("SELECT slot FROM fn_native ORDER BY slot")) if "fn_native" in tables else ()
    stamp = store.revision, local, heads, slots
    previous = getattr(store, "_inventory_map", None)
    if previous and previous[0] == stamp:
        return previous[1]
    rows = defaultdict(list)
    for item in all_items(db, store, private=True):
        film = item.get("film") or {}
        key = film.get("tmdb") or catalog._text(film.get("title", ""))
        if "numbering" not in item and not item.get("edited") and not film.get("tmdb"):
            hint = fnos_series.index_hint(item["path"])
            if not hint and item.get("match_path") and item["match_path"] != item["path"]:
                hint = fnos_series.index_hint(item["match_path"])
            item = dict(item, numbering=hint)
        if item.get("numbering") and not item.get("edited"):
            key = item["numbering"][0]
        if key:
            rows[key].append(item)
    store._inventory_map = stamp, rows
    return rows


def _series(db, store, card, private):
    """Keep only the current snapshot, separated by visibility and confirmed numbering."""
    rows = _map(db, store)
    cache = getattr(store, "_inventory_series", None)
    if cache is None or cache[0] is not rows:
        cache = store._inventory_series = rows, OrderedDict()
    answers = cache[1]
    key = card.kind, card.number, card.title, card.year, private
    mapping = fnos_series.absolute_series(db, "wall", card) if card.kind == "tv" else {}
    if key in answers and answers[key][0] == mapping:
        answers.move_to_end(key)
        return answers[key][1]
    results = {}
    for group in (rows.get(card.number, ()), rows.get(catalog._text(card.title), ())):
        for item in group:
            if not private and not item["shared"]:
                continue
            pair = _extract(card, item, mapping)
            if pair is None:
                continue
            row = _entry(item)
            if pair not in results or _priority(row) < _priority(results[pair]):
                results[pair] = row
    answers[key] = mapping, results
    answers.move_to_end(key)
    while len(answers) > 32 or sum(len(m) + len(r) for m, r in answers.values()) > 24000:
        answers.popitem(last=False)
    return results


def series(db, store, card, *, private=False):
    """The best known edition of each individual episode. No guessed title-only joins."""
    return {pair: dict(data) for pair, data in _series(db, store, card, private).items()}


def lookup(db, store, card, *, private=False):
    if card.kind == "tv" and not card.episode:
        return None
    row = _series(db, store, card, private).get((card.season or 0, card.episode or 0))
    return dict(row) if row else None


def receipt(db, store, job):
    row = db.execute("SELECT receipt FROM fn_receive WHERE job=? AND receipt IS NOT NULL", (job,)).fetchone()
    if not row:
        return None
    saved = fnos_steward.unpack(store, row[0])
    return dict(provider=saved["provider"], size=saved["size"],
                quality=saved.get("grade") or fnos_quality.resolution(saved["name"]),
                subtitles="转存后需在目标目录复查字幕", subtitle_checked=False)
