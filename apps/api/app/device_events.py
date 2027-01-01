"""Same-origin SSE. Sessions share wakeups and get separate room projections."""

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from .devices import RoomIds, RoomInventory, visible_inventories
from .rooms import Room, SharedRoom, visible_rooms
from .security import authorized

router = APIRouter(prefix="/api", tags=["room devices"])
HEARTBEAT_SECONDS = 8


class DeviceEvents:
    """A coalescing signal. A stalled subscriber never accumulates a queue."""

    def __init__(self):
        self.changed = asyncio.Event()

    def notify(self) -> None:
        previous, self.changed = self.changed, asyncio.Event()
        previous.set()


@dataclass
class Projection:
    catalog: list[Room | SharedRoom]
    rooms: dict[str, RoomInventory]


def _project(request: Request, requested: set[str]) -> Projection:
    # Session, grants, bindings and devices are read in one transaction.
    # Never hold a DB connection while waiting for network I/O.
    with authorized(request) as (db, actor):
        catalog = visible_rooms(db, actor.id)
        return Projection(catalog, visible_inventories(db, catalog, requested))


def _frame(previous: Projection | None, current: Projection, version: int) -> str | None:
    old = previous.rooms if previous else {}
    rooms = {}
    for key, room in current.rooms.items():
        prior = old.get(key)
        # last_sync is global. A private room's refresh must not signal activity
        # to a subscriber whose own visible devices have not changed.
        if (not prior or prior.access != room.access or prior.stale != room.stale
                or prior.temperature_source != room.temperature_source or prior.devices != room.devices):
            rooms[key] = room.model_dump()
    removed = sorted(old.keys() - current.rooms.keys())
    access_changed = previous is not None and previous.catalog != current.catalog
    if previous and not (rooms or removed or access_changed):
        return None
    # Use a sequence local to this stream, never the household revision.
    payload = {"type": "snapshot" if previous is None else "update", "version": version,
               "rooms": rooms, "removed": removed, "accessChanged": access_changed}
    return "data: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n\n"


async def _events(request: Request, requested: set[str]) -> AsyncIterator[str]:
    bus: DeviceEvents = request.app.state.device_events
    loop = asyncio.get_running_loop()
    deadline = loop.time() + HEARTBEAT_SECONDS
    previous = None
    version = 0
    while True:
        wake = bus.changed
        try:
            current = await asyncio.to_thread(_project, request, requested)
        except HTTPException:
            yield "event: expired\ndata: {}\n\n"
            return
        except sqlite3.Error:
            return  # Fail closed. A new connection always starts with a fresh snapshot.
        if wake.is_set():
            # A write (possibly revocation) completed during this read.
            continue
        frame = _frame(previous, current, version + 1)
        previous = current
        if frame:
            version += 1
            deadline = loop.time() + HEARTBEAT_SECONDS
            yield frame
        elif loop.time() >= deadline:
            deadline = loop.time() + HEARTBEAT_SECONDS
            yield "event: heartbeat\ndata: {}\n\n"
        try:
            async with asyncio.timeout_at(deadline):
                await wake.wait()
        except TimeoutError:
            pass  # Recheck session expiration and HA freshness even on idle streams.


@router.get("/device-events")
async def stream(request: Request, room_id: RoomIds):
    headers = request.headers
    if (headers.getlist("sec-fetch-site") not in ([], ["none"], ["same-origin"])
            or headers.getlist("origin") not in ([], [f"{request.url.scheme}://{headers['host']}"])):
        raise HTTPException(403, "请求来源无效")

    # Return HTTP 401 before committing streaming response headers.
    def authenticate():
        with authorized(request):
            pass

    await asyncio.to_thread(authenticate)
    return StreamingResponse(
        _events(request, set(room_id)), media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )
