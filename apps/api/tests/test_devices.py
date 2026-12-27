"""Room binding and command authorization with a controlled HA transport."""

import asyncio
import secrets
from unittest.mock import AsyncMock

import pytest

from app import ha, ha_client, ha_events
from app.ha_client import Device, Entity, HAError, Snapshot

BINDINGS = "/api/bindings"
LIGHT = {"entity_id": "light.desk", "state": "on"}
SOURCE = Snapshot(
    version="test",
    devices=[Device(id="desk", name="台灯"), Device(id="empty", name="无实体设备")],
    entities=[
        Entity(entity_id="light.desk", device_id="desk", name="主灯", state="off", can_control=True),
        Entity(entity_id="sensor.power", device_id="desk", name="功率", state="0", unit="W"),
        Entity(entity_id="light.private", registry_id="corridor", name="走廊灯", state="off", can_control=True),
    ],
)


def credentials():
    return {"url": "http://homeassistant.local:8123", "token": secrets.token_urlsafe(32)}


def devices(room):
    return f"/api/rooms/{room}/devices"


def control(room, binding_id):
    return f"{devices(room)}/{binding_id}/control"


def change(room, target="desk", kind="device", previous=None):
    return dict(room_id=room, target_id=target, kind=kind, previous_id=previous, config_version=1)


def bind(client, data):
    response = client.put(BINDINGS, json=data)
    response.raise_for_status()
    return next(row["id"] for row in response.json() if row["target_id"] == data["target_id"])


def grant(client, endpoint, room, previous, access):
    changes = [dict(room_id=room, previous=previous, access=access)]
    client.patch(endpoint, json={"changes": changes}).raise_for_status()


@pytest.fixture(autouse=True)
def isolated_ha(monkeypatch):
    # No scheduler or listener can race the fake transport or contact a real hub.
    monkeypatch.setattr(ha_events, "listen", AsyncMock(return_value=None))
    monkeypatch.setattr(ha, "refresh_loop", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_client, "fetch_snapshot", AsyncMock(return_value=SOURCE))
    monkeypatch.setattr(ha_client, "set_light", AsyncMock(return_value=SOURCE))


@pytest.fixture
def rooms(client):
    result = client.put("/api/ha", json=credentials())
    assert result.json()["config_version"] == 1
    return [client.post("/api/rooms", json={"name": name}).json()["id"] for name in ("客厅", "书房")]


@pytest.fixture
def member(client, browser):
    account = {"username": "家人", "password": secrets.token_urlsafe(16)}
    user_id = client.post("/api/users", json=account).json()["id"]
    guest = browser()
    guest.post("/api/auth/login", json=account).raise_for_status()
    return guest, f"/api/users/{user_id}/room-permissions"


def test_overview_only_returns_requested_visible_devices_and_respects_revocation(client, rooms, member, browser):
    living, study = rooms
    viewer, endpoint = member
    bind(client, change(living))
    bind(client, change(study, "corridor", "entity"))
    url = "/api/room-devices"
    query = {"room_id": [living, study, "missing", study]}
    assert browser().get(url, params=query).status_code == 401
    assert viewer.get(url, params=query).json() == {}
    assert client.get(url, params={"room_id": [living] * 41}).status_code == 422
    grant(client, endpoint, living, "none", "view")
    response = viewer.get(url, params=query)
    assert response.json() == {living: viewer.get(devices(living)).json()}
    assert study not in response.text and "light.private" not in response.text
    grant(client, endpoint, study, "none", "control")
    data = viewer.get(url, params=query).json()
    assert data == {key: viewer.get(devices(key)).json() for key in rooms}
    assert data[study]["devices"][0]["entities"][0]["can_control"]
    assert not data[living]["devices"][0]["entities"][0]["can_control"]
    grant(client, endpoint, study, "control", "none")
    assert viewer.get(url, params={"room_id": [study, "missing"]}).json() == {}


def test_device_and_independent_entity_inherit_room_grants(client, rooms, member):
    living, study = rooms
    viewer, endpoint = member
    desk = bind(client, change(living))
    private = bind(client, change(study, "corridor", "entity"))
    assert viewer.get(BINDINGS + "?config_version=1").status_code == 403
    assert viewer.put(BINDINGS, json=change(None, previous=desk)).status_code == 403
    hidden = viewer.get(devices(living))
    unknown = viewer.get(devices("missing"))
    assert hidden.status_code == unknown.status_code == 404 and hidden.json() == unknown.json()
    denied = viewer.post(control(living, desk), json=LIGHT)
    missing = viewer.post(control("missing", "missing"), json=LIGHT)
    assert denied.status_code == missing.status_code == 404 and denied.json() == missing.json()

    grant(client, endpoint, living, "none", "view")
    inventory = viewer.get(devices(living))
    assert "走廊灯" not in inventory.text and "light.private" not in inventory.text
    assert "homeassistant.local" not in inventory.text and private not in inventory.text
    bound, = inventory.json()["devices"]
    assert bound["binding_id"] == desk
    assert {e["entity_id"] for e in bound["entities"]} == {"light.desk", "sensor.power"}
    assert not any(e["can_control"] for e in bound["entities"])
    assert viewer.post(control(living, desk), json=LIGHT).status_code == 403

    grant(client, endpoint, living, "view", "control")
    other = {**LIGHT, "entity_id": "light.private"}
    assert viewer.post(control(living, private), json=other).status_code == 404
    assert viewer.post(control(living, desk), json=other).status_code == 404
    for extra in ({"state": "toggle"}, {"entity_id": "sensor.power"}, {"room_id": study}, {"service": "on"}):
        assert viewer.post(control(living, desk), json={**LIGHT, **extra}).status_code == 422
    ha_client.set_light.assert_not_awaited()

    async def switch(url, token, entity_id, state, authorize, *, channel, config_version):
        await authorize(SOURCE)
        result = SOURCE.model_copy(deep=True)
        next(e for e in result.entities if e.entity_id == entity_id).state = state
        return result

    ha_client.set_light.side_effect = switch
    assert viewer.post(control(living, desk), json=LIGHT).json() == {"confirmed": True}
    entities = viewer.get(devices(living)).json()["devices"][0]["entities"]
    assert [(e["state"], e["can_control"]) for e in entities] == [("on", True), ("0", False)]
    assert client.post(control(study, private), json=other).json() == {"confirmed": True}


def test_move_rename_delete_and_stale_editor(client, rooms, member):
    living, study = rooms
    viewer, endpoint = member
    grant(client, endpoint, living, "none", "control")
    grant(client, endpoint, study, "none", "view")
    original = bind(client, change(living))
    moved = bind(client, change(study, previous=original))
    assert original != moved
    assert client.put(BINDINGS, json=change(living)).status_code == 409
    assert client.put(BINDINGS, json=change(None, previous=original)).status_code == 409
    assert viewer.get(devices(living)).json()["devices"] == []
    assert viewer.post(control(living, original), json=LIGHT).status_code == 404
    assert viewer.post(control(study, moved), json=LIGHT).status_code == 403
    client.put(f"/api/rooms/{study}", json={"name": "阅读室"}).raise_for_status()
    binding, = client.get(BINDINGS + "?config_version=1").json()
    assert binding["id"] == moved and binding["room_name"] == "阅读室"
    assert viewer.get(devices(study)).json()["devices"][0]["binding_id"] == moved
    client.delete(f"/api/rooms/{study}").raise_for_status()
    new = client.post("/api/rooms", json={"name": "阅读室"}).json()["id"]
    assert client.get(BINDINGS + "?config_version=1").json() == []
    assert client.get(devices(new)).json()["devices"] == []
    assert viewer.get(devices(new)).status_code == 404
    ha_client.set_light.assert_not_awaited()


