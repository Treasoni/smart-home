"""A single, version-bound HA control socket. Never enqueue or replay writes."""

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import Context

from pydantic import PrivateAttr

from . import ha_client as ha
from .ha_client import Entity, HAError, Snapshot

_EVENTS = ("state_changed", "device_registry_updated", "entity_registry_updated")
_UNCERTAIN = "无法核对灯具，请刷新设备。"
Authorize = Callable[[Snapshot], Awaitable[None]]


class _Report(Snapshot):
    _receipt: tuple[str, str] | None = PrivateAttr(default=None)


class _Session:
    def __init__(self, url: str, token: str):
        self.stream = ha.CommandStream(self.event)
        # A long-lived reader must not retain the first HTTP request's context.
        self.reader = asyncio.create_task(self.stream.run(url, token), context=Context())
        self.load_lock = asyncio.Lock()
        self.subscriptions: dict[int, str] = {}
        self.valid = False
        self.generation = 0
        self.lights: dict[str, Entity] = {}
        self.entries: dict[str, str] = {}
        self.dirty: set[str] = set()
        self.loading: set[str] | None = None
        self.waiting: dict[str, asyncio.Event] = {}
        self.reports: dict[str, tuple[str, str]] = {}
        self.saved: dict[str, tuple[str, str]] = {}

    async def close(self) -> None:
        self.valid = False
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        self.stream.ready.set()

    def event(self, number: int, event: dict) -> None:
        kind = self.subscriptions.get(number)
        if not kind or event.get("event_type") != kind:
            raise HAError("error", _UNCERTAIN)
        if kind != "state_changed":
            self.generation += 1
            self.valid = False
            return
        data = event.get("data")
        key = data.get("entity_id") if isinstance(data, dict) else None
        if not isinstance(key, str):
            raise HAError("error", _UNCERTAIN)
        if not ha._light_id(key):
            return
        if not self.valid:
            # get_states may already have returned while registries are still
            # loading. Re-read this lamp on use, without invalidating others.
            if self.loading is not None:
                self.loading.add(key)
            return
        if key not in self.lights:
            return
        self.dirty.add(key)
        if key not in self.waiting:
            return
        self.reports.pop(key, None)
        if receipt := ha.lamp_receipt(key, event):
            self.reports[key] = receipt
        self.waiting[key].set()

    async def inventory(self, token: str) -> None:
        async with self.load_lock:
            await self.stream.ready.wait()
            for event in _EVENTS:
                if event not in self.subscriptions.values():
                    # An interrupted subscription may still be active upstream.
                    # Retire that socket instead of guessing which IDs are live.
                    self.subscriptions[self.stream.number + 1] = event
                    try:
                        await ha._command(self.stream, 0, "subscribe_events", event_type=event)
                    except BaseException:
                        await self.close()
                        raise
            if self.valid:
                return
            generation = self.generation
            entries = {}
            changed: set[str] = set()
            self.loading = changed
            try:
                snapshot = await ha._sync(self.stream, token, self.stream.version, entry_ids=entries)
            finally:
                self.loading = None
            if generation != self.generation:
                raise HAError("error", _UNCERTAIN)
            self.lights = {item.entity_id: item for item in snapshot.entities if item.can_control}
            self.entries = entries
            self.dirty = changed.intersection(self.lights)
            self.saved.clear()
            self.valid = True

    def check(self, key: str, target: Entity, *, before_send: bool = False) -> None:
        if (not self.valid or self.lights.get(key) is not target or self.reader.done()
                or (before_send and key in self.dirty)):
            raise HAError("not_sent" if before_send else "error", _UNCERTAIN)

    async def read_state(self, key: str, target: Entity) -> None:
        # HA get_states has no per-entity filter. This exception path reads
        # states only, and never writes back other rooms or raw attributes.
        self.dirty.discard(key)
        try:
            rows = await ha._read(self.stream, 0, "get_states", "entity_id")
            self.check(key, target)
            state = ha.lamp_value(rows.get(key), key)
            if not state or key in self.dirty:
                self.valid = False
                raise HAError("error", _UNCERTAIN)
            target.state = state
        except BaseException:
            self.dirty.add(key)
            raise

    async def operate(self, token: str, key: str, state: str, authorize: Authorize) -> Snapshot:
        # A previously unavailable light may have returned since the last load.
        if key not in self.lights:
            self.valid = False
        await self.inventory(token)
        target = self.lights.get(key)
        if target is None or key not in self.entries:
            raise HAError("error", _UNCERTAIN)
        # A cached value alone cannot confirm a no-op.
        if key in self.dirty or target.state == state:
            await self.read_state(key, target)
        # This targeted read also places a barrier behind earlier events on
        # this socket. Never rely on an entity name alone, even on a hot cache.
        entry = await ha._command(self.stream, 0, "config/entity_registry/get", entity_id=key)
        if (not isinstance(entry, dict) or entry.get("entity_id") != key
                or entry.get("id") != self.entries.get(key) or entry.get("device_id") != target.device_id
                or entry.get("disabled_by") or entry.get("platform") == "group"):
            self.valid = False
            await self.inventory(token)
            raise HAError("error", _UNCERTAIN)
        current = _Report(version=self.stream.version, devices=[], entities=[target])
        await authorize(current)
        self.check(key, target, before_send=True)
        if target.state == state:
            return current

        changed = self.waiting[key] = asyncio.Event()
        # A failed or interrupted call leaves this lamp requiring a new read.
        self.dirty.add(key)
        try:
            result = await ha._command(
                self.stream, 0, "call_service", domain="light", service="turn_" + state,
                target={"entity_id": key},
            )
            context = ha.context_id(result)
            if context and not changed.is_set():
                # Integrations may report the new state after accepting the service.
                try:
                    await asyncio.wait_for(changed.wait(), timeout=0.12)
                except TimeoutError:
                    pass
            self.check(key, target)
            if context and self.reports.get(key) == (context, state):
                target.state = state
                current._receipt = (context, state)
                self.dirty.discard(key)
            else:
                await self.read_state(key, target)
            return current
        finally:
            self.waiting.pop(key, None)
            self.reports.pop(key, None)


