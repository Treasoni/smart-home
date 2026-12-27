"""Classify an explicit batch of names. The model never selects paths or operations."""
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import catalog, fnos_advisor, fnos_sources
from .fnos_skill_types import Entry, SkillError
from .transfer_types import name_key, root_names

SKILL = Path(__file__).parent / "skills/drive-organize/SKILL.md"
# Update with the reviewed instructions when the bundled Skill changes.
_SKILL_SHA256 = "00da5544e2c680e8d88a7fb7fda8810e99c084d00eca0ac4f392ca9e5a2cfc49"
LIMIT = 20
_EXTRA = re.compile(r"预告|花絮|片段|先导|特辑|合集|解说|广告|预览|样片|幕后|trailer|teaser|sample|bonus|extras?|behind.the.scenes", re.I)
_BAD = re.compile(r"""[/\\:*?"<>|%]|\.{2}""")
_SEPARATORS = re.compile(r"[\s_.·\-]+")
_SEASON = re.compile(r"(?i)S\d{1,2}E|第\s*\d+\s*[集季]|E[Pp]?\d{1,4}\b")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def instructions():
    try:
        text = SKILL.read_text(encoding="utf-8")
        if hashlib.sha256(text.encode()).hexdigest() == _SKILL_SHA256:
            return text
    except (OSError, UnicodeError):
        pass
    raise SkillError("安装包中的整理指令缺失或不完整，请更新影视墙后重试。")


def safe(name):
    return (bool(root_names([name])) and not _BAD.search(unicodedata.normalize("NFKC", name))
            and not name.startswith(".") and name == name.strip().rstrip(".")
            and len(name.encode()) <= 240)


def eligible(entry):
    return (not entry.folder and entry.size > 0 and safe(entry.name)
            and PurePosixPath(entry.name).suffix.lower() in fnos_sources._VIDEO
            and not _EXTRA.search(entry.name) and not fnos_sources._PRIVATE.search(entry.name))


@dataclass(frozen=True, repr=False)
class Plan:
    source: Entry
    folders: tuple[str, ...]
    base: str


def _plain(value):
    return _SEPARATORS.sub("", unicodedata.normalize("NFKC", value)).casefold()


def _parse(entry, row):
    title, year = row["title"], row["year"]
    season, episode = row["season"], row["episode"]
    if not (isinstance(title, str) and safe(title) and re.search(r"\w", title) and isinstance(year, str)
            and type(season) is type(episode) is int and 0 <= season <= 99 and 0 <= episode <= 9999):
        raise ValueError
    # Anchor the recognized title in the actual name. No invented title, year, or episode.
    stem = PurePosixPath(entry.name).stem
    first = re.sub(r"^(?:\[[^\]]{1,30}\]|【[^】]{1,30}】)\s*", "", stem)
    prefix = _plain(title)
    before = re.split(r"(?i)(?<!\d)(?:19|20)\d{2}(?!\d)|S\d{1,2}[ ._-]*E\d|第\s*\d+\s*季", first, 1)[0]
    if not prefix or _plain(before.rstrip(" ._-([（【")) != prefix:
        raise ValueError
    years = set(fnos_sources._YEAR.findall(stem))
    if (year and (not re.fullmatch(r"(?:19|20)\d{2}", year) or years != {year})) or (not year and years):
        raise ValueError
    markers = catalog.EPISODE.findall(stem) + catalog.CHINESE_EPISODE.findall(stem)
    display = title + (f" ({year})" if year else "")
    if season and episode:
        if (len(markers) != 1 or tuple(map(int, markers[0])) != (season, episode)
                or re.search(r"(?i)E\d+\s*[-~+E]\s*E?\d+|第\s*\d+\s*[-~至]\s*\d+\s*集", stem)):
            raise ValueError
        tag = f"S{season:02d}E{episode:02d}"
        folders = ("Shows", display, f"Season {season:02d}", tag)
        base = f"{display} {tag}"
    else:
        if season or episode or markers or not year or _SEASON.search(stem):
            raise ValueError
        folders, base = ("Movies", display), display
    if not all(map(safe, folders)) or not safe(base + PurePosixPath(entry.name).suffix):
        raise ValueError
    return Plan(entry, folders, base)


async def classify(config, entries, *, prompt=None):
    if not entries:
        return []
    if len(entries) > LIMIT or not all(map(eligible, entries)):
        raise SkillError("候选视频数量或名称不符合要求，请检查待整理目录。")
    try:
        payload = [{"index": i, "name": item.name} for i, item in enumerate(entries)]
        answer = await fnos_advisor._chat(config, prompt or instructions(), payload, batch=True)
        if (set(answer) != {"items"} or not isinstance(answer["items"], list)
                or len(answer["items"]) > len(entries)):
            raise ValueError
        plans, used, targets = [], set(), set()
        for row in answer["items"]:
            if not isinstance(row, dict) or set(row) != {"index", "title", "year", "season", "episode"}:
                raise ValueError
            i = row["index"]
            if type(i) is not int or i in used or not 0 <= i < len(entries):
                raise ValueError
            used.add(i)
            try:
                plan = _parse(entries[i], row)
            except ValueError:
                continue
            target = tuple(map(name_key, plan.folders))
            if target not in targets:
                targets.add(target)
                plans.append(plan)
        return plans
    except (ValueError, OSError, RecursionError):
        raise SkillError("模型未返回有效的整理清单。请测试 AI 模型 API 后再试。") from None
