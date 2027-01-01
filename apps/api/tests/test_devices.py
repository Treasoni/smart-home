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


def query(room, binding_id):
    return f"{devices(room)}/{binding_id}/query"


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


def test_reconnect_and_renewal_preserve_binding_ids_even_if_inventory_is_temporarily_empty(
    client, rooms, member, caplog,
):
    living, study = rooms
    viewer, endpoint = member
    grant(client, endpoint, living, "none", "control")
    desk = bind(client, change(living))
    bind(client, change(study, "corridor", "entity"))
    original = client.get(BINDINGS + "?config_version=1").json()
    renew = {**credentials(), "url": "HTTP://HomeAssistant.Local:8123/"}
    ha_client.fetch_snapshot.side_effect = HAError("auth_failed", "令牌无效")
    assert client.post("/api/ha/sync").json()["status"] == "auth_failed"
    failed = client.put("/api/ha?config_version=1", json=renew)
    assert failed.status_code == 502
    assert client.get(BINDINGS + "?config_version=1").json() == original
    assert viewer.get(devices(living)).json()["stale"]
    ha_client.fetch_snapshot.side_effect = None
    ha_client.fetch_snapshot.return_value = Snapshot(version="test", devices=[], entities=[])
    result = client.put("/api/ha?config_version=1", json=renew)
    version = result.json()["config_version"]
    assert version > 1 and result.json()["status"] == "connected"
    assert viewer.get(devices(living)).json()["devices"] == []
    assert client.get(BINDINGS, params={"config_version": version}).json() == original
    ha_client.fetch_snapshot.return_value = SOURCE
    assert client.post("/api/ha/sync").json()["config_version"] == version
    ha_client.fetch_snapshot.assert_awaited_with(credentials()["url"], renew["token"])
    restored, = viewer.get(devices(living)).json()["devices"]
    assert restored["binding_id"] == desk and restored["entities"][0]["can_control"]
    assert viewer.get(devices(study)).status_code == 404
    assert client.get(BINDINGS, params={"config_version": version}).json() == original
    assert renew["token"] not in failed.text + result.text + caplog.text
    ha_client.set_light.assert_not_awaited()


def test_replacement_requires_all_current_bindings_even_if_they_are_missing_from_ha(client, rooms):
    desk = bind(client, change(rooms[0]))
    entity = bind(client, change(rooms[1], "corridor", "entity"))
    original = client.get(BINDINGS + "?config_version=1").json()
    other = {**credentials(), "url": "http://192.168.0.8:8123"}
    ha_client.fetch_snapshot.return_value = Snapshot(version="test", devices=[], entities=[])
    client.post("/api/ha/sync").raise_for_status()
    saved = client.get("/api/ha").json()
    endpoint = "/api/ha?config_version=1"
    for ids in ([], [desk], [desk, desk], [desk, entity, desk], [desk, "unknown"]):
        response = client.put(endpoint, json={**other, "replace_binding_ids": ids})
        assert response.status_code == 409
        assert client.get("/api/ha").json() == saved
        assert client.get(BINDINGS + "?config_version=1").json() == original
    updated = client.put(endpoint, json={**other, "replace_binding_ids": [entity, desk]}).json()
    assert updated["url"] == other["url"]
    assert client.get(BINDINGS, params={"config_version": updated["config_version"]}).json() == []


def test_replacement_rechecks_ids_after_network_io_even_if_binding_count_is_unchanged(client, rooms, browser):
    desk = bind(client, change(rooms[0]))
    other = {**credentials(), "url": "http://192.168.0.8:8123", "replace_binding_ids": [desk]}
    second = browser()
    second.cookies.update(client.cookies)

    async def move_mid_probe(url, token):
        if url == other["url"]:
            await asyncio.to_thread(bind, second, change(rooms[1], previous=desk))
        return SOURCE

    ha_client.fetch_snapshot.side_effect = move_mid_probe
    assert client.put("/api/ha?config_version=1", json=other).status_code == 409
    updated, = client.get(BINDINGS + "?config_version=1").json()
    assert updated["id"] != desk and updated["room_id"] == rooms[1]
    assert client.get("/api/ha").json()["url"] != other["url"]