def test_binding_requires_a_real_target_and_a_successful_probe(client, rooms):
    living, study = rooms
    for data in (change(living, "missing"), change(living, "empty"), change(living, "light.desk", "entity")):
        assert client.put(BINDINGS, json=data).status_code == 409
    assert client.put(BINDINGS, json=change("unknown")).status_code == 404
    original = bind(client, change(living))
    move = change(study, previous=original)
    ha_client.fetch_snapshot.return_value = Snapshot(version="test", devices=[], entities=[])
    assert client.put(BINDINGS, json=move).status_code == 409
    ha_client.fetch_snapshot.side_effect = HAError("offline", "连接中断")
    assert client.put(BINDINGS, json=move).status_code == 502
    assert client.get(devices(living)).json()["devices"][0]["binding_id"] == original
    assert client.get(devices(study)).json()["devices"] == []
    assert client.put(BINDINGS, json=change(None, previous=original)).json() == []


@pytest.mark.parametrize("replace", [False, True])
def test_connection_changes_remove_bindings_even_at_the_same_url(client, rooms, replace):
    desk = bind(client, change(rooms[0]))
    url = "/api/ha?config_version=1"
    if replace:
        client.put(url, json=credentials()).raise_for_status()
    else:
        client.delete(url).raise_for_status()
    version = client.get("/api/ha").json()["config_version"]
    assert client.get(BINDINGS, params={"config_version": version}).json() == []
    assert client.get(BINDINGS + "?config_version=1").status_code == 409
    assert client.put(BINDINGS, json=change(rooms[1], previous=desk)).status_code == 409
    assert client.post(control(rooms[0], desk), json=LIGHT).status_code == 404


@pytest.mark.parametrize("during_request", ["revoke", "move", "replace", "entity_changed"])
def test_authorization_is_rechecked_after_ha_round_trip(client, rooms, member, during_request):
    living, study = rooms
    viewer, endpoint = member
    grant(client, endpoint, living, "none", "control")
    desk = bind(client, change(living))

    async def intercept(url, token, entity_id, state, authorize, *, channel, config_version):
        fresh = SOURCE.model_copy(deep=True)
        if during_request == "revoke":
            await asyncio.to_thread(grant, client, endpoint, living, "control", "none")
        elif during_request == "move":
            await asyncio.to_thread(bind, client, change(study, previous=desk))
        elif during_request == "replace":
            response = await asyncio.to_thread(client.put, "/api/ha?config_version=1", json=credentials())
            response.raise_for_status()
        else:
            fresh.entities[0].device_id = "empty"
        await authorize(fresh)
        pytest.fail("The old request must not reach the physical device")

    ha_client.set_light.side_effect = intercept
    assert viewer.post(control(living, desk), json=LIGHT).status_code == 404
    ha_client.set_light.assert_awaited_once()


@pytest.mark.parametrize("reason", ["offline", "auth_failed"])
def test_lost_connection_keeps_last_state_and_never_replays_commands(client, rooms, reason):
    living = rooms[0]
    desk = bind(client, change(living))
    path = control(living, desk)
    ha_client.set_light.side_effect = HAError(reason, "private upstream detail")
    result = client.post(path, json=LIGHT)
    assert result.status_code == 502 and "private upstream detail" not in result.text
    cached = client.get(devices(living)).json()
    assert cached["stale"]
    light = cached["devices"][0]["entities"][0]
    assert light["state"] == "off" and not light["can_control"]
    assert client.post(path, json=LIGHT).status_code == 409
    client.post("/api/ha/sync").raise_for_status()
    assert not client.get(devices(living)).json()["stale"]
    ha_client.set_light.assert_awaited_once()
    ha_client.set_light.side_effect = None
    assert client.post(path, json=LIGHT).json() == {"confirmed": False}


def test_anonymous_access_stops_before_ha(client, browser, rooms):
    room = rooms[0]
    desk = bind(client, change(room))
    ha_client.fetch_snapshot.reset_mock()
    anonymous = browser()
    assert anonymous.get(BINDINGS + "?config_version=1").status_code == 401
    assert anonymous.put(BINDINGS, json=change(rooms[1], previous=desk)).status_code == 401
    assert anonymous.get(devices(room)).status_code == 401
    assert anonymous.post(control(room, desk), json=LIGHT).status_code == 401
    ha_client.fetch_snapshot.assert_not_awaited()
    ha_client.set_light.assert_not_awaited()


