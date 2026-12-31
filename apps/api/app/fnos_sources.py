"""Read-only PanSou discovery. Share addresses are evidence, never HTTP targets."""
import asyncio
import ipaddress
import json
import os
import re
import time
from datetime import datetime
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import parse_qs, unquote

from pydantic import Field

from . import catalog, fnos, fnos_quality as quality, providers
from .fnos_catalog import Card


# Embedded searches aggregate a number of remote sources. Their first response
# often takes longer than a plain website, even on a healthy local connection.
BUNDLED_URL = "http://127.0.0.1:8888" if os.getenv("FNOS_CONTROL_FD") else "http://pansou:8888"
BUNDLED_SECONDS = 12


class SearchUnavailable(ValueError):
    """Transport failure, distinct from a response we cannot parse."""


class Candidate(fnos.Record):
    """Persist encrypted. Expose only the administrator's review fields."""
    key: str = Field(repr=False)
    label: str
    provider: str
    reason: str
    verdict: Literal["exact", "review", "invalid"]
    url: str = Field(repr=False)
    code: str = Field(repr=False)
    files: list[str] = Field(repr=False)
    expires_at: int | None = None
    source: str = ""
    recommendation: str = ""
    manual_only: bool = False
    mapped: int | None = None
    qualities: list[quality.Quality] = Field(default_factory=list)


_VIDEO = {".mp4", ".mkv", ".avi", ".mov", ".m4v", ".ts", ".m2ts", ".webm", ".wmv", ".flv"}
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d|[xX×]\d)")
_EXPIRED = re.compile(r"已失效|已过期|取消分享|分享已取消|链接失效|\bexpired\b", re.I)
_PRIVATE = re.compile(
    r"https?://\S+|(?:提取码|访问码|接收码|密码|pass(?:word|code)|pwd|token|cookie|bearer)\s*[:：=]?\s*\S+",
    re.I,
)


def _display(text: str, code: str) -> str:
    text = _PRIVATE.sub("", text)
    if code:
        text = text.replace(code, "")
    return " ".join("".join(char if char.isprintable() else " " for char in text).split())


def _evaluate(card: Card, label: str, files: list[str], *, matches: list[str]) -> tuple[Literal["invalid", "review"], str]:
    """An index's file names alone never prove ownership or availability."""
    title = catalog._text(card.title)

    def named(value: str) -> bool:
        # Chinese titles and episode numbers are often written without spaces.
        value = re.sub(r"(?i)(?=S\d+E\d+|第\s*\d+\s*[季集])", " ", value)
        return bool(title and f" {title} " in f" {catalog._text(value)} ")

    def conflict(value: str) -> bool:
        years = set(_YEAR.findall(value.replace(card.title, "")))
        return bool(card.year and years - {card.year})

    def wrong_episode(value: str) -> bool:
        markers = catalog.EPISODE.findall(value) + catalog.CHINESE_EPISODE.findall(value)
        if card.kind == "movie":
            return bool(markers or re.search(r"第\s*\d+\s*集", value))
        return bool(card.season is not None and markers and
                    (card.season, card.episode) not in {(int(s), int(e)) for s, e in markers})

    if _EXPIRED.search(label):
        return "invalid", "分享已失效"
    if catalog.EXTRA.search(label.replace(card.title, "")):
        return "invalid", "预告或花絮不能作为正片"
    if conflict(label) or wrong_episode(label):
        return "invalid", "年份或季集与目标冲突"
    if not named(label) and not any(named(path) for path in files):
        return "invalid", "没有找到对应片名"
    if not files:
        return "review", "未提供文件清单，请核对分享是否有效及文件内容"
    videos = [path for path in files if PurePosixPath(path).suffix.lower() in _VIDEO
              and not catalog.EXTRA.search(path) and named(path)
              and not conflict(path) and not wrong_episode(path)]
    if not videos:
        return "invalid", "清单中没有符合条件的视频"
    matches.extend(PurePosixPath(path).name for path in videos)
    if card.kind == "tv" and card.season is None:
        return "review", "整剧尚未指定季集，仅保留线索"
    if len(videos) > 1:
        return "review", "清单包含多个可能的文件，请核对版本和集数"
    if card.episode is not None and not (catalog.EPISODE.search(videos[0]) or
                                         catalog.CHINESE_EPISODE.search(videos[0])):
        return "review", "清单未注明季集，需核对目标文件"
    if not card.year or card.year not in _YEAR.findall(label + " " + videos[0]):
        return "review", "缺少年份，请核对版本与分享有效性"
    return "review", "文件名符合目标，请核对分享有效性与实际文件"