@pytest.mark.parametrize("replace", [False, True])
def test_explicit_replacement_or_disconnect_removes_bindings_even_at_the_same_url(client, rooms, replace):
    desk = bind(client, change(rooms[0]))
    url = "/api/ha?config_version=1"
    if replace:
        client.put(url, json={**credentials(), "replace_binding_ids": [desk]}).raise_for_status()
    else:
        client.post("/api/ha/disconnect?config_version=1", json={"binding_ids": [desk]}).raise_for_status()
    version = client.get("/api/ha").json()["config_version"]
    assert client.get(BINDINGS, params={"config_version": version}).json() == []
    assert client.get(BINDINGS + "?config_version=1").status_code == 409
    assert client.put(BINDINGS, json=change(rooms[1], previous=desk)).status_code == 409
    assert client.post(control(rooms[0], desk), json=LIGHT).status_code == 404


def test_disconnect_requires_the_reviewed_set_including_offline_bindings(client, rooms, browser):
    first = bind(client, change(rooms[0]))
    second = browser()
    account = {"username": "第二位管理员", "password": secrets.token_urlsafe(16)}
    client.post("/api/users", json={**account, "role": "admin"}).raise_for_status()
    second.post("/api/auth/login", json=account).raise_for_status()
    endpoint = "/api/ha/disconnect?config_version=1"
    reviewed = {"binding_ids": [first]}
    added = bind(second, change(rooms[1], "corridor", "entity"))
    assert client.post(endpoint, json=reviewed).status_code == 409
    current = bind(second, change(rooms[1], previous=first))
    ha_client.fetch_snapshot.side_effect = HAError("offline", "断线")
    client.post("/api/ha/sync").raise_for_status()
    original = client.get(BINDINGS + "?config_version=1").json()
    saved = client.get("/api/ha").json()
    assert len(original) == 2 and saved["status"] == "offline"
    assert client.delete("/api/ha?config_version=1").status_code == 409
    assert client.post(endpoint, json={}).status_code == 422
    confirmed = {"binding_ids": [added, current]}
    assert client.post("/api/ha/disconnect?config_version=2", json=confirmed).status_code == 409
    for ids in ([], [first, added], [current, current], [current, added, current]):
        assert client.post(endpoint, json={"binding_ids": ids}).status_code == 409
    assert client.get("/api/ha").json() == saved
    assert client.get(BINDINGS + "?config_version=1").json() == original
    assert client.post(endpoint, json=confirmed).status_code == 204
    assert client.get(BINDINGS + "?config_version=0").json() == []


def test_query_checks_one_lamp_live_without_refreshing_unrelated_devices(client, rooms, member):
    living, _ = rooms
    viewer, endpoint = member
    desk = bind(client, change(living))
    grant(client, endpoint, living, "none", "control")
    assert not viewer.post(control(living, desk), json=LIGHT).json()["confirmed"]
    original = viewer.get(devices(living)).json()
    fresh = SOURCE.model_copy(deep=True)
    fresh.entities[0].state = "on"
    fresh.entities[1].state = "300"
    ha_client.fetch_snapshot.return_value = fresh
    ha_client.fetch_snapshot.reset_mock()
    path = query(living, desk)
    assert viewer.post(path, json=LIGHT).status_code == 422
    assert viewer.get(devices(living)).json() == original
    ha_client.fetch_snapshot.assert_not_awaited()
    response = viewer.post(path, json={"entity_id": "light.desk"})
    assert response.json() == {"state": "on"}
    ha_client.fetch_snapshot.assert_awaited_once()
    original["devices"][0]["entities"][0]["state"] = "on"
    assert viewer.get(devices(living)).json() == original
    ha_client.set_light.assert_awaited_once()


