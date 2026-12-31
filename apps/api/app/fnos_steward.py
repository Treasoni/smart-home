"""Shared household policy, curated aliases and an encrypted, bounded activity log."""
import json
import re
import time
import unicodedata
from pathlib import PurePosixPath
from uuid import uuid4

from . import catalog, fnos_quality as quality

MODE = "FNOS_COLLECTION_MODE"
SCHEMA = """
CREATE TABLE IF NOT EXISTS fn_aliases (
 id TEXT PRIMARY KEY, film TEXT NOT NULL, year TEXT NOT NULL, info BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS fn_alias_title ON fn_aliases(film,year);
CREATE TABLE IF NOT EXISTS fn_activity(
 id INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES fn_jobs(id) ON DELETE CASCADE,
 at INTEGER NOT NULL, kind TEXT NOT NULL, info BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS fn_activity_job ON fn_activity(job,id);
CREATE TABLE IF NOT EXISTS fn_upgrades(
 job TEXT PRIMARY KEY REFERENCES fn_jobs(id) ON DELETE CASCADE, previous BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS fn_editions(
 job TEXT NOT NULL REFERENCES fn_jobs(id) ON DELETE CASCADE, grade TEXT NOT NULL,
 receipt BLOB, at INTEGER NOT NULL, PRIMARY KEY(job, grade)
);
"""


def mode(store):
    value = store.values.get(MODE)
    return value if value in ("auto", "cautious") else "smart"


def pack(store, value):
    return store.box.encrypt(json.dumps(value, ensure_ascii=False).encode())


def unpack(store, blob):
    return json.loads(store.box.decrypt(blob))


def log(db, store, job, kind, message, **fields):
    """Never retain a model prompt, key, sharing URL, passcode or file path in the timeline."""
    data = dict(message=message, **fields)
    last = db.execute("SELECT kind,info FROM fn_activity WHERE job=? ORDER BY id DESC LIMIT 1", (job,)).fetchone()
    if last and last[0] == kind and unpack(store, last[1]) == data:
        return
    db.execute("INSERT INTO fn_activity(job,at,kind,info) VALUES(?,?,?,?)",
               (job, int(time.time()), kind, pack(store, data)))
    db.execute("""DELETE FROM fn_activity WHERE job=? AND id<=(SELECT id FROM fn_activity
                  WHERE job=? ORDER BY id DESC LIMIT 1 OFFSET 80)""", (job, job))


def alias_text(value):
    from .fnos_identify import label
    name = " ".join(unicodedata.normalize("NFKC", value).split())
    if (not 2 <= len(name) <= 64 or name != label(name) or not catalog._text(name)
            or re.search(r"[#@|/:\\*?%=]|^\d{5,}$|\.(?:mkv|mp4|ts|avi|srt)$", name, re.I)):
        raise ValueError("请填写不含链接、账号和文件扩展名的片名")
    return name


def aliases(db, store, card):
    result = []
    for key, blob in db.execute("SELECT id,info FROM fn_aliases WHERE film=? AND year=? ORDER BY rowid DESC",
                                (card.id, card.year)):
        row = unpack(store, blob)
        if row["title"] == card.title:
            result.append(dict(id=key, name=row["name"]))
    return result


def add_alias(db, store, card, value):
    name = alias_text(value)
    existing = aliases(db, store, card)
    if catalog._text(name) in {catalog._text(v) for v in [card.title, *(r["name"] for r in existing)]}:
        raise ValueError("已经有这个片名")
    if len(existing) >= 8:
        raise ValueError("每部最多八个别名，请先移除不用的名称")
    db.execute("INSERT INTO fn_aliases VALUES(?,?,?,?)",
               (uuid4().hex, card.id, card.year, pack(store, dict(name=name, title=card.title))))


def search_order(names, attempt, strategy):
    if not names:
        return []
    start = attempt % len(names)
    return (names[start:] + names[:start])[:3 if strategy == "auto" else 1]


def subtitles(names):
    if not names:
        return "未发现同名外挂字幕"
    if any(re.search(r"(?:^|[._\- ])(?:chs|cht|zh|chi|zho|cmn|hans|hant)(?:[._\- ]|$)|中文|中英|双语|简体|繁体",
                     name, re.I) for name in names):
        return "发现中文外挂字幕"
    return "发现外挂字幕，语言待核对"


def score(card, name, grade, *, matched, size=0, subs=(), video=None, cover=0):
    """Rank evidence, not probability. Never use this number as write permission."""
    total, reasons = 0, []
    def mark(n, label):
        nonlocal total
        total += n
        reasons.append(label)
    if matched:
        mark(38, "名称与目标相符")
    if card.year and card.year in name:
        mark(8, "年份相符")
    if grade:
        mark([19, 14, 9][quality.rank(grade)], "标注 " + grade.upper())
    if re.search(r"blu[\W_]?ray|remux|web[\W_]?dl|原盘", name, re.I):
        mark(5, "有版本标记")
    if re.search(r"枪版|抢先|机翻|水印|(?:^|[ ._-])(?:cam|telesync|hdtc)(?:[ ._-]|$)", name, re.I):
        mark(-25, "疑似低质量版本")
    if subs:
        mark(6 if "中文" in subtitles(subs) else 3, subtitles(subs))
    if size:
        mark(5, "已读取文件清单")
    if cover > 1:
        mark(min(7, cover), f"覆盖 {cover} 个待补集数")
    if video and video.get("status") == "ok":
        mark(12, "已读取视频参数")
    return max(0, min(100, total)), reasons


def offer_score(card, candidate, cover=0):
    paths = [PurePosixPath(p).name for p in candidate.files]
    name = " ".join(paths[:4]) if paths else candidate.label
    grade = candidate.qualities[0] if candidate.qualities else None
    return score(card, name, grade, matched=bool(paths) and not candidate.manual_only, cover=cover)[0]


def upgrading(db, job):
    return bool(db.execute("SELECT 1 FROM fn_upgrades WHERE job=?", (job,)).fetchone())
