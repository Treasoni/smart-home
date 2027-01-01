"""Public API checks with a simulated two-channel HA controller."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import secrets
from threading import Event
from unittest.mock import AsyncMock

import pytest

from app import ha, ha_client, ha_events


def snapshot(main="light.main", second="light.strip", first_id="circuit1", parent="dimmer", extra=False):
    channels = {main: first_id, second: "circuit2"}
    if extra:
        channels["light.new"] = "circuit3"
    return ha_client._snapshot("test", {key: {"state": "off"} for key in channels},
                               {parent: {"name": "双路控制器"}},
                               {key: {"id": value, "name": "客厅灯", "device_id": parent}
                                for key, value in channels.items()})


@pytest.fixture(autouse=True)
def simulated_ha(monkeypatch):
    # Replace workers before the client's lifespan captures them. A background
    # inventory update during a registry rename would race the explicit sync.
    monkeypatch.setattr(ha, "refresh_loop", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_events, "listen", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_client, "fetch_snapshot", AsyncMock(return_value=snapshot()))
    monkeypatch.setattr(ha_client, "set_light", AsyncMock(side_effect=AssertionError("unexpected write")))


@pytest.fixture
def house(client, browser):
    client.put("/api/ha", json={"url": "http://homeassistant.local:8123", "token": secrets.token_urlsafe(32)}).raise_for_status()
    living, study = [client.post("/api/rooms", json={"name": name}).json()["id"] for name in ("客厅", "书房")]
    data = {"username": "家人", "password": secrets.token_urlsafe(16)}
    uid = client.post("/api/users", json=data).json()["id"]
    client.patch(f"/api/users/{uid}/room-permissions", json={
        "changes": [{"room_id": living, "previous": "none", "access": "control"}],
    }).raise_for_status()
    member = browser()
    member.post("/api/auth/login", json=data).raise_for_status()
    return living, study, member


def inventory(actor, room):
    return actor.get(f"/api/rooms/{room}/devices").raise_for_status().json()["devices"]


def assign(client, target, room, **kwargs):
    return client.put("/api/bindings", json={"kind": "entity", "target_id": target, "room_id": room,
                                              "previous_id": None, "config_version": 1, **kwargs})


def channels(client):
    return [item["channel_id"] for item in client.get("/api/ha").json()["entities"]]


def test_two_channels_use_separate_room_grants_and_survive_renames(client, house):
    living, study, member = house
    main, accent = channels(client)
    assert main != accent
    assert assign(member, main, living).status_code == 403
    assert assign(client, main, living).status_code == 200
    assert assign(client, accent, study).status_code == 200
    assert assign(client, "dimmer", living, kind="device").status_code == 409
    device, = inventory(member, living)
    assert device.get("channel") is True
    assert "dimmer" not in str(device) and "strip" not in str(device)
    assert [e["entity_id"] for e in device["entities"]] == ["light.main"]
    path = f"/api/rooms/{living}/devices/{device['binding_id']}/control"
    assert member.post(path, json={"entity_id": "light.strip", "state": "on"}).status_code == 404
    assert member.get(f"/api/rooms/{study}/devices").status_code == 404
    ha_client.fetch_snapshot.return_value = snapshot(main="light.renamed", extra=True)
    client.post("/api/ha/sync").raise_for_status()
    assert [e["entity_id"] for d in inventory(member, living) for e in d["entities"]] == ["light.renamed"]
    ha_client.fetch_snapshot.return_value = snapshot(main="light.renamed", first_id="replaced")
    client.post("/api/ha/sync").raise_for_status()
    assert inventory(member, living) == []
    assert assign(client, "dimmer", living, kind="device").status_code == 409
    ha_client.set_light.assert_not_awaited()


def test_whole_device_split_requires_an_exact_review_and_preserves_room(client, house):
    living, study, member = house
    main, strip = channels(client)
    old, = assign(client, "dimmer", living, kind="device").json()
    assert assign(client, strip, study).status_code == 409
    split = {"binding_id": old["id"], "config_version": 1,
             "channels": {main: "light.main", strip: "light.strip"}}
    assert member.post("/api/bindings/split", json=split).status_code == 403
    ha_client.fetch_snapshot.return_value = snapshot(extra=True)
    assert client.post("/api/bindings/split", json=split).status_code == 409
    assert inventory(client, living)[0]["binding_id"] == old["id"]
    refreshed = snapshot()
    refreshed.entities[0].state = "on"
    ha_client.fetch_snapshot.return_value = refreshed
    result = client.post("/api/bindings/split", json=split)
    assert result.status_code == 200, result.text
    assert len(result.json()) == 2
    assert inventory(member, living)[0]["entities"][0]["state"] == "on"
    accent = next(row for row in result.json() if row["target_id"] == strip)
    assert assign(client, strip, study, previous_id=accent["id"]).status_code == 200
    assert [d["entities"][0]["entity_id"] for d in inventory(member, living)] == ["light.main"]
    assert client.post("/api/bindings/split", json=split).status_code == 409
    ha_client.set_light.assert_not_awaited()

PLAN = "/api/floor-plan?version=3"


def area(key, x=0, **fields):
    return {"room_id": key, "x": x, "y": 0, "width": 500, "depth": 400, "height": 280,
            "openings": [], "items": [], **fields}


def design(*rooms, revision=0):
    return {"revision": revision, "levels": [{"id": "ground", "name": "1F", "elevation": 0, "rooms": list(rooms)}]}


def test_placement_and_assignment_commit_together_and_follow_grants(client, house):
    living, study, member = house
    main, accent = channels(client)
    client.put(PLAN, json=design(area(living), area(study, 500))).raise_for_status()
    first = {"revision": 1, "anchor": "ceiling", "x": 220, "y": 120, "z": 280}
    assert assign(client, main, living, placement={**first, "x": 600}).status_code == 422
    assert inventory(client, living) == []
    assert assign(member, main, living, placement=first).status_code == 403
    result = assign(client, main, living, placement=first)
    assert result.status_code == 200, result.text
    primary = result.json()[0]["id"]
    second = {"revision": 1, "anchor": "wall", "x": 0, "y": 60, "z": 155}
    assert assign(client, accent, study, placement=second).status_code == 409
    assert inventory(client, study) == []
    second["revision"] = 2
    assert assign(client, accent, study, placement=second).status_code == 200
    home = client.get(PLAN).json()
    assert home["revision"] == 3
    visible, = member.get("/api/floor-plan/visible").json()["levels"][0]["rooms"]
    assert visible["points"] == [{"binding_id": primary, "anchor": "ceiling", "x": 220, "y": 120, "z": 280}]
    assert assign(client, main, study, previous_id=primary, placement={**first, "revision": 3}).status_code == 409
    rooms = home["levels"][0]["rooms"]
    rooms[0]["points"][0]["binding_id"] = rooms[1]["points"][0]["binding_id"]
    assert client.put(PLAN, json=design(*rooms, revision=3)).status_code == 409
    assert assign(client, main, study, previous_id=primary).status_code == 200
    latest = client.get(PLAN).json()
    assert latest["revision"] == 4
    assert "points" not in latest["levels"][0]["rooms"][0]
    assert "points" not in member.get("/api/floor-plan/visible").json()["levels"][0]["rooms"][0]
    ha_client.set_light.assert_not_awaited()


def test_v3_narrow_corridor_and_a_short_wall_do_not_disappear(client, house):
    living, study, member = house
    stroke = {"a": {"x": 600, "y": 0}, "b": {"x": 600, "y": 180}}
    layout = design(area(living, width=2120, partitions=[stroke]), area(study, 2120, width=120))
    result = client.put(PLAN, json=layout)
    assert result.status_code == 200, result.text
    assert client.get(PLAN).json()["levels"] == layout["levels"]
    room, = member.get("/api/floor-plan/visible").json()["levels"][0]["rooms"]
    assert room["partitions"] == [stroke]
    for bad in [{"b": {"x": 600, "y": 401}}, {"b": stroke["a"]}]:
        invalid = design(area(living, width=2120, partitions=[{**stroke, **bad}]),
                         area(study, 2120, width=120), revision=1)
        assert client.put(PLAN, json=invalid).status_code == 422
    assert client.get(PLAN).json()["revision"] == 1


def test_binding_preview_must_match_live_registry_before_placement(client, house):
    living, _, _ = house
    main, _ = channels(client)
    client.put(PLAN, json=design(area(living))).raise_for_status()
    point = {"revision": 1, "anchor": "wall", "x": 220, "y": 0, "z": 150}
    ha_client.fetch_snapshot.return_value = snapshot(main="light.other")
    assert assign(client, main, living, placement=point, expected_entity_id="light.main").status_code == 409
    assert inventory(client, living) == []
    assert client.get(PLAN).json()["revision"] == 1
    ha_client.fetch_snapshot.return_value = snapshot()
    assert assign(client, main, living, placement=point, expected_entity_id="light.main").status_code == 200
    ha_client.set_light.assert_not_awaited()


def test_virtual_boundary_is_not_a_wall_and_marker_removal_is_explicit(client, house):
    living, study, _ = house
    main, _ = channels(client)
    rooms = [area(living, open_sides=[study]), area(study, 500, open_sides=[living])]
    client.put(PLAN, json=design(*rooms)).raise_for_status()
    wall = {"revision": 1, "x": 500, "y": 100, "z": 155, "anchor": "wall"}
    assert assign(client, main, living, placement=wall).status_code == 422
    assert inventory(client, living) == []
    placed = assign(client, main, living, placement={**wall, "x": 0}).json()[0]["id"]
    omitted = design(*rooms, revision=2)
    assert client.put(PLAN, json=omitted).status_code == 409
    invalid = client.get(PLAN).json()["levels"][0]["rooms"]
    invalid[0]["points"][0]["x"] = 500
    assert client.put(PLAN, json=design(*invalid, revision=2)).status_code == 422
    assert client.put(PLAN, json={**omitted, "removed_point_ids": [placed]}).status_code == 200
    assert inventory(client, living)[0]["binding_id"] == placed
    ha_client.set_light.assert_not_awaited()


def test_ambiguous_registry_id_or_change_of_parent_does_not_inherit_permissions(client, house):
    living, _, member = house
    main, _ = channels(client)
    assign(client, main, living).raise_for_status()
    binding, = inventory(member, living)
    path = f"/api/rooms/{living}/devices/{binding['binding_id']}/control"
    for updated in (snapshot(first_id="circuit2"), snapshot(parent="another-controller")):
        ha_client.fetch_snapshot.return_value = updated
        client.post("/api/ha/sync").raise_for_status()
        assert inventory(member, living) == []
        assert member.post(path, json={"entity_id": "light.main", "state": "on"}).status_code == 404
    ha_client.set_light.assert_not_awaited()


def test_wall_points_exclude_openings_on_either_side_and_model_height_is_checked(client, house):
    living, study, _ = house
    lamp, strip = channels(client)
    table = {"kind": "table", "rotation": 0, "x": 250, "y": 200, "height": 75}
    plan = design(area(living, items=[table]), area(study, 500, openings=[{"kind": "window", "wall": "west"}]))
    client.put(PLAN, json=plan).raise_for_status()
    wall = {"revision": 1, "anchor": "wall", "x": 500, "y": 200, "z": 150}
    assert assign(client, lamp, living, placement=wall).status_code == 422
    assert assign(client, lamp, study, placement={**wall, "x": 0}).status_code == 422
    assert inventory(client, living) == []
    assign(client, lamp, living, placement={**wall, "z": 222}).raise_for_status()
    desk = {"revision": 2, "anchor": "model", "item": 0, "x": 250, "y": 200, "z": 220}
    assert assign(client, strip, living, placement=desk).status_code == 422
    assign(client, strip, living, placement={**desk, "z": 75}).raise_for_status()
    saved = client.get(PLAN).json()
    saved["levels"][0]["rooms"][1]["openings"][0]["height"] = 150
    assert client.put(PLAN, json=saved).status_code == 422
    ha_client.set_light.assert_not_awaited()


def test_placement_rechecks_the_floor_after_a_slow_probe(client, house, browser, owner):
    living, study, member = house
    other = browser()
    other.post("/api/auth/login", json=owner).raise_for_status()
    main, strip = channels(client)
    client.put(PLAN, json=design(area(living), area(study, 500))).raise_for_status()
    point = {"revision": 1, "anchor": "ceiling", "x": 220, "y": 120, "z": 280}
    probing, resume = Event(), Event()

    async def delayed(*_):
        if not probing.is_set():
            probing.set()
            assert await asyncio.to_thread(resume.wait, 10)
        return snapshot()

    ha_client.fetch_snapshot.side_effect = delayed
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(assign, client, main, living, placement=point)
        try:
            assert probing.wait(5)
            assign(other, strip, study, placement=point).raise_for_status()
        finally:
            resume.set()
        assert waiting.result().status_code == 409
    assert inventory(member, living) == []
    assert client.get(PLAN).json()["revision"] == 2
    bindings = client.get("/api/bindings?config_version=1").json()
    assert [row["target_id"] for row in bindings] == [strip]
    ha_client.set_light.assert_not_awaited()


def test_split_preserves_a_temperature_source_until_its_channel_moves(client, house):
    living, study, member = house
    sensed = snapshot(second="sensor.celsius")
    sensed.entities[1].state = "26"
    sensed.entities[1].unit = "°C"
    ha_client.fetch_snapshot.return_value = sensed
    client.post("/api/ha/sync").raise_for_status()
    light, sensor = channels(client)
    whole, = assign(client, "dimmer", living, kind="device").json()
    route = f"/api/rooms/{living}"
    client.put(route + "/temperature-source", json={
        "previous_id": None, "target": {"entity_id": "sensor.celsius", "binding_id": whole["id"]},
    }).raise_for_status()

    def source():
        return member.get(route + "/devices").json()["temperature_source"]

    previous = source()["id"]
    split = {"binding_id": whole["id"], "config_version": 1,
             "channels": {light: "light.main", sensor: "sensor.celsius"}}
    result = client.post("/api/bindings/split", json=split).raise_for_status().json()
    child = next(row["id"] for row in result if row["target_id"] == sensor)
    assert source() == {"id": previous, "target": {"entity_id": "sensor.celsius", "binding_id": child}}
    assign(client, sensor, study, previous_id=child).raise_for_status()
    assert source() is None
    assert "celsius" not in str(inventory(member, living))
    ha_client.set_light.assert_not_awaited()
