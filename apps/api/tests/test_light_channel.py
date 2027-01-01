"""Real room control requests against a loopback HA with deterministic replies."""

import asyncio
import json
import secrets
from collections import Counter
from unittest.mock import AsyncMock

import pytest
from httpx2 import ASGITransport, AsyncClient
from websockets.asyncio.server import serve

from app import ha, ha_client, ha_events
from app.main import app

pytestmark = pytest.mark.anyio
DESK, HALL = "light.desk", "light.hall"
DEVICES = "config/device_registry/list"
ENTITIES = "config/entity_registry/list"


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def result(ws, number, value):
    await ws.send(json.dumps({"type": "result", "id": number, "success": True, "result": value}))


class Home:
    def __init__(self, client):
        self.client = client
        self.token = secrets.token_urlsafe(32)
        self.registry = {
            DESK: dict(entity_id=DESK, id="entry-desk", device_id="desk"),
            HALL: dict(entity_id=HALL, id="entry-hall", device_id=None),
        }
        self.states = {key: dict(entity_id=key, state="off", attributes={}) for key in self.registry}
        self.devices = [{"id": "desk"}, {"id": "replacement"}]
        self.bindings = {}
        self.watchers = {}
        self.drop = None
        self.reject = None
        self.pause_lookup = None
        self.during_load = None
        self.counts = Counter()
        self.writes = []
        self.hold = None
        self.pending = asyncio.Queue()

    async def handle(self, ws):
        await ws.send('{"type":"auth_required"}')
        assert json.loads(await ws.recv()) == {"type": "auth", "access_token": self.token}
        self.counts["auth"] += 1
        await ws.send('{"type":"auth_ok","ha_version":"2026.12"}')
        subscriptions = {}
        last = 0
        async for raw in ws:
            message = json.loads(raw)
            kind, number = message["type"], message["id"]
            assert number > last
            last = number
            self.counts[kind] += 1
            if self.drop == kind:
                self.drop = None
                continue
            if self.reject == kind:
                await ws.send(json.dumps({"type": "result", "id": number, "success": False,
                                          "error": {"code": "unknown_command"}}))
                continue
            if kind == "subscribe_events":
                subscriptions[message["event_type"]] = number
                self.watchers[message["event_type"]] = (ws, number)
                value = None
            elif kind == "get_states":
                value = list(self.states.values())
            elif kind == DEVICES:
                if self.during_load and "state_changed" in subscriptions:
                    key, self.during_load = self.during_load, None
                    self.states[key]["state"] = "on"
                    await ws.send(json.dumps({
                        "type": "event", "id": subscriptions["state_changed"],
                        "event": {"event_type": "state_changed",
                                  "data": {"entity_id": key, "new_state": self.states[key]}},
                    }))
                value = self.devices
            elif kind == ENTITIES:
                value = list(self.registry.values())
            elif kind == "config/entity_registry/get":
                value = self.registry[message["entity_id"]]
                if self.pause_lookup is not None:
                    self.pause_lookup.set_result((ws, number, value))
                    self.pause_lookup = None
                    continue
            elif kind == "call_service":
                key = message["target"]["entity_id"]
                assert message["domain"] == "light" and message["target"] == {"entity_id": key}
                state = {"turn_on": "on", "turn_off": "off"}[message["service"]]
                self.writes.append((key, state))
                call = (ws, number, subscriptions.get("state_changed"), key, state)
                if self.hold == key:
                    # Keep reading the socket while this operation remains in flight.
                    self.pending.put_nowait(call)
                else:
                    await self.reply(call)
                continue
            else:
                pytest.fail(f"Unexpected HA command {kind}")
            await result(ws, number, value)

    async def reply(self, call, *, accepted_only=False):
        ws, number, subscription, key, state = call
        context = {"id": f"operation-{number}"}
        if not accepted_only:
            old = self.states[key]
            self.states[key] = {**old, "state": state, "context": context}
            event = {"event_type": "state_changed", "context": context,
                     "data": {"entity_id": key, "old_state": old, "new_state": self.states[key]}}
            if subscription:
                await ws.send(json.dumps({"type": "event", "id": subscription, "event": event}))
        await result(ws, number, {"context": context})

    async def control(self, key, state="on"):
        path = f"{self.room}/{self.bindings[key]}/control"
        return await self.client.post(path, json={"entity_id": key, "state": state})

    async def query(self, key):
        path = f"{self.room}/{self.bindings[key]}/query"
        return await self.client.post(path, json={"entity_id": key})

    async def local_states(self):
        data = (await self.client.get(self.room)).raise_for_status().json()
        return {e["entity_id"]: e["state"] for device in data["devices"] for e in device["entities"]}