def test_query_rechecks_access_and_target_after_read(client, rooms, member):
    living, _ = rooms
    viewer, endpoint = member
    desk = bind(client, change(living))
    path = query(living, desk)
    body = {"entity_id": "light.desk"}
    ha_client.fetch_snapshot.reset_mock()
    assert viewer.post(path, json=body).status_code == 404
    grant(client, endpoint, living, "none", "view")
    assert viewer.post(path, json=body).status_code == 403
    grant(client, endpoint, living, "view", "control")
    assert viewer.post(path, json={"entity_id": "light.private"}).status_code == 404
    ha_client.fetch_snapshot.assert_not_awaited()
    fresh = SOURCE.model_copy(deep=True)
    fresh.entities[0].state = "on"
    fresh.entities[0].device_id = "empty"
    ha_client.fetch_snapshot.return_value = fresh
    assert viewer.post(path, json=body).status_code == 404
    fresh.entities[0].device_id = "desk"

    async def revoke(url, token):
        await asyncio.to_thread(grant, client, endpoint, living, "control", "none")
        return fresh

    ha_client.fetch_snapshot.side_effect = revoke
    assert viewer.post(path, json=body).status_code == 404
    assert client.get(devices(living)).json()["devices"][0]["entities"][0]["state"] == "off"
    ha_client.set_light.assert_not_awaited()


def test_failed_query_never_returns_the_cached_state(client, rooms):
    room = rooms[0]
    desk = bind(client, change(room))
    ha_client.fetch_snapshot.side_effect = HAError("offline", "private upstream detail")
    response = client.post(query(room, desk), json={"entity_id": "light.desk"})
    assert response.status_code == 502 and "private upstream" not in response.text
    assert "state" not in response.json()
    assert client.get(devices(room)).json()["stale"]
    ha_client.set_light.assert_not_awaited()


def test_query_does_not_overwrite_a_newer_conflicting_full_sync(client, rooms):
    room = rooms[0]
    desk = bind(client, change(room))
    previous = SOURCE.model_copy(deep=True)
    previous.entities[0].state = "on"

    async def read(url, token):
        ha_client.fetch_snapshot.side_effect = None
        (await asyncio.to_thread(client.post, "/api/ha/sync")).raise_for_status()
        return previous

    ha_client.fetch_snapshot.side_effect = read
    response = client.post(query(room, desk), json={"entity_id": "light.desk"})
    assert response.status_code == 409 and "state" not in response.json()
    assert client.get(devices(room)).json()["devices"][0]["entities"][0]["state"] == "off"
    ha_client.set_light.assert_not_awaited()


def test_query_confirming_the_old_value_fences_an_earlier_inflight_sync(client, rooms, database):
    room = rooms[0]
    desk = bind(client, change(room))
    started = ha._config(database, None)
    pending = SOURCE.model_copy(deep=True)
    pending.entities[0].state = "on"
    result = client.post(query(room, desk), json={"entity_id": "light.desk"})
    assert result.json() == {"state": "off"}
    assert ha._finish(database, None, started, pending) is False
    inventory = client.get(devices(room)).json()
    assert inventory["last_sync"] == started["last_sync"]
    assert inventory["devices"][0]["entities"][0]["state"] == "off"
    ha_client.set_light.assert_not_awaited()


@pytest.mark.parametrize("during_request", ["revoke", "move", "replace", "renew", "entity_changed"])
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
        elif during_request in ("replace", "renew"):
            data = credentials()
            if during_request == "replace":
                data["replace_binding_ids"] = [desk]
            response = await asyncio.to_thread(client.put, "/api/ha?config_version=1", json=data)
            response.raise_for_status()
        else:
            fresh.entities[0].device_id = "empty"
        await authorize(fresh)
        pytest.fail("The old request must not reach the physical device")

    ha_client.set_light.side_effect = intercept
    assert viewer.post(control(living, desk), json=LIGHT).status_code == (409 if during_request == "renew" else 404)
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


@pytest.mark.parametrize("replace", [False, True])
def test_previous_subscription_cannot_invalidate_updated_connection(client, rooms, database, replace):
    desk = bind(client, change(rooms[0]))
    targets = ha_events._targets(database)
    data = credentials()
    if replace:
        data["replace_binding_ids"] = [desk]
    client.put("/api/ha?config_version=1", json=data).raise_for_status()
    ha_events._mark_disconnected(database, targets, HAError("auth_failed", "旧凭据"))
    assert client.get("/api/ha").json()["status"] == "connected"
    current = ha_events._targets(database)
    if replace:
        assert current is None
    else:
        assert current.version > targets.version and current.bindings == targets.bindings
