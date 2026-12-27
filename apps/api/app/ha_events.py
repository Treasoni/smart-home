"""One HA listener per local instance. Events only invalidate a filtered cache."""

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path

from . import ha, ha_client, ha_store
from .database import connect
from .ha_lights import LightChannel

CHECK_SECONDS = 1.0
RETRY_SECONDS = 10.0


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
        if ha_store.binding_key(item) in bindings
    )
    return Targets(config["revision"], config["config_version"], config["url"],
                   config["encrypted_token"], bindings, entities)


async def _watch(path: Path, targets: Targets, channel: LightChannel | None = None) -> None:
    token = await asyncio.to_thread(ha_store.decrypt, path, targets.url, targets.encrypted)
    changes: dict[str, tuple[str, str] | None] = {}

    async def changed(entity_id: str, receipt: tuple[str, str] | None = None) -> None:
        # Empty ID marks a new subscription. Catch up on changes during reconnect.
        if not entity_id or entity_id in targets.entities:
            changes[entity_id] = receipt

    stream = asyncio.create_task(ha_client.watch_states(targets.url, token, changed))
    try:
        while True:
            done, _ = await asyncio.wait({stream}, timeout=CHECK_SECONDS)
            if done:
                await stream
                return
            current = await asyncio.to_thread(_targets, path, targets)
            if not current or current.version != targets.version:
                return
            if current.bindings != targets.bindings:
                changes[""] = None
            targets = current
            # Skip only an exact, already committed control report. Reconnects,
            # external changes and unconfirmed writes still require a refresh.
            refresh = any(not channel or not channel.already_saved(targets.version, key, receipt)
                          for key, receipt in changes.items())
            changes.clear()
            if refresh:
                await ha._refresh(path)
    except ha_client.HAError as error:
        if error.code not in {"auth_failed", "offline"}:
            raise
        await asyncio.to_thread(_mark_disconnected, path, targets, error)
    finally:
        stream.cancel()
        await asyncio.gather(stream, return_exceptions=True)


def _mark_disconnected(path: Path, targets: Targets, error: ha_client.HAError) -> None:
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        current = ha_store.config(db)
        if current["config_version"] == targets.version and current["revision"] == targets.revision:
            ha_store.failed(db, error)


async def listen(path: Path, channel: LightChannel) -> None:
    while True:
        try:
            targets = await asyncio.to_thread(_targets, path)
            if targets:
                await _watch(path, targets, channel)
        except Exception:
            # The regular 60 second sync is independent of event subscription.
            logging.getLogger(__name__).warning("设备事件订阅中断，将稍后重新连接。")
            await asyncio.sleep(RETRY_SECONDS)
        else:
            await asyncio.sleep(CHECK_SECONDS)