def manual(card: Card, url: str, label: str, files: list[str], code: str = "") -> Candidate:
    """Normalize a single share without retaining tracking parameters or opening it."""
    for drive, (provider, _) in providers.DRIVES.items():
        link = providers.share_link(url, drive)
        if link:
            break
    else:
        raise ValueError("请提供支持的网盘 HTTPS 分享链接")
    query = parse_qs(link.query, max_num_fields=48)
    codes = {item for key in ("password", "pwd", "passcode", "receive_code") for item in query.get(key, [])}
    if code:
        codes.add(code)
    if len(codes) > 1 or any(not re.fullmatch(r"[A-Za-z0-9]{1,16}", item) for item in codes):
        raise ValueError("请核对分享提取码")
    code = next(iter(codes), "")
    if len(files) > 100 or any(not providers._text(path) or len(path) > 512 for path in files):
        raise ValueError("请提供最多 100 个文件名，每个不超过 512 字符")
    label = _display(label[:512], code)
    names = [_display(path.replace("\\", "/"), code) for path in files]
    matches = []
    verdict, reason = _evaluate(card, label, names, matches=matches)
    # A label is only a lead. A list of files overrides an exaggerated label,
    # and unrelated bonus features must never upgrade the target movie.
    grades = {quality.resolution(name.replace(card.title, "")) for name in (matches if names else [label])}
    share = link.path.rstrip("/")
    return Candidate(key=drive + ":" + share.split("/")[-1], label=providers._label(label) or "网盘分享", provider=provider,
                     reason=reason, verdict=verdict, url=f"https://{link.hostname}{share}", code=code, files=names,
                     qualities=[q for q in quality.LEVELS if q in grades])


def simulated(card: Card) -> Candidate:
    """Only a local fixture with an explicit target can be an automatic match."""
    episode = f" S{card.season:02d}E{card.episode:02d}" if card.season is not None else ""
    label = f"{card.title} {card.year}{episode}".strip()
    complete = bool(card.year and (card.kind == "movie" or episode))
    return Candidate(key=f"simulation:{card.id}:{card.season}:{card.episode}", label=providers._label(label),
                     provider="模拟片源", reason="模拟文件已核对" if complete else "年份或季集不完整，仅保留线索",
                     verdict="exact" if complete else "review", url="", code="",
                     files=[label + ".mkv"] if complete else [])


def _expiry(row: dict) -> int | None:
    if (row.get("valid") is False or row.get("expired") is True or row.get("is_expired") is True
            or providers._text(row.get("status")).lower() in ("expired", "invalid", "deleted")):
        return 0
    expires = row.get("expires_at")
    if expires is None:
        return None
    try:
        if isinstance(expires, (int, float)) or str(expires).isdigit():
            seconds = int(expires)
            if seconds >= 10**12:
                seconds //= 1000
            return seconds if 0 < seconds < 253402300800 else 0
        value = datetime.fromisoformat(str(expires))
        return int(value.timestamp()) if value.tzinfo is not None else 0
    except (ValueError, TypeError, OverflowError):
        return 0


class Matches(list[Candidate]):
    """Carry explicit revocations across sources without retaining private rows."""
    def __init__(self):
        super().__init__()
        self.withdrawn: set[str] = set()
        self.uncertain: list[Candidate] = []


def _review_lead(card, item, alternate):
    """Only a hint. Never relax the matcher used for automatic transfers."""
    from . import fnos_extract as extract

    def possible(value):
        text = extract._tokens(value.replace(card.title, ""))
        years = set(_YEAR.findall(text))
        return not (catalog.EXTRA.search(text) or extract._BONUS.search(text)
                    or card.year and years - {card.year}
                    or any(n != card.season for n in extract._numbers(extract._SEASON, text))
                    or any(n != card.episode for n in extract._numbers(extract._EPISODE, text)))

    videos = [n for n in item.files if PurePosixPath(n).suffix.lower() in _VIDEO and possible(n)]
    if item.files and not videos or not possible(item.label) or _EXPIRED.search(item.label):
        return False
    if any(_evaluate(target, item.label, [], matches=[])[0] == "review"
           for target in (card, alternate) if target):
        return True
    # Some indexes only have a description. A title fragment, or matching
    # year with a plausible abbreviation, can justify an owner-only lookup.
    title = catalog._text(card.title).replace(" ", "")
    if len(title) < 2:
        return False
    for text in [item.label, *videos]:
        normalized = catalog._text(text)
        if title in normalized.replace(" ", ""):
            return True
        if card.year and card.year in _YEAR.findall(text):
            chars = set(re.findall(r"[\u3400-\u9fff]", normalized))
            if len(chars.intersection(title)) >= 2:
                return True
            if (quality.resolution(text) and re.fullmatch(r"[\u3400-\u9fff]{2,12}", title)
                    and any(len(w) == len(title) and re.fullmatch("[a-z]+", w)
                            and w not in {"web", "mkv", "avi", "uhd", "bluray", "remux", "hdr", "hdtv"}
                            for w in normalized.split())):
                return True
    return False


