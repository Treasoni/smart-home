"""Read-only film and episode identification over a scoped media-library snapshot.

This is an internal contract, not a claim about any particular fnOS wire format.
An adapter must establish visibility and completeness independently of search hits.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Kind = Literal["movie", "tv"]
MediaId = Annotated[int, Field(gt=0, le=2_147_483_647)]
Title = Annotated[str, Field(min_length=1, max_length=300, pattern=r"^[^\x00-\x1f\x7f]+$")]
Year = Annotated[str, Field(pattern=r"^[0-9]{4}$")]
Season = Annotated[int, Field(ge=0, le=9999)]
EpisodeNumber = Annotated[int, Field(gt=0, le=99999)]
# Only locally constructed relative paths may leave the adapter.
Guid = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True, frozen=True)


class Identity(Record):
    kind: Kind
    tmdb_id: MediaId
    title: Title
    year: Year


class Series(Identity):
    """A wall card represents a series, not an arbitrary first episode."""
    kind: Literal["tv"]


class Target(Identity):
    season: Season | None = None
    episode: EpisodeNumber | None = None

    @model_validator(mode="after")
    def consistent_episode(self) -> Self:
        if self.kind == "tv":
            if self.season is None or self.episode is None:
                raise ValueError("请指定季号和集号")
        elif self.season is not None or self.episode is not None:
            raise ValueError("电影不能指定季集")
        return self


class Episode(Record):
    guid: Guid
    season: Season
    episode: EpisodeNumber
    readable: bool


class Item(Record):
    guid: Guid
    kind: Kind
    tmdb_id: MediaId | None
    title: Title
    year: Year | None
    readable: bool
    episodes: tuple[Episode, ...] = ()
    episodes_complete: bool = False

    @model_validator(mode="after")
    def consistent_item(self) -> Self:
        if self.kind == "movie" and (self.episodes or self.episodes_complete):
            raise ValueError("电影条目不应包含剧集")
        return self


class Snapshot(Record):
    """One selected library. Unknown scope, partial pages and outages fail closed."""
    library_id: Guid
    visible: bool
    complete: bool
    items: tuple[Item, ...]
    detail_supported: bool = False


class Availability(Record):
    status: Literal["present", "missing", "unverified"]
    reason: str
    entry: Literal["detail", "home", "none"] = "none"
    home_path: Literal["/v/"] = "/v/"
    detail_path: str | None = None


def unknown(reason: str) -> Availability:
    return Availability(status="unverified", reason=reason)


def _title(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def _match(item: Item, target: Target | Series) -> Episode | Item | Availability:
    if not item.readable:
        return unknown("条目暂不可读，请检查媒体权限")
    if item.year is not None and item.year != target.year:
        return unknown("影片编号与年份不一致，待核对")
    if target.kind == "movie":
        return item
    if not item.episodes_complete:
        return unknown("季集列表未读取完整，暂不判断缺集")
    if isinstance(target, Series):
        if not item.episodes or not all(row.readable for row in item.episodes):
            return unknown("没有可核对的完整季集列表")
        if len({(row.season, row.episode) for row in item.episodes}) != len(item.episodes):
            return unknown("存在重复季集，待核对")
        return item
    matches = [row for row in item.episodes
               if (row.season, row.episode) == (target.season, target.episode)]
    if not matches:
        return Availability(status="missing", reason="片库中没有这一季的指定集")
    if len(matches) != 1 or not matches[0].readable:
        return unknown("该集存在多个版本或暂不可读，待核对")
    return matches[0]


def lookup(snapshot: Snapshot, target: Target | Series) -> Availability:
    if not snapshot.visible:
        return unknown("当前账号没有此片库的查看权限")
    if not snapshot.complete:
        return unknown("片库尚未同步完整，暂不判断是否缺片")
    entries = [row for row in snapshot.items if row.kind == target.kind]
    matches = [row for row in entries if row.tmdb_id == target.tmdb_id]
    if len(matches) > 1:
        return unknown("同一编号匹配多个条目，待核对")
    match = (_match(matches[0], target) if matches else
             Availability(status="missing", reason="已核对当前片库，未找到对应影片"))
    if isinstance(match, Availability):
        # A season can be split between a tagged series and a second untagged folder.
        if match.status == "missing" and any(
            row.tmdb_id != target.tmdb_id and _title(row.title) == _title(target.title)
            and (row.tmdb_id is None or row.year in (None, target.year)) for row in entries
        ):
            return unknown("存在无法确认身份的同名条目")
        return match
    # A detail address must identify just one title or episode in the selected library.
    identifiers = [match.guid]
    if isinstance(target, Series) and isinstance(match, Item):
        identifiers.extend(row.guid for row in match.episodes)
    linked = (row for item in snapshot.items for row in (item, *item.episodes))
    required = set(identifiers)
    if len(required) != len(identifiers) or sum(row.guid in required for row in linked) != len(required):
        return unknown("片库条目标识重复，无法确定详情入口")
    if not snapshot.detail_supported:
        return Availability(status="present", reason="已核对入库，详情入口不可用，请从首页进入", entry="home")
    segment = "tv" if isinstance(target, Series) else "tv/episode" if target.kind == "tv" else "movie"
    return Availability(status="present", reason="影片编号和季集已核对" if target.kind == "tv" else "影片编号已核对",
                        entry="detail", detail_path=f"/v/{segment}/{match.guid}")