class LightChannel:
    """One instance per API lifespan, with a monotonic configuration fence."""

    def __init__(self):
        self.version = 0
        self.session: _Session | None = None
        self.unsupported = False

    async def close(self) -> None:
        old, self.session = self.session, None
        if old:
            await old.close()

    async def retire(self, version: int) -> None:
        if version >= self.version:
            self.version = version + 1
            self.unsupported = False
            await self.close()

    def saved(self, version: int, key: str, result: Snapshot) -> None:
        if (version == self.version and self.session and isinstance(result, _Report)
                and result._receipt and self.session.lights.get(key) is result.entities[0]):
            self.session.saved[key] = result._receipt

    def already_saved(self, version: int, key: str, receipt: tuple[str, str] | None) -> bool:
        return bool(receipt and version == self.version and self.session and self.session.valid
                    and self.session.saved.get(key) == receipt)

    async def control(
        self, url: str, token: str, version: int, key: str, state: str, authorize: Authorize,
    ) -> Snapshot | None:
        if version > self.version:
            await self.retire(version - 1)
        if version != self.version:
            raise HAError("error", _UNCERTAIN)
        if self.unsupported:
            return None
        if not self.session or self.session.reader.done():
            self.session = _Session(url, token)
        session = self.session
        try:
            async with asyncio.timeout(ha._TIMEOUT_SECONDS):
                return await session.operate(token, key, state, authorize)
        except TimeoutError:
            raise HAError("unconfirmed", _UNCERTAIN) from None
        except HAError as error:
            if error.code != "unsupported" or self.session is not session:
                raise
            self.unsupported = True
            await self.close()
            return None
