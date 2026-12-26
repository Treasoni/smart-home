import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest

from app import ha, ha_client, ha_events
from app.ha_client import Entity, Snapshot

PLAN = "/api/floor-plan"
ROOMS = "/api/rooms"
EMPTY = {"revision": 0, "rooms": []}
LAMP = {"kind": "lamp", "x": 20, "y": 280, "rotation": 0, "binding_id": None}


def room(room_id, x=0):
    return {
        "room_id": room_id, "x": x, "y": -100, "width": 400, "depth": 300, "height": 280,
        "openings": [{"wall": "south", "kind": "door"}, {"wall": "north", "kind": "window"}],
        "items": [{"kind": "sofa", "x": 43, "y": 100, "rotation": 90, "binding_id": None}, LAMP],
    }


@pytest.fixture(autouse=True)
def isolated_ha(monkeypatch):
    monkeypatch.setattr(ha_events, "listen", AsyncMock(return_value=None))
    monkeypatch.setattr(ha, "refresh_loop", AsyncMock(return_value=None))


@pytest.fixture
def rooms(client):
    return [client.post(ROOMS, json={"name": name}).json()["id"] for name in ("客厅", "书房")]


def test_round_trip_restart_and_room_lifecycle(browser, owner):
    with browser() as client:
        client.post("/api/auth/setup", json=owner).raise_for_status()
        assert client.get(PLAN).json() == EMPTY
        first = client.post(ROOMS, json={"name": "客厅", "area": 20}).json()
        second = client.post(ROOMS, json={"name": "书房"}).json()
        # Adjacent rectangles share an edge. The editor's order is independent of room creation.
        layout = [room(second["id"], 400), room(first["id"])]
        saved = client.put(PLAN, json={"revision": 0, "rooms": layout})
        assert saved.json() == {"revision": 1, "rooms": layout}
        assert client.get(ROOMS).json() == [first, second]
        client.put(f"{ROOMS}/{first['id']}", json={"name": "客厅改名"}).raise_for_status()
    with browser() as restarted:
        restarted.post("/api/auth/login", json=owner).raise_for_status()
        assert restarted.get(PLAN).json() == saved.json()
        restarted.delete(f"{ROOMS}/{first['id']}").raise_for_status()
        restarted.post(ROOMS, json={"name": "客厅改名"}).raise_for_status()
        assert restarted.get(PLAN).json() == {"revision": 2, "rooms": layout[:1]}
        assert restarted.put(PLAN, json=saved.json()).status_code == 409
        assert restarted.put(PLAN, json={"revision": 2, "rooms": []}).json() == {"revision": 3, "rooms": []}
        assert len(restarted.get(ROOMS).json()) == 2


def test_member_with_room_control_cannot_read_or_save_layout(client, browser, rooms):
    data = {"username": "家人", "password": secrets.token_urlsafe(16)}
    user = client.post("/api/users", json=data).json()
    client.patch(f"/api/users/{user['id']}/room-permissions", json={
        "changes": [{"room_id": rooms[0], "previous": "none", "access": "control"}],
    }).raise_for_status()
    saved = client.put(PLAN, json={"revision": 0, "rooms": [room(rooms[1])]}).json()
    assert client.get(PLAN).headers["cache-control"] == "no-store"
    guest = browser()
    for status in (401, 403):
        if status == 403:
            guest.post("/api/auth/login", json=data).raise_for_status()
        for response in (guest.get(PLAN), guest.put(PLAN, json={"revision": 1, "rooms": []})):
            assert response.status_code == status
            assert rooms[1] not in response.text
    assert client.get(PLAN).json() == saved


def test_simultaneous_saves_only_apply_one_edit(client, browser, owner, rooms):
    second = browser()
    second.post("/api/auth/login", json=owner).raise_for_status()
    with ThreadPoolExecutor(2) as pool:
        writes = [
            pool.submit(actor.put, PLAN, json={"revision": 0, "rooms": [room(room_id)]})
            for actor, room_id in zip((client, second), rooms)
        ]
        saved, stale = sorted((future.result() for future in writes), key=lambda result: result.status_code)
    assert (saved.status_code, stale.status_code) == (200, 409)
    assert client.get(PLAN).json() == saved.json()


