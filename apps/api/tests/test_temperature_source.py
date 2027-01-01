"""The room temperature is explicit and scoped to the selected HA binding."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app import ha_client
from app.database import connect, initialize
from app.ha_client import Entity
from test_devices import SOURCE, bind, change, devices, grant
from test_devices import isolated_ha as isolated_ha, member as member, rooms as rooms


def endpoint(room):
    return f"/api/rooms/{room}/temperature-source"


def setting(binding, sensor="sensor.air", previous=None):
    return {"previous_id": previous, "target": {"binding_id": binding, "entity_id": sensor}}


def selected(client, room):
    return client.get(devices(room)).json()["temperature_source"]


@pytest.fixture
def sensors(client, rooms):
    snapshot = SOURCE.model_copy(deep=True)
    snapshot.entities.extend([
        Entity(entity_id="sensor.cpu", device_id="desk", name="CPU 温度", state="63.5", unit="°C"),
        Entity(entity_id="sensor.air", device_id="desk", name="室内温度", state="21", unit="°C"),
        Entity(entity_id="sensor.outdoor", registry_id="window", name="窗外温度", state="55", unit="°F"),
    ])
    ha_client.fetch_snapshot.return_value = snapshot
    return snapshot, bind(client, change(rooms[0]))


def test_admin_selects_a_bound_source_across_restarts_and_reordering(client, rooms, sensors, member, database):
    room, private = rooms
    snapshot, binding = sensors
    guest, permissions = member
    pick = setting(binding)
    assert selected(client, room) is None
    assert guest.put(endpoint(room), json=pick).status_code == 403
    grant(client, permissions, room, "none", "control")
    assert guest.put(endpoint(room), json=pick).status_code == 403
    assert client.put(endpoint(private), json=pick).status_code == 409
    assert client.put(endpoint(room), json=setting(binding, "sensor.power")).status_code == 409
    assert client.put(endpoint(room), json=setting(binding, "light.desk")).status_code == 422
    assert client.put(endpoint(room), json={**pick, "room_id": private}).status_code == 422
    assert client.put(endpoint(room), json=pick).status_code == 204
    original = selected(client, room)
    assert original["target"] == pick["target"]
    initialize(database)
    snapshot.entities.reverse()
    client.post("/api/ha/sync").raise_for_status()
    assert selected(guest, room) == original
    grant(client, permissions, room, "control", "view")
    assert selected(guest, room) == original
    assert guest.get("/api/room-devices", params={"room_id": rooms}).json()[room]["temperature_source"] == original
    assert selected(client, private) is None
    grant(client, permissions, room, "view", "none")
    assert guest.get("/api/room-devices", params={"room_id": rooms}).json() == {}
    assert guest.get(devices(room)).status_code == 404
    ha_client.set_light.assert_not_awaited()


def test_temperature_source_checks_previous_selection_and_can_be_cleared(client, rooms, sensors):
    room = rooms[0]
    _, binding = sensors
    other = bind(client, change(room, "window", "entity"))
    ha_client.fetch_snapshot.reset_mock()
    client.put(endpoint(room), json=setting(binding)).raise_for_status()
    first = selected(client, room)
    assert client.put(endpoint(room), json=setting(other, "sensor.outdoor")).status_code == 409
    replacement = setting(other, "sensor.outdoor", first["id"])
    client.put(endpoint(room), json=replacement).raise_for_status()
    second = selected(client, room)
    assert second["target"] == replacement["target"] and second["id"] != first["id"]
    assert client.put(endpoint(room), json={"previous_id": first["id"], "target": None}).status_code == 409
    assert selected(client, room) == second
    client.put(endpoint(room), json={"previous_id": second["id"], "target": None}).raise_for_status()
    assert selected(client, room) is None
    ha_client.fetch_snapshot.assert_not_awaited()
    ha_client.set_light.assert_not_awaited()


def test_two_concurrent_temperature_choices_cannot_both_succeed(client, rooms, sensors, browser):
    room = rooms[0]
    _, binding = sensors
    second = browser()
    second.cookies.update(client.cookies)
    ready = Barrier(2, timeout=5)

    def choose(session, name):
        ready.wait()
        return session.put(endpoint(room), json=setting(binding, name)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(choose, client, "sensor.air")
        other = pool.submit(choose, second, "sensor.cpu")
        assert sorted([first.result(), other.result()]) == [204, 409]
    expected = "sensor.air" if first.result() == 204 else "sensor.cpu"
    assert selected(client, room)["target"]["entity_id"] == expected


def test_missing_sensor_never_exposes_moved_identity_or_substitutes_another_reading(client, rooms, sensors, member):
    room, private = rooms
    snapshot, binding = sensors
    guest, permissions = member
    grant(client, permissions, room, "none", "view")
    client.put(endpoint(room), json=setting(binding)).raise_for_status()
    first = selected(guest, room)
    air = next(item for item in snapshot.entities if item.entity_id == "sensor.air")
    air.device_id = None
    air.registry_id = "air"
    client.post("/api/ha/sync").raise_for_status()
    bind(client, change(private, "air", "entity"))
    hidden = guest.get(devices(room))
    assert "sensor.air" not in hidden.text and "室内温度" not in hidden.text
    assert hidden.json()["temperature_source"] == {"id": first["id"], "target": None}
    assert "sensor.cpu" in hidden.text
    air.registry_id = None
    air.device_id = "desk"
    client.post("/api/ha/sync").raise_for_status()
    assert selected(guest, room) == first


@pytest.mark.parametrize("value", ["unavailable", "unknown", " ", "NaN", "Infinity", "2_1", "0x15"])
def test_unreadable_temperature_does_not_replace_a_valid_choice(client, rooms, sensors, value):
    room = rooms[0]
    snapshot, binding = sensors
    client.put(endpoint(room), json=setting(binding)).raise_for_status()
    first = selected(client, room)
    next(item for item in snapshot.entities if item.entity_id == "sensor.cpu").state = value
    client.post("/api/ha/sync").raise_for_status()
    bad = setting(binding, "sensor.cpu", first["id"])
    assert client.put(endpoint(room), json=bad).status_code == 409
    assert selected(client, room) == first


@pytest.mark.parametrize("operation", ["move", "unbind", "delete_room", "disconnect"])
def test_temperature_source_does_not_follow_a_binding(client, rooms, sensors, database, operation):
    room, other = rooms
    _, binding = sensors
    client.put(endpoint(room), json=setting(binding)).raise_for_status()
    if operation == "disconnect":
        client.post("/api/ha/disconnect?config_version=1", json={"binding_ids": [binding]}).raise_for_status()
    elif operation == "delete_room":
        client.delete(f"/api/rooms/{room}").raise_for_status()
    else:
        client.put("/api/bindings", json=change(other if operation == "move" else None,
                                                previous=binding)).raise_for_status()
    assert selected(client, other) is None
    with connect(database) as db:
        assert db.execute("SELECT count(*) FROM room_temperature_sources").fetchone()[0] == 0
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