def test_remove_during_live_probe_cannot_resurrect_binding(client, browser, rooms):
    living, study = rooms
    desk = bind(client, change(living))
    second = browser()
    second.cookies.update(client.cookies)

    async def remove_during_probe(url, token):
        response = await asyncio.to_thread(second.put, BINDINGS, json=change(None, previous=desk))
        assert response.json() == []
        return SOURCE

    ha_client.fetch_snapshot.side_effect = remove_during_probe
    assert client.put(BINDINGS, json=change(study, previous=desk)).status_code == 409
    assert client.get(BINDINGS + "?config_version=1").json() == []


def test_standalone_binding_follows_registry_entry_not_reused_entity_id(client, rooms, member):
    room, _ = rooms
    viewer, endpoint = member
    grant(client, endpoint, room, "none", "control")
    binding = bind(client, change(room, "corridor", "entity"))
    fresh = SOURCE.model_copy(deep=True)
    fresh.entities[-1].entity_id = "light.renamed"
    ha_client.fetch_snapshot.return_value = fresh
    client.post("/api/ha/sync").raise_for_status()
    item = viewer.get(devices(room)).json()["devices"][0]
    assert item["entities"][0]["entity_id"] == "light.renamed"
    assert item["binding_id"] == binding
    fresh.entities[-1].registry_id = "other-entry"
    client.post("/api/ha/sync").raise_for_status()
    assert viewer.get(devices(room)).json()["devices"] == []
    command = {**LIGHT, "entity_id": "light.renamed"}
    assert viewer.post(control(room, binding), json=command).status_code == 404
    ha_client.set_light.assert_not_awaited()
    fresh.entities[-1].registry_id = None
    client.post("/api/ha/sync").raise_for_status()
    assert client.put(BINDINGS, json=change(room, "light.renamed", "entity")).status_code == 409


def test_authorized_state_checked_after_concurrent_refresh(client, rooms):
    room = rooms[0]
    binding = bind(client, change(room))

    async def refresh_then_switch(url, token, entity_id, state, authorize, *, channel, config_version):
        response = await asyncio.to_thread(client.post, "/api/ha/sync")
        response.raise_for_status()
        await authorize(SOURCE)
        fresh = SOURCE.model_copy(deep=True)
        fresh.entities[0].state = state
        return fresh

    ha_client.set_light.side_effect = refresh_then_switch
    assert client.post(control(room, binding), json=LIGHT).json() == {"confirmed": True}
    current = client.get(devices(room)).json()["devices"][0]["entities"]
    assert current[0]["state"] == "on"


def test_subscription_ignores_unbound_events_and_pauses_after_auth_failure(client, rooms, database, monkeypatch):
    assert ha_events._targets(database) is None
    bind(client, change(rooms[0]))
    targets = ha_events._targets(database)
    assert targets.entities == {"light.desk", "sensor.power"}
    monkeypatch.setattr(ha_events, "CHECK_SECONDS", 0.01)
    ha_client.fetch_snapshot.reset_mock()

    async def watch(url, token, changed):
        await changed("light.private")
        await asyncio.sleep(0.05)
        ha_client.fetch_snapshot.assert_not_awaited()
        for _ in range(5):
            await changed("light.desk")
        for _ in range(200):
            if ha_client.fetch_snapshot.await_count:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.08)
        raise HAError("auth_failed", "授权失效")

    monkeypatch.setattr(ha_client, "watch_states", watch)
    asyncio.run(ha_events._watch(database, targets))
    ha_client.fetch_snapshot.assert_awaited_once()
    assert client.get("/api/ha").json()["status"] == "auth_failed"
    assert ha_events._targets(database) is None
    assert client.get(devices(rooms[0])).json()["stale"]


def test_previous_subscription_cannot_invalidate_a_replacement(client, rooms, database):
    bind(client, change(rooms[0]))
    targets = ha_events._targets(database)
    client.put("/api/ha?config_version=1", json=credentials()).raise_for_status()
    ha_events._mark_disconnected(database, targets, HAError("auth_failed", "旧凭据"))
    assert client.get("/api/ha").json()["status"] == "connected"
    assert ha_events._targets(database) is None
