"""Map wall IDs to the selected simulated library. No file paths or live services."""
from typing import Literal, Self

from pydantic import Field, model_validator

from . import fnos, setup_fnos
from .fnos_quality import Quality

LIBRARIES = (
    {"id": "family", "name": "家庭片库", "description": "《潮汐邮局》和《回声航线》，可体验电影和分季选集。"},
    {"id": "animation", "name": "动画片库", "description": "《夏日慢车》，可检查切换片库后的可见范围。"},
)
# Local artworks use an entirely separate namespace from real movie-101, tv-201, etc.
EXAMPLES = {
    "sample-tide": ("movie", 101), "sample-orbit": ("tv", 201), "sample-autumn": ("movie", 103),
    "sample-rain": ("tv", 202), "sample-road": ("movie", 104), "sample-bamboo": ("tv", 203),
    "sample-summer": ("movie", 105),
}
SAMPLE_TITLES = {
    "sample-tide": ("潮汐邮局", "2026"), "sample-orbit": ("回声航线", "2026"),
    "sample-autumn": ("第七个秋天", "2025"), "sample-rain": ("夜雨过站", "2026"),
    "sample-road": ("落日公路", "2025"), "sample-bamboo": ("竹间客", "2026"),
    "sample-summer": ("夏日慢车", "2025"),
}


class Selection(fnos.Record):
    library_id: Literal["family", "animation"]
    scenario: setup_fnos.Scenario
    imported: bool


class Card(fnos.Record):
    id: str = Field(pattern=r"^(?:(?:movie|tv)-[1-9][0-9]{0,9}|sample-[a-z]{1,18})$")
    kind: fnos.Kind
    title: fnos.Title
    year: str = Field(pattern=r"^(?:[0-9]{4})?$")
    season: fnos.Season | None = None
    episode: fnos.EpisodeNumber | None = None
    quality: Quality | None = None

    @property
    def number(self) -> int:
        return EXAMPLES[self.id][1] if self.id in EXAMPLES else int(self.id.split("-")[1])

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.id.startswith("sample-"):
            if self.id not in EXAMPLES or EXAMPLES[self.id][0] != self.kind:
                raise ValueError("无效的示例条目")
        elif not self.id.startswith(self.kind + "-") or int(self.id.split("-")[1]) > 2_147_483_647:
            raise ValueError("影片类型或编号错误")
        if (self.season is None) != (self.episode is None) or self.kind == "movie" and self.season is not None:
            raise ValueError("剧集需同时指定季号和集号")
        return self


class Batch(fnos.Record):
    targets: list[Card] = Field(min_length=1, max_length=40)


def _items(selection: Selection, examples: bool) -> tuple[fnos.Item, ...]:
    if selection.library_id == "animation":
        if examples:
            return (fnos.Item(guid="summer", kind="movie", title="夏日慢车", tmdb_id=105, year="2025", readable=True),)
        return (fnos.Item(guid="spirited", kind="movie", title="千与千寻", tmdb_id=129, year="2001", readable=True),)
    if examples:
        return setup_fnos.sample(selection.scenario, selection.imported).items
    # Fixed test records let a user verify the live TMDB search flow without a NAS.
    return (
        fnos.Item(guid="inception", kind="movie", title="盗梦空间", tmdb_id=27205, year="2010", readable=True),
        fnos.Item(guid="breaking-bad", kind="tv", title="绝命毒师", tmdb_id=1396, year="2008", readable=True,
                  episodes_complete=True, episodes=tuple(
                      fnos.Episode(guid=f"bb-s1-e{number}", season=1, episode=number, readable=True)
                      for number in range(1, 8)
                  )),
    )


def _result(match: fnos.Availability, episodes: tuple[fnos.Episode, ...] = ()) -> dict:
    # Do not expose library paths, private IDs or unverified deep links to the family listener.
    return {"status": match.status, "entry": match.entry, "reason": match.reason,
            "episodes": [{"season": row.season, "episode": row.episode} for row in episodes]}


def _with_imports(selection: Selection, examples: bool, imports: tuple[Card, ...]) -> tuple[fnos.Item, ...]:
    """The simulated index can lag behind a receipt. Never count a receipt as a lookup hit."""
    rows = list(_items(selection, examples))
    for card in imports:
        if (card.id in EXAMPLES) != examples:
            continue
        index = next((i for i, row in enumerate(rows)
                      if row.kind == card.kind and row.tmdb_id == card.number), None)
        if index is None:
            index = len(rows)
            rows.append(fnos.Item(guid="demo-" + card.id, kind=card.kind, tmdb_id=card.number, title=card.title,
                                  year=card.year, readable=True, episodes_complete=card.kind == "tv"))
        item = rows[index]
        if card.season is not None and card.episode is not None and not any(
            (ep.season, ep.episode) == (card.season, card.episode) for ep in item.episodes
        ):
            ep = fnos.Episode(guid=f"demo-{card.id}-{card.season}-{card.episode}",
                              season=card.season, episode=card.episode, readable=True)
            episodes = tuple(sorted((*item.episodes, ep), key=lambda e: (e.season, e.episode)))
            rows[index] = item.model_copy(update={"episodes": episodes})
    return tuple(rows)


def availability(selection: Selection | None, body: Batch, imports: tuple[Card, ...] = ()) -> dict:
    snapshots: dict[bool, fnos.Snapshot] = {}

    def check(card: Card) -> dict:
        if selection is None:
            return _result(fnos.unknown("管理员尚未选择共享片库"))
        if selection.scenario in setup_fnos.FAILURES:
            return _result(fnos.unknown(setup_fnos.FAILURES[selection.scenario]))
        if not card.year:
            return _result(fnos.unknown("缺少年份，暂时无法确认影片"))
        example = card.id in EXAMPLES
        if example not in snapshots:
            snapshots[example] = fnos.Snapshot(
                library_id=selection.library_id, visible=selection.scenario != "forbidden",
                complete=selection.scenario != "incomplete", detail_supported=selection.scenario != "no_deeplink",
                items=_with_imports(selection, example, imports),
            )
        snapshot = snapshots[example]
        number = card.number
        if card.kind == "tv" and card.season is None:
            series = fnos.Series(kind="tv", tmdb_id=number, title=card.title, year=card.year)
            result = fnos.lookup(snapshot, series)
            if result.status == "present":
                item = next(row for row in snapshot.items if row.kind == "tv" and row.tmdb_id == number)
                return _result(result, item.episodes)
            return _result(result)
        target = fnos.Target(kind=card.kind, tmdb_id=number, title=card.title, year=card.year,
                             season=card.season, episode=card.episode)
        return _result(fnos.lookup(snapshot, target))

    return {"mode": "simulation", "configured": selection is not None, "results": [check(card) for card in body.targets]}