@pytest.fixture
async def home(database, owner, monkeypatch):
    # Count only work caused by control. Configuration and binding each use their own probe.
    monkeypatch.setattr(ha, "refresh_loop", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_events, "listen", AsyncMock(return_value=None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1",
                           headers={"X-Smart-Home": "1"}) as client:
        hub = Home(client)
        async with serve(hub.handle, "127.0.0.1", 0) as server, app.router.lifespan_context(app):
            (await client.post("/api/auth/setup", json=owner)).raise_for_status()
            url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            (await client.put("/api/ha", json={"url": url, "token": hub.token})).raise_for_status()
            room = (await client.post("/api/rooms", json={"name": "客厅"})).raise_for_status().json()["id"]
            hub.room = f"/api/rooms/{room}/devices"
            for key, kind, target in [(DESK, "device", "desk"), (HALL, "entity", "entry-hall")]:
                change = dict(kind=kind, target_id=target, previous_id=None, room_id=room, config_version=1)
                rows = (await client.put("/api/bindings", json=change)).raise_for_status().json()
                hub.bindings[key] = next(row["id"] for row in rows if row["target_id"] == target)
            hub.counts.clear()
            yield hub


async def test_other_lamp_changing_during_first_inventory_does_not_cancel_control(home):
    home.during_load = HALL
    assert (await home.control(DESK)).json() == {"confirmed": True}
    assert home.counts["get_states"] == home.counts[DEVICES] == home.counts[ENTITIES] == 1
    # The other lamp still needs to be read before a later click can use it.
    assert (await home.control(HALL)).json() == {"confirmed": True}
    assert home.counts["get_states"] == 2
    assert home.writes == [(DESK, "on")]


async def test_target_changing_during_first_inventory_is_reread_before_dispatch(home):
    home.during_load = DESK
    assert (await home.control(DESK)).json() == {"confirmed": True}
    assert home.counts["get_states"] == 2
    assert home.writes == []
    assert (await home.local_states())[DESK] == "on"


async def test_manual_query_after_delayed_reply_reads_ha_without_a_second_write(home):
    home.hold = DESK
    command = asyncio.create_task(home.control(DESK))
    await home.reply(await asyncio.wait_for(home.pending.get(), 2), accepted_only=True)
    assert (await command).json() == {"confirmed": False}
    reads = home.counts["get_states"]
    home.states[DESK]["state"] = "on"
    assert (await home.local_states())[DESK] == "off"
    assert (await home.query(DESK)).json() == {"state": "on"}
    assert (await home.local_states())[DESK] == "on"
    assert home.counts["get_states"] == reads + 1
    assert home.writes == [(DESK, "on")]


async def test_hundred_commands_reuse_auth_and_inventory(home):
    sequence = [(DESK, state) for state in ["on", "off"] * 50]
    for key, state in sequence:
        assert (await home.control(key, state)).json() == {"confirmed": True}
    assert home.writes == sequence
    for kind in ("auth", "get_states", DEVICES, ENTITIES):
        assert home.counts[kind] == 1, home.counts
    assert home.counts["config/entity_registry/get"] == 100
    assert await home.local_states() == {DESK: "off", HALL: "off"}


async def test_other_light_finishes_first_without_unlocking_busy_light(home):
    home.hold = DESK
    desk = asyncio.create_task(home.control(DESK))
    pending = await asyncio.wait_for(home.pending.get(), 2)
    try:
        assert (await home.control(DESK)).status_code == 409
        assert (await home.query(DESK)).status_code == 409
        hall = await asyncio.wait_for(home.control(HALL), 2)
        assert hall.json() == {"confirmed": True}
        assert not desk.done()
        assert await home.local_states() == {DESK: "off", HALL: "on"}
    finally:
        await home.reply(pending)
        response = await desk
    assert response.json() == {"confirmed": True}
    assert home.writes == [(DESK, "on"), (HALL, "on")]
    assert home.counts["auth"] == 1
    assert await home.local_states() == {DESK: "on", HALL: "on"}


@pytest.mark.parametrize(("key", "field"), [(DESK, "device_id"), (HALL, "id")])
async def test_reused_entity_id_without_notification_never_controls_replacement(home, key, field):
    assert (await home.control(key)).json() == {"confirmed": True}
    home.registry[key][field] = "replacement"
    assert (await home.control(key, "off")).status_code in {404, 409, 502}
    assert home.writes == [(key, "on")]


async def test_disabled_parent_invalidates_cached_control_and_forces_read_only_check(home):
    assert (await home.control(DESK)).json() == {"confirmed": True}
    reads = home.counts[DEVICES]
    home.devices[0]["disabled_by"] = "user"
    ws, number = home.watchers["device_registry_updated"]
    event = {"event_type": "device_registry_updated",
             "data": {"action": "update", "device_id": "desk", "changes": {"disabled_by": None}}}
    await ws.send(json.dumps({"type": "event", "id": number, "event": event}))
    stopped = await home.control(DESK, "off")
    assert stopped.status_code == 502
    assert stopped.headers["X-Error-Code"] == "light_not_sent"
    assert "未发送指令" in stopped.json()["detail"]
    assert home.counts[DEVICES] > reads
    assert home.writes == [(DESK, "on")]


async def test_move_during_live_lookup_stops_old_request_before_dispatch(home):
    assert (await home.control(HALL)).json() == {"confirmed": True}
    new_room = (await home.client.post("/api/rooms", json={"name": "书房"})).raise_for_status().json()
    paused = home.pause_lookup = asyncio.get_running_loop().create_future()
    request = asyncio.create_task(home.control(DESK))
    lookup = await asyncio.wait_for(paused, 2)
    move = dict(kind="device", target_id="desk", room_id=new_room["id"],
                previous_id=home.bindings[DESK], config_version=1)
    (await home.client.put("/api/bindings", json=move)).raise_for_status()
    await result(*lookup)
    assert (await request).status_code == 404
    assert home.writes == [(HALL, "on")]


async def test_accepted_service_without_state_change_stays_unconfirmed(home):
    home.hold = DESK
    request = asyncio.create_task(home.control(DESK))
    await home.reply(await asyncio.wait_for(home.pending.get(), 2), accepted_only=True)
    assert (await request).json() == {"confirmed": False}
    assert (await home.local_states())[DESK] == "off"
    assert home.writes == [(DESK, "on")]


async def test_disconnect_after_dispatch_never_replays_on_recovery(home):
    home.hold = DESK
    request = asyncio.create_task(home.control(DESK))
    ws, *_ = await asyncio.wait_for(home.pending.get(), 2)
    await ws.close()
    response = await request
    assert response.status_code == 502 and "X-Error-Code" not in response.headers
    (await home.client.post("/api/ha/sync")).raise_for_status()
    assert (await home.local_states())[DESK] == "off"
    home.hold = None
    assert (await home.control(HALL)).json() == {"confirmed": True}
    assert home.writes == [(DESK, "on"), (HALL, "on")]


async def test_late_result_cannot_finish_a_new_command_for_the_same_light(home, monkeypatch):
    home.hold = DESK
    with monkeypatch.context() as scoped:
        scoped.setattr(ha_client, "_TIMEOUT_SECONDS", 0.3)
        assert (await home.control(DESK)).status_code == 502
    old = home.pending.get_nowait()
    assert (await home.local_states())[DESK] == "off"
    assert home.writes == [(DESK, "on")]

    # Only the next explicit user action may send another command.
    request = asyncio.create_task(home.control(DESK))
    new = await asyncio.wait_for(home.pending.get(), 2)
    assert new[0] is old[0] and new[1] > old[1]
    await home.reply(old, accepted_only=True)
    # This round trip ensures the old response was read before our assertion.
    assert (await home.control(HALL)).json() == {"confirmed": True}
    assert not request.done()
    await home.reply(new, accepted_only=True)
    assert (await request).json() == {"confirmed": False}
    assert await home.local_states() == {DESK: "off", HALL: "on"}
    assert home.writes == [(DESK, "on"), (DESK, "on"), (HALL, "on")]


async def test_interrupted_read_cannot_turn_old_state_into_a_confirmation(home, monkeypatch):
    assert (await home.control(DESK)).json() == {"confirmed": True}
    ws, number = home.watchers["state_changed"]
    home.states[DESK]["state"] = "off"
    event = {"event_type": "state_changed", "data": {"entity_id": DESK, "new_state": home.states[DESK]}}
    await ws.send(json.dumps({"type": "event", "id": number, "event": event}))
    home.drop = "get_states"
    with monkeypatch.context() as scoped:
        scoped.setattr(ha_client, "_TIMEOUT_SECONDS", 0.2)
        assert (await home.control(DESK)).status_code == 502
    assert (await home.control(DESK)).json() == {"confirmed": True}
    assert home.states[DESK]["state"] == "on"
    assert home.writes == [(DESK, "on"), (DESK, "on")]


async def test_interrupted_subscription_is_discarded_before_next_click(home, monkeypatch):
    home.drop = "subscribe_events"
    with monkeypatch.context() as scoped:
        scoped.setattr(ha_client, "_TIMEOUT_SECONDS", 0.2)
        response = await home.control(DESK)
        assert response.status_code == 502 and response.headers["X-Error-Code"] == "light_not_sent"
    assert not home.writes
    assert (await home.control(DESK)).json() == {"confirmed": True}
    assert home.counts["auth"] == 2
    assert home.writes == [(DESK, "on")]


@pytest.mark.parametrize("command", ["subscribe_events", "config/entity_registry/get"])
async def test_missing_capability_falls_back_before_any_write(home, command):
    home.reject = command
    assert (await home.control(DESK)).json() == {"confirmed": True}
    assert (await home.control(DESK, "off")).json() == {"confirmed": True}
    assert home.writes == [(DESK, "on"), (DESK, "off")]
    assert home.counts[command] == 1


async def test_disconnect_retires_socket_and_revokes_old_binding(home):
    assert (await home.control(DESK)).json() == {"confirmed": True}
    ws, _ = home.watchers["state_changed"]
    (await home.client.post("/api/ha/disconnect?config_version=1",
                            json={"binding_ids": list(home.bindings.values())})).raise_for_status()
    await asyncio.wait_for(ws.wait_closed(), 2)
    assert (await home.control(DESK, "off")).status_code == 404
    assert home.writes == [(DESK, "on")]


async def test_renewal_retires_old_socket_and_reuses_existing_lamp_controls(home, caplog):
    assert (await home.control(DESK)).json() == {"confirmed": True}
    ws, _ = home.watchers["state_changed"]
    url = (await home.client.get("/api/ha")).json()["url"]
    old_token, home.token = home.token, secrets.token_urlsafe(32)
    updated = await home.client.put("/api/ha?config_version=1", json={"url": url, "token": home.token})
    updated.raise_for_status()
    await asyncio.wait_for(ws.wait_closed(), 2)
    assert (await home.control(DESK, "off")).json() == {"confirmed": True}
    assert (await home.control(HALL)).json() == {"confirmed": True}
    assert home.watchers["state_changed"][0] is not ws
    assert home.writes == [(DESK, "on"), (DESK, "off"), (HALL, "on")]
    assert all(token not in updated.text + caplog.text for token in (old_token, home.token))


async def test_cached_state_alone_cannot_confirm_an_apparent_noop(home):
    assert (await home.control(DESK)).json() == {"confirmed": True}
    home.states[DESK]["state"] = "off"  # A change without a usable event.
    assert (await home.control(DESK)).json() == {"confirmed": True}
    assert home.states[DESK]["state"] == "on"
    assert (await home.control(DESK)).json() == {"confirmed": True}
    assert home.writes == [(DESK, "on"), (DESK, "on")]


async def test_result_before_matching_event_does_not_require_readback(home):
    home.hold = DESK
    request = asyncio.create_task(home.control(DESK))
    ws, number, subscription, key, state = await asyncio.wait_for(home.pending.get(), 2)
    context = {"id": "late-state"}
    await result(ws, number, {"context": context})
    home.states[key].update(state=state, context=context)
    event = {"event_type": "state_changed", "context": context,
             "data": {"entity_id": key, "new_state": home.states[key]}}
    await ws.send(json.dumps({"type": "event", "id": subscription, "event": event}))
    assert (await request).json() == {"confirmed": True}
    assert home.counts["get_states"] == 1


async def test_listener_skips_only_the_saved_context_and_state(home, database, monkeypatch):
    assert (await home.control(DESK)).json() == {"confirmed": True}
    context = home.states[DESK]["context"]["id"]
    refresh = AsyncMock()
    original = ha_events._targets
    cycles = asyncio.Queue()

    def tick(*args):
        current = original(*args)
        loop.call_soon_threadsafe(cycles.put_nowait, True)
        return current

    async def watch(url, token, changed):
        await changed(DESK, (context, "on"))
        for _ in range(2):
            await cycles.get()
        refresh.assert_not_awaited()
        await changed(DESK, ("physical", "off"))
        for _ in range(2):
            await cycles.get()

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(ha_events, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(ha_events, "_targets", tick)
    monkeypatch.setattr(ha_client, "watch_states", watch)
    monkeypatch.setattr(ha, "_refresh", refresh)
    await asyncio.wait_for(ha_events._watch(database, original(database), app.state.light_channel), 2)
    refresh.assert_awaited_once_with(database)


async def test_logout_during_target_check_sends_nothing(home):
    paused = home.pause_lookup = asyncio.get_running_loop().create_future()
    request = asyncio.create_task(home.control(DESK))
    lookup = await asyncio.wait_for(paused, 2)
    (await home.client.post("/api/auth/logout")).raise_for_status()
    await result(*lookup)
    assert (await request).status_code == 401
    assert not home.writes


@pytest.mark.parametrize("wrong", ["context", "entity"])
async def test_event_from_another_operation_is_not_a_confirmation(home, wrong):
    home.hold = DESK
    request = asyncio.create_task(home.control(DESK))
    call = await asyncio.wait_for(home.pending.get(), 2)
    ws, number, subscription, key, state = call
    context = {"id": "old" if wrong == "context" else f"operation-{number}"}
    target = HALL if wrong == "entity" else key
    row = {**home.states[target], "context": context, "state": state}
    event = {"event_type": "state_changed", "context": context,
             "data": {"entity_id": target, "new_state": row}}
    await ws.send(json.dumps({"type": "event", "id": subscription, "event": event}))
    await home.reply(call, accepted_only=True)
    assert (await request).json() == {"confirmed": False}
    assert await home.local_states() == {DESK: "off", HALL: "off"}
    assert home.writes == [(DESK, "on")]