def test_invalid_layout_is_atomic(client, rooms):
    first = room(rooms[0])
    saved = client.put(PLAN, json={"revision": 0, "rooms": [first]}).json()
    door = first["openings"][0]
    sofa = first["items"][0]
    for change in (
        {"room_id": first["room_id"]}, {"x": 399}, {"x": 5001}, {"y": -5001},
        {"width": 149}, {"depth": 2001}, {"height": 219}, {"height": 451}, {"width": 300.5},
        {"depth": "300"}, {"x": False}, {"unknown": 0}, {"items": [LAMP] * 33},
        {"openings": [door, {**door, "kind": "window"}]}, {"openings": [{**door, "wall": "outside"}]},
        {"items": [{**sofa, "x": 42}]}, {"items": [{**sofa, "rotation": 0}]},
        {"items": [{**LAMP, "rotation": 45}]}, {"items": [{**LAMP, "rotation": False}]},
        {"items": [{**LAMP, "y": 281}]}, {"items": [{**LAMP, "kind": "unknown"}]},
    ):
        invalid = {**room(rooms[1], 400), **change}
        result = client.put(PLAN, json={"revision": 1, "rooms": [first, invalid]})
        assert result.status_code == 422, change
    assert client.put(PLAN, json={"revision": 1, "rooms": [first] * 41}).status_code == 422
    assert client.put(PLAN, json={"revision": 1, "rooms": [room("missing")]}).status_code == 409
    assert client.get(PLAN).json() == saved


@pytest.mark.parametrize("action", ["unbind", "move", "disconnect", "delete_room"])
def test_lamp_reference_follows_binding_lifecycle(client, rooms, monkeypatch, action):
    snapshot = Snapshot(version="test", devices=[], entities=[
        Entity(entity_id="light.desk", name="台灯", registry_id="desk", state="off", can_control=True),
    ])
    monkeypatch.setattr(ha_client, "fetch_snapshot", AsyncMock(return_value=snapshot))
    control = AsyncMock(return_value=snapshot)
    monkeypatch.setattr(ha_client, "set_light", control)
    config = {"url": "http://homeassistant.local:8123", "token": secrets.token_urlsafe(32)}
    client.put("/api/ha", json=config).raise_for_status()
    change = dict(kind="entity", target_id="desk", room_id=rooms[0], previous_id=None, config_version=1)
    binding, = client.put("/api/bindings", json=change).json()
    lamp = {**LAMP, "binding_id": binding["id"]}
    layout = {**room(rooms[0]), "items": [lamp]}

    def save(**overrides):
        return client.put(PLAN, json={"revision": 0, "rooms": [{**layout, **overrides}]})

    assert save(room_id=rooms[1]).status_code == 409
    assert save(items=[lamp, lamp]).status_code == 422
    assert save(items=[{**lamp, "kind": "table", "x": 90, "y": 90}]).status_code == 422
    assert save().json() == {"revision": 1, "rooms": [layout]}
    assert client.get("/api/bindings?config_version=1").json() == [binding]
    assert client.get(PLAN).json()["rooms"] == [layout]

    if action == "delete_room":
        client.delete(f"{ROOMS}/{rooms[0]}").raise_for_status()
    elif action == "disconnect":
        client.delete("/api/ha?config_version=1").raise_for_status()
    else:
        change.update(previous_id=binding["id"], room_id=rooms[1] if action == "move" else None)
        client.put("/api/bindings", json=change).raise_for_status()
    expected = [] if action == "delete_room" else [{**layout, "items": [LAMP]}]
    assert client.get(PLAN).json() == {"revision": 2, "rooms": expected}
    assert client.put(PLAN, json={"revision": 1, "rooms": []}).status_code == 409
    control.assert_not_awaited()
