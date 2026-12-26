"""Admin-only diagnostic. The example library never reads settings or contacts a NAS."""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import Field

from . import fnos, setup

router = APIRouter(prefix="/api/admin/fnos", dependencies=[Depends(setup._guard)], include_in_schema=False)


Scenario = Literal["normal", "offline", "forbidden", "incompatible", "incomplete", "ambiguous", "no_deeplink"]
FAILURES = {
    "offline": "模拟片库离线，恢复连接后再核对",
    "incompatible": "模拟版本的片库信息无法解析，需要检查兼容性",
}


class Probe(fnos.Record):
    scenario: Scenario
    imported: bool = False
    targets: list[fnos.Target] = Field(min_length=1, max_length=32)


class Report(fnos.Record):
    mode: Literal["simulation"] = "simulation"
    results: list[fnos.Availability]


def sample(scenario: Scenario, imported: bool) -> fnos.Snapshot:
    # New snapshots per request keep the two admin tabs and browser sessions independent.
    films = (
        fnos.Item(guid="tide-2026", kind="movie", title="潮汐邮局", tmdb_id=101, year="2026", readable=True),
        fnos.Item(guid="orbit", kind="tv", title="回声航线", tmdb_id=201, year="2026", readable=True,
                  episodes_complete=True, episodes=tuple(
                      fnos.Episode(guid=f"orbit-s{season}-e{number}", season=season, episode=number, readable=True)
                      for season in (1, 2)
                      for number in range(1, 14 if season == 1 or imported else 13)
                  )),
    )
    if scenario == "ambiguous":
        # A second same-name folder has no TMDB mapping. Its identity is not established.
        films += (fnos.Item(guid="orbit-unknown", kind="tv", title="回声航线", tmdb_id=None,
                            year="2026", readable=True),)
    return fnos.Snapshot(library_id="example", visible=scenario != "forbidden",
                         complete=scenario != "incomplete", items=films,
                         detail_supported=scenario != "no_deeplink")


@router.post("/probe")
async def probe(body: Probe) -> Report:
    if body.scenario in FAILURES:
        return Report(results=[fnos.unknown(FAILURES[body.scenario]) for _ in body.targets])
    snapshot = sample(body.scenario, body.imported)
    return Report(results=[fnos.lookup(snapshot, target) for target in body.targets])