def _manifest(card, names, original, absolute):
    """Inspect the whole index manifest, but keep only a bounded per-target view.

    In particular, never equate the first 100 entries of a long season with
    its full contents. The drive is enumerated again before a write.
    """
    from . import fnos_series
    if any(not isinstance(n, str) or not n.strip() or len(n) > 512 for n in names):
        raise ValueError
    if len(names) > 100 and len(set(names)) == 1:
        # A repeated page of the very same entry is not a long series.
        raise ValueError
    if not card.episode:
        if len(names) <= 100:
            return names, None
        keys = [catalog._text(t) for t in (card.title, original) if t]
        relevant = [n for n in names if PurePosixPath(n).suffix.lower() in _VIDEO
                    and any(f" {k} " in f" {catalog._text(n)} " for k in keys) and not catalog.EXTRA.search(n)]
        return (relevant or names)[:100], None
    explicit, mapped, loose = [], [], []
    for name in names:
        if PurePosixPath(name).suffix.lower() not in _VIDEO:
            continue
        pairs = catalog.EPISODE.findall(name) + catalog.CHINESE_EPISODE.findall(name)
        if pairs:
            if (card.season, card.episode) in {tuple(map(int, p)) for p in pairs}:
                explicit.append(name)
        elif absolute and fnos_series.matches(card, name, absolute, original):
            mapped.append(name)
        elif not absolute or not fnos_series.possible(card, name, original):
            loose.append(name)
    if mapped and not explicit:
        return mapped[:100], absolute
    if len(names) <= 100 and not absolute:
        return names, None
    if names and not explicit and not loose:
        raise ValueError
    return (explicit + loose)[:100], None


def _collect(card: Card, groups: dict, token: str, *, original: str = "", absolute=None) -> Matches:
    from . import fnos_series
    results = Matches()
    # Only a server-side TMDB title can be used as a second exact title.
    # Keep the localized title for the query and never use aliases from an index.
    alternate = card.model_copy(update={"title": original}) if original and original != card.title else None
    for drive in providers.DRIVES:
        rows = groups.get(drive, [])
        if not isinstance(rows, list):
            continue
        unique: dict[str, Candidate] = {}
        for row in rows[:100]:
            if not isinstance(row, dict):
                continue
            url = providers._text(row.get("url"))
            link = providers.share_link(url, drive)
            if not link:
                continue
            if token and token in unquote(json.dumps(row, ensure_ascii=False)):
                continue
            key = drive + ":" + link.path.rstrip("/").split("/")[-1]
            expires = _expiry(row)
            note = providers._text(row.get("note"))
            if (expires is not None and expires <= time.time()) or _EXPIRED.search(note):
                results.withdrawn.add(key)
                unique.pop(key, None)
                continue
            if key in results.withdrawn:
                continue
            files = row.get("files", [])
            if not isinstance(files, list) or len(files) > 20000:
                continue
            names = [f.get("path") or f.get("name") if isinstance(f, dict) else f for f in files]
            try:
                names, mapped = _manifest(card, names, original, absolute)
                code = providers._text(row.get("password"))
                item = manual(card, url, note, names, code)
                if item.verdict == "invalid" and alternate:
                    item = manual(alternate, url, note, names, code)
            except ValueError:
                continue
            if mapped and not _EXPIRED.search(item.label):
                # An approved translation is still checked against the real drive manifest.
                label = _display(note[:512], code)
                from . import fnos_extract
                cleaned = label.replace(card.title, "")
                tokens = fnos_extract._tokens(cleaned)
                if (catalog.EXTRA.search(cleaned) or fnos_series.ambiguous(cleaned or " ") or
                        any(n != card.season for n in fnos_extract._numbers(fnos_extract._SEASON, tokens)) or
                        any(n not in (card.episode, mapped) for n in fnos_extract._numbers(fnos_extract._EPISODE, tokens)) or
                        set(_YEAR.findall(label.replace(card.title, ""))) - {card.year}):
                    continue
                grades = {quality.resolution(PurePosixPath(n).name) for n in item.files}
                item = item.model_copy(update={"verdict": "review", "mapped": mapped,
                    "reason": f"按已确认的连续编号匹配第 {mapped} 集，待核验分享。",
                    "qualities": [q for q in quality.LEVELS if q in grades]})
            if item.verdict == "invalid":
                if (sum(c.key.startswith(drive + ":") for c in results.uncertain) < 3
                        and (_review_lead(card, item, alternate) or
                             (card.episode and not absolute and not _EXPIRED.search(item.label)
                              and any(fnos_series.possible(card, n, original) for n in names)))):
                    results.uncertain.append(item.model_copy(update={
                        "verdict": "review", "manual_only": True, "expires_at": expires,
                        "files": [], "qualities": [], "reason": "名称线索不足，需人工核对。",
                    }))
                continue
            previous = unique.get(item.key)
            if previous:
                if previous.expires_at is not None:
                    expires = min(expires, previous.expires_at) if expires else previous.expires_at
                if (bool(item.files), bool(item.code)) <= (bool(previous.files), bool(previous.code)):
                    item = previous
            unique[item.key] = item.model_copy(update={"expires_at": expires})
        def priority(item):
            return (quality.rank(item.qualities[0] if item.qualities else None) if card.quality else 0,
                    not item.files)

        results.extend(sorted(unique.values(), key=priority)[:8])
    return results


