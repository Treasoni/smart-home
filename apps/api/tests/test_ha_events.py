"""Subscription invalidations and reconnects with real versioned SQLite writes."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app import ha_client, ha_events, ha_store
from app.database import connect, initialize
from app.ha_client import HAError
from app.ha_lights import LightChannel
from test_devices import SOURCE, credentials

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def snapshot(state):
    data = SOURCE.model_copy(deep=True)
    data.entities[0].state = state
    return data


@pytest.fixture
def bound(database, monkeypatch):
    initialize(database)
    auth = credentials()
    token = ha_store.encrypt(database, auth["url"], auth["token"])
    with connect(database) as db:
        ha_store.save(db, auth["url"], token, snapshot("off"), new_config=True)
        db.execute("INSERT INTO rooms (id,name,kind) VALUES ('room','客厅','living')")
        db.execute("INSERT INTO room_bindings VALUES ('binding','device','desk','灯','room')")
    monkeypatch.setattr(ha_events, "BATCH_SECONDS", 0.01)
    monkeypatch.setattr(ha_events, "CHECK_SECONDS", 30)  # No periodic tick can rescue a missed event.
    return database


def state(path):
    with connect(path) as db:
        data = ha_store.read(db)
        return data.status, data.entities[0].state


async def test_late_duplicate_cannot_mask_an_external_change(bound, monkeypatch):
    done = asyncio.Event()
    fetch = AsyncMock(return_value=snapshot("on"))
    channel = Mock()
    channel.already_saved.side_effect = lambda version, key, receipt: receipt == ("saved", "off")

    async def watch(url, token, changed):
        await changed("light.private")
        for _ in range(20):
            await changed("light.desk", ("external", "on"))
        await changed("light.desk", ("saved", "off"))
        # Out-of-order, untrusted payloads never become the stored state.
        await changed("light.desk", ("older", "off"))
        await done.wait()

    monkeypatch.setattr(ha_client, "watch_states", watch)
    monkeypatch.setattr(ha_client, "fetch_snapshot", fetch)
    await asyncio.wait_for(ha_events._watch(bound, ha_events._targets(bound), channel, done.set), 2)
    fetch.assert_awaited_once()
    assert state(bound) == ("connected", "on")


async def test_snapshot_discarded_by_concurrent_control_is_read_again(bound, monkeypatch):
    done = asyncio.Event()
    notifications = []

    async def watch(url, token, changed):
        await changed("sensor.power")
        await done.wait()

    async def fetch(url, token):
        data = snapshot("on")
        data.entities[1].state = "9"
        if probe.await_count == 1:
            # A control commits before this earlier snapshot can be stored.
            with connect(bound) as db:
                current = ha_store.read(db)
                current.entities[0].state = "on"
                ha_store.save_light(db, current)
            data.entities[0].state = "off"
        return data

    def notify():
        with connect(bound) as db:
            notifications.append([e.state for e in ha_store.read(db).entities[:2]])
        done.set()

    probe = AsyncMock(side_effect=fetch)
    monkeypatch.setattr(ha_client, "watch_states", watch)
    monkeypatch.setattr(ha_client, "fetch_snapshot", probe)
    await asyncio.wait_for(ha_events._watch(bound, ha_events._targets(bound), notify=notify), 2)
    assert probe.await_count == 2
    assert notifications == [["on", "9"]]


async def test_two_rapid_commands_get_independent_commit_windows(bound, monkeypatch):
    saved = None
    channel = Mock()
    channel.already_saved.side_effect = lambda version, key, receipt: receipt is not None and receipt == saved
    fetch = AsyncMock(return_value=snapshot("off"))
    monkeypatch.setattr(ha_events, "BATCH_SECONDS", 0.1)

    async def watch(url, token, changed):
        nonlocal saved
        await changed("light.desk", ("first", "on"))
        saved = ("first", "on")
        await asyncio.sleep(0.06)
        await changed("light.desk", ("second", "off"))
        await asyncio.sleep(0.06)  # First deadline has passed, second has not.
        saved = ("second", "off")
        await asyncio.sleep(0.08)

    monkeypatch.setattr(ha_client, "watch_states", watch)
    monkeypatch.setattr(ha_client, "fetch_snapshot", fetch)
    await asyncio.wait_for(ha_events._watch(bound, ha_events._targets(bound), channel), 2)
    fetch.assert_not_awaited()


async def test_event_arriving_during_snapshot_triggers_another_read(bound, monkeypatch):
    received = asyncio.Queue()
    reading = asyncio.Event()
    second_event = asyncio.Event()

    async def watch(url, token, changed):
        await changed("")  # Subscription catch-up.
        await reading.wait()
        await changed("light.desk", ("external", "on"))
        second_event.set()
        await received.get()
        await received.get()

    async def fetch(url, token):
        if probe.await_count == 1:
            reading.set()
            await second_event.wait()
            return snapshot("off")
        return snapshot("on")

    probe = AsyncMock(side_effect=fetch)
    monkeypatch.setattr(ha_client, "watch_states", watch)
    monkeypatch.setattr(ha_client, "fetch_snapshot", probe)
    await asyncio.wait_for(ha_events._watch(
        bound, ha_events._targets(bound), notify=lambda: received.put_nowait(True),
    ), 2)
    assert probe.await_count == 2
    assert state(bound) == ("connected", "on")


async def test_reconnect_is_read_only_and_catches_up_after_subscription(bound, monkeypatch):
    monkeypatch.setattr(ha_events, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(ha_events, "RETRY_SECONDS", 0.02)
    notifications = asyncio.Queue()
    first = asyncio.Event()
    write = AsyncMock()
    fetch = AsyncMock(side_effect=[
        snapshot("off"), HAError("offline", "断线"), snapshot("off"), snapshot("on"),
    ])

    async def watch(url, token, changed):
        await changed("")
        if stream.await_count == 1:
            await first.wait()
            raise HAError("offline", "断线")
        await asyncio.Event().wait()

    stream = AsyncMock(side_effect=watch)
    monkeypatch.setattr(ha_client, "watch_states", stream)
    monkeypatch.setattr(ha_client, "fetch_snapshot", fetch)
    monkeypatch.setattr(ha_client, "set_light", write)
    task = asyncio.create_task(ha_events.listen(bound, LightChannel(), lambda: notifications.put_nowait(state(bound))))
    try:
        assert await asyncio.wait_for(notifications.get(), 2) == ("connected", "off")
        first.set()
        assert await asyncio.wait_for(notifications.get(), 2) == ("offline", "off")
        assert await asyncio.wait_for(notifications.get(), 2) == ("offline", "off")
        assert await asyncio.wait_for(notifications.get(), 2) == ("connected", "off")
        assert await asyncio.wait_for(notifications.get(), 2) == ("connected", "on")
        assert stream.await_count == 2
        assert fetch.await_count == 4
        write.assert_not_awaited()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_idle_checks_reuse_target_set_without_decoding_snapshot(bound, monkeypatch):
    targets = ha_events._targets(bound)
    read = Mock(wraps=ha_store.read)
    monkeypatch.setattr(ha_store, "read", read)
    for _ in range(4):
        assert ha_events._targets(bound, targets) is targets
    read.assert_not_called()
