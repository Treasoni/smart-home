"""One HA listener per local instance. Events only invalidate a filtered cache."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import ha, ha_client, ha_store
from .database import connect
from .ha_lights import LightChannel

CHECK_SECONDS = 0.25
BATCH_SECONDS = 0.035
RETRY_SECONDS = 0.5
MAX_RETRY_SECONDS = 8.0


@dataclass(frozen=True)
class Targets:
    revision: int
    version: int
    url: str
    encrypted: bytes
    bindings: frozenset[tuple[str, str]]
    entities: frozenset[str]


def _targets(path: Path, previous: Targets | None = None) -> Targets | None:
    with connect(path) as db:
        db.execute("BEGIN")
        config = ha_store.config(db)
        if config["status"] != "connected":
            return None
        bindings = frozenset((row[0], row[1]) for row in db.execute("SELECT kind, target_id FROM room_bindings"))
        if not bindings:
            return None
        if previous and previous.revision == config["revision"] and previous.bindings == bindings:
            return previous
        snapshot = ha_store.read(db)
    entities = frozenset(
        item.entity_id for item in snapshot.entities
        if any(key in bindings for key in ha_store.binding_keys(item))
    )
    return Targets(config["revision"], config["config_version"], config["url"],
                   config["encrypted_token"], bindings, entities)


async def _watch(
    path: Path, targets: Targets, channel: LightChannel | None = None,
    notify: Callable[[], None] | None = None,
) -> None:
    token = await asyncio.to_thread(ha_store.decrypt, path, targets.url, targets.encrypted)
    loop = asyncio.get_running_loop()
    changes: dict[str, tuple[float, tuple[str, str] | None]] = {}
    wake = asyncio.Event()

    async def changed(entity_id: str, receipt: tuple[str, str] | None = None) -> None:
        # A new subscription uses an empty ID to request a catch-up snapshot.
        if entity_id and entity_id not in targets.entities:
            return
        if channel and channel.already_saved(targets.version, entity_id, receipt):
            return
        prior = changes.get(entity_id)
        if not prior or (channel and channel.already_saved(targets.version, entity_id, prior[1])):
            # A distinct command needs its own window to commit, even at the
            # boundary of a previous burst. Other devices keep their deadlines.
            changes[entity_id] = (loop.time() + BATCH_SECONDS, receipt)
        elif prior[1] != receipt:
            # A delayed duplicate must not cancel a different pending change.
            changes[entity_id] = (prior[0], None)
        wake.set()

    stream = asyncio.create_task(ha_client.watch_states(targets.url, token, changed))
    stream.add_done_callback(lambda _: wake.set())
    conflict_delay = BATCH_SECONDS
    try:
        while True:
            try:
                async with asyncio.timeout(CHECK_SECONDS):
                    await wake.wait()
            except TimeoutError:
                pass  # Recheck configuration even if the home is idle.
            if changes:
                await asyncio.sleep(max(0.0, min(due for due, _ in changes.values()) - loop.time()))
            if stream.done():
                await stream
                return
            current = await asyncio.to_thread(_targets, path, targets)
            if not current or current.version != targets.version:
                return
            if current.bindings != targets.bindings:
                changes[""] = (0, None)
            targets = current
            # A command may have committed during the coalescing window.
            refresh = False
            wake.clear()
            now = loop.time()
            for key, (due, receipt) in list(changes.items()):
                if due > now:
                    wake.set()
                    continue
                del changes[key]
                if not channel or not channel.already_saved(targets.version, key, receipt):
                    refresh = True
            if not refresh:
                continue
            # A full read covers the entire burst so far. Keep only events
            # arriving during the read queued for the following batch.
            changes.clear()
            wake.clear()
            # Events are invalidations only. A concurrent commit can discard
            # this entire read, including changes to unrelated bound entities.
            if await ha._refresh(path) is False:
                conflict_delay = min(conflict_delay * 2, 0.5)
                changes[""] = (loop.time() + conflict_delay, None)
                wake.set()
                continue
            conflict_delay = BATCH_SECONDS
            if notify:
                notify()
            # Refresh the revision fence for a disconnect immediately after sync.
            current = await asyncio.to_thread(_targets, path, targets)
            if not current or current.version != targets.version:
                return
            if current.bindings != targets.bindings:
                await changed("")
            targets = current
    except ha_client.HAError as error:
        if error.code not in {"auth_failed", "offline"}:
            raise
        if await asyncio.to_thread(_mark_disconnected, path, targets, error) and notify:
            notify()
    finally:
        stream.cancel()
        await asyncio.gather(stream, return_exceptions=True)


def _mark_disconnected(path: Path, targets: Targets, error: ha_client.HAError) -> bool:
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        current = ha_store.config(db)
        if current["config_version"] != targets.version or current["revision"] != targets.revision:
            return False
        ha_store.failed(db, error)
        return True


def _bound_status(path: Path) -> str | None:
    # No snapshot decoding while waiting for a binding or a hub to return.
    with connect(path) as db:
        row = db.execute(
            "SELECT status FROM ha_connection WHERE id = 1 AND EXISTS (SELECT 1 FROM room_bindings)"
        ).fetchone()
        return row[0] if row else None


async def listen(path: Path, channel: LightChannel, notify: Callable[[], None] | None = None) -> None:
    loop = asyncio.get_running_loop()
    retry = RETRY_SECONDS
    retry_at = 0.0
    while True:
        try:
            status = await asyncio.to_thread(_bound_status, path)
            if status == "offline":
                # A lost socket must not wait for the periodic 60 second sync.
                # Retry only reads, and never retry an authentication failure.
                if loop.time() >= retry_at:
                    if await ha._refresh(path) is not False and notify:
                        notify()
                    retry_at = loop.time() + retry
                    retry = min(retry * 2, MAX_RETRY_SECONDS)
            else:
                retry = RETRY_SECONDS
                if status == "connected":
                    targets = await asyncio.to_thread(_targets, path)
                    if targets:
                        await _watch(path, targets, channel, notify)
                retry_at = loop.time() + retry
        except Exception:
            logging.getLogger(__name__).warning("设备事件订阅中断，将稍后重新连接。")
            await asyncio.sleep(MAX_RETRY_SECONDS)
        else:
            await asyncio.sleep(CHECK_SECONDS)