class SeriesBatch:
    """Keep primary and fallback responses for one series, never filtered candidates."""
    def __init__(self):
        self._responses: dict[frozenset[str], tuple[float, dict]] = {}
        self.series = None
        self.until = 0

    def store(self, card, drives, groups):
        series = (card.id, card.title, card.year)
        if self.series != series:
            self._responses.clear()
            self.series = series
        self.until = time.monotonic() + 30
        self._responses[frozenset(drives)] = (self.until, groups)
        if len(self._responses) > 2:
            oldest = min(self._responses, key=lambda key: self._responses[key][0])
            del self._responses[oldest]

    def lookup(self, card, drives):
        if self.series == (card.id, card.title, card.year):
            response = self._responses.get(frozenset(drives))
            if response and time.monotonic() < response[0]:
                return response[1]
        return None


async def search(card: Card, url: str, token: str, *, batch: SeriesBatch | None = None,
                 plugin: str = "", drives: tuple[str, ...] | None = None, original: str = "", absolute=None) -> list[Candidate]:
    """Use the existing bounded, no-redirect client. Empty results differ from service failure."""
    base = providers._link(url.strip().rstrip("/"))
    if not base or base.query or base.fragment or "?" in url or "#" in url:
        raise ValueError("请填写 PanSou 服务地址，不要包含凭据或查询参数")
    try:
        address = ipaddress.ip_address(base.hostname)
    except ValueError:
        pass
    else:
        if address.is_link_local or address.is_multicast or address.is_unspecified:
            raise ValueError("请检查 PanSou 服务地址")
    token = token.strip()
    if token and (not token.isascii() or not token.isprintable() or len(token) > 4096):
        raise ValueError("请核对 PanSou 令牌")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if drives is None:
        drives = tuple(providers.DRIVES)
    if (not drives or any(not isinstance(key, str) or key not in providers.DRIVES for key in drives)
            or len(set(drives)) != len(drives)):
        raise ValueError("请核对搜索网盘类型")
    query = {"kw": card.title, "res": "merge", "cloud_types": list(drives)}
    if plugin:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", plugin):
            raise ValueError("请核对插件名")
        query.update(src="plugin", plugins=[plugin])
        batch = None  # A result from the combined index cannot certify a specific plugin.
    try:
        if batch and (cached := batch.lookup(card, drives)) is not None:
            return _collect(card, cached, token, original=original, absolute=absolute)
        endpoint = providers._endpoint(base.geturl() + "/api/search")
        bundled = url == BUNDLED_URL == os.getenv("FNOS_BUNDLED_PANSOU_URL") and not token
        async with asyncio.timeout(BUNDLED_SECONDS if bundled else 7), providers._client() as client:
            if bundled:
                # Only this short-lived client changes, keeping the 2 s connect deadline.
                client.timeout = providers.httpx.Timeout(BUNDLED_SECONDS, connect=2)
            payload = await providers._json(client, "POST", endpoint, headers=headers, json=query)
        data = payload.get("data", payload)
        if payload.get("code", 0) not in (0, 200) or not isinstance(data, dict):
            raise ValueError
        groups = data.get("merged_by_type", {} if data.get("total") == 0 else None)
        if not isinstance(groups, dict):
            raise ValueError
        # Some indexes ignore cloud_types. Discovery needs all revocations before grouping offers.
        results = _collect(card, groups, token, original=original, absolute=absolute)
        if batch:
            batch.store(card, drives, groups)
        return results
    except (TimeoutError, providers.httpx.TimeoutException):
        raise TimeoutError("PanSou 搜索超时") from None
    except (OSError, providers.httpx.TransportError):
        raise SearchUnavailable("暂时无法连接 PanSou") from None
    except providers._FAILURES:
        raise ValueError("PanSou 搜索失败，请检查服务与授权") from None
