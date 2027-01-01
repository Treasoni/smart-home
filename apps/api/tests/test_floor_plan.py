import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest

from app import ha, ha_client, ha_events, ha_store
from app.database import connect, initialize
from app.ha_client import Entity, HAError, Snapshot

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


def test_member_with_room_control_cannot_read_or_save_layout(client, browser, rooms, database):
    data = {"username": "家人", "password": secrets.token_urlsafe(16)}
    user = client.post("/api/users", json=data).json()
    client.patch(f"/api/users/{user['id']}/room-permissions", json={
        "changes": [{"room_id": rooms[0], "previous": "none", "access": "control"}],
    }).raise_for_status()
    with connect(database) as db:
        db.execute("""INSERT INTO room_bindings (id, kind, target_id, name, room_id)
                      VALUES ('desk', 'entity', 'desk', '台灯', ?)""", (rooms[1],))
    light = {**LAMP, "material": "metal", "color": "#AAbb66", "binding_id": "desk"}
    layout = {**room(rooms[1]), "items": [light]}
    saved = client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json()
    assert saved["rooms"] == [layout]
    assert client.get(PLAN).headers["cache-control"] == "no-store"
    guest = browser()
    for status in (401, 403):
        if status == 403:
            guest.post("/api/auth/login", json=data).raise_for_status()
        for response in (guest.get(PLAN), guest.put(PLAN, json={"revision": 1, "rooms": []})):
            assert response.status_code == status
            assert rooms[1] not in response.text and light["color"] not in response.text
    command = {"entity_id": "light.desk", "state": "on"}
    control = f"{ROOMS}/{rooms[1]}/devices/desk/control"
    assert guest.post(control, json=command).status_code == 404
    client.patch(f"/api/users/{user['id']}/room-permissions", json={
        "changes": [{"room_id": rooms[1], "previous": "none", "access": "view"}],
    }).raise_for_status()
    assert guest.post(control, json=command).status_code == 403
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
        {"items": [{**LAMP, "rotation": 360}]}, {"items": [{**LAMP, "rotation": False}]},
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
    lamp = {**LAMP, "binding_id": binding["id"], "material": "metal", "color": "#B8b0Ef"}
    layout = {**room(rooms[0]), "items": [lamp]}

    def save(**overrides):
        return client.put(PLAN, json={"revision": 0, "rooms": [{**layout, **overrides}]})

    assert save(room_id=rooms[1]).status_code == 409
    assert save(items=[lamp, {**lamp, "x": 60}]).status_code == 422
    for kind in ("table", "chair", "nightstand", "wardrobe"):
        assert save(items=[{**lamp, "kind": kind, "x": 90, "y": 90}]).status_code == 422
    assert save().json() == {"revision": 1, "rooms": [layout]}
    assert client.get("/api/bindings?config_version=1").json() == [binding]
    assert client.get(PLAN).json()["rooms"] == [layout]

    if action == "delete_room":
        client.delete(f"{ROOMS}/{rooms[0]}").raise_for_status()
    elif action == "disconnect":
        endpoint = "/api/ha/disconnect?config_version=1"
        assert client.post(endpoint, json={"binding_ids": []}).status_code == 409
        assert client.delete("/api/ha?config_version=1").status_code == 409
        assert client.get(PLAN).json() == {"revision": 1, "rooms": [layout]}
        client.post(endpoint, json={"binding_ids": [binding["id"]]}).raise_for_status()
    else:
        change.update(previous_id=binding["id"], room_id=rooms[1] if action == "move" else None)
        client.put("/api/bindings", json=change).raise_for_status()
    expected = [] if action == "delete_room" else [{**layout, "items": [{**lamp, "binding_id": None}]}]
    assert client.get(PLAN).json() == {"revision": 2, "rooms": expected}
    assert client.put(PLAN, json={"revision": 1, "rooms": []}).status_code == 409
    control.assert_not_awaited()


def test_recovery_keeps_the_3d_lamp_and_failed_replacement_rolls_back(client, rooms, monkeypatch):
    upstream = AsyncMock(return_value=Snapshot(version="test", devices=[], entities=[
        Entity(entity_id="light.desk", name="台灯", registry_id="desk", state="off", can_control=True),
    ]))
    monkeypatch.setattr(ha_client, "fetch_snapshot", upstream)
    config = {"url": "http://homeassistant.local:8123", "token": secrets.token_urlsafe(32)}
    client.put("/api/ha", json=config).raise_for_status()
    change = dict(kind="entity", target_id="desk", room_id=rooms[0], previous_id=None, config_version=1)
    binding, = client.put("/api/bindings", json=change).json()
    lamp = {**LAMP, "binding_id": binding["id"]}
    layout = {**room(rooms[0]), "items": [lamp]}
    plan = {"revision": 1, "rooms": [layout]}
    assert client.put(PLAN, json={**plan, "revision": 0}).json() == plan

    upstream.side_effect = HAError("offline", "连接中断")
    assert client.post("/api/ha/sync").json()["status"] == "offline"
    upstream.side_effect = None
    assert client.post("/api/ha/sync").json()["status"] == "connected"
    assert client.get(PLAN).json() == plan
    renewed = client.put("/api/ha?config_version=1", json={**config, "token": secrets.token_urlsafe(32)}).json()
    version = renewed["config_version"]
    assert client.get(PLAN).json() == plan

    def missing_key(*args):
        raise HAError("error", "本地密钥不可用")

    replacement = {**config, "replace_binding_ids": [binding["id"]]}
    endpoint = f"/api/ha?config_version={version}"
    with monkeypatch.context() as patch:
        patch.setattr(ha_store, "encrypt", missing_key)
        assert client.put(endpoint, json=replacement).status_code == 503
    assert client.get("/api/ha").json() == renewed
    assert client.get(f"/api/bindings?config_version={version}").json() == [binding]
    assert client.get(PLAN).json() == plan
    client.put(endpoint, json=replacement).raise_for_status()
    assert client.get(PLAN).json() == {"revision": 2, "rooms": [{**layout, "items": [LAMP]}]}


def vertices(*pairs):
    return [{"x": x, "y": y} for x, y in pairs]


def polygon(room_id, *points):
    return {**room(room_id), "vertices": vertices(*points), "openings": [], "items": []}


def test_irregular_outline_and_openings_round_trip(client, rooms):
    # Concave with a diagonal, opposite winding and a collinear split on the west wall.
    outline = polygon(rooms[0], (0, 0), (0, 20), (0, 300), (200, 300), (200, 150), (400, 150), (300, 0))
    outline["openings"] = [
        {"kind": "door", "wall": 1, "offset": 55}, {"kind": "window", "wall": 2, "offset": 130},
        {"kind": "door", "wall": 3}, {"kind": "window", "wall": 4}, {"kind": "window", "wall": 5},
    ]
    outline["items"] = [LAMP]
    rectangle = {**room(rooms[1], 400), "openings": [{"wall": "south", "kind": "window", "offset": 70}]}
    layout = [outline, rectangle]
    response = client.put(PLAN, json={"revision": 0, "rooms": layout})
    assert response.json() == {"revision": 1, "rooms": layout}
    assert client.get(PLAN).json() == response.json()
    assert client.put(PLAN, json={"revision": 0, "rooms": []}).status_code == 409


def test_invalid_polygon_is_rejected_without_partial_writes(client, rooms):
    nw, ne, se, sw = (0, 0), (400, 0), (400, 300), (0, 300)
    for points in (
        [nw, se], [nw, ne, se, sw, nw], [nw, ne, se, ne, sw],  # invalid vertex counts or duplicates
        [nw, se, ne, sw], [nw, ne, se, (200, 0), sw],  # self-crossing or touching
        [nw, ne, (300, 0), se, sw], [nw, ne, se, sw, (0, -20)],  # collinear reversal
        [nw, (19, 0), ne, se, sw], [nw, ne, se, (10.5, 300), sw],
        [(0, 1), (400, 1), se, sw], [nw, (399, 0), sw], [nw, ne, (400, 301), sw],
        [(x, 0) for x in range(0, 401, 20)] + [(400, y) for y in range(20, 301, 20)] + [sw],
    ):
        data = [room(rooms[1], 400), polygon(rooms[0], *points)]
        assert client.put(PLAN, json={"revision": 0, "rooms": data}).status_code == 422, points
    assert client.get(PLAN).json() == EMPTY


def test_opening_wall_type_actual_length_and_margins(client, rooms):
    triangle = polygon(rooms[0], (0, 0), (400, 0), (0, 300))
    short = polygon(rooms[0], (0, 0), (109, 0), (400, 0), (0, 300))
    for shape, wall, offset in (
        (triangle, "north", 70), (triangle, -1, 70), (triangle, 3, 70), (triangle, False, 70),
        (triangle, 1, 54), (triangle, 1, 446), (triangle, 1, 55.5), (triangle, 1, None),
        (room(rooms[0]), 1, 70), (room(rooms[0]), "east", 246),
    ):
        opening = {"kind": "door", "wall": wall, "offset": offset}
        data = {"revision": 0, "rooms": [{**shape, "openings": [opening]}]}
        assert client.put(PLAN, json=data).status_code == 422, opening
    for shape, openings in (
        (short, [{"kind": "door", "wall": 0}]),
        (triangle, [{"kind": "door", "wall": 1}, {"kind": "window", "wall": 1}]),
        (triangle, [{"kind": "window", "wall": 1, "offset": 431}]),
    ):
        data = {"revision": 0, "rooms": [{**shape, "openings": openings}]}
        assert client.put(PLAN, json=data).status_code == 422
    # The outermost valid window on a 500 cm diagonal has 10 cm of wall left.
    triangle["openings"] = [{"kind": "window", "wall": 1, "offset": 430}]
    assert client.put(PLAN, json={"revision": 0, "rooms": [triangle]}).json()["rooms"] == [triangle]


def test_room_overlap_respects_shared_slopes_and_concave_cutouts(client, rooms):
    a = polygon(rooms[0], (0, 0), (400, 0), (0, 300))
    b = polygon(rooms[1], (400, 0), (200, 150), (0, 300), (400, 300))
    assert client.put(PLAN, json={"revision": 0, "rooms": [a, b]}).status_code == 200
    for other in ({**b, "x": -1}, {**a, "room_id": rooms[1]}, room(rooms[1])):
        assert client.put(PLAN, json={"revision": 1, "rooms": [a, other]}).status_code == 422
    corner = polygon(rooms[0], (0, 0), (400, 0), (400, 150), (200, 150), (200, 300), (0, 300))
    insert = {**room(rooms[1], 200), "y": 50, "width": 200, "depth": 150, "items": []}
    assert client.put(PLAN, json={"revision": 1, "rooms": [corner, insert]}).status_code == 200
    for shift in ({"x": 199}, {"y": 49}):
        assert client.put(PLAN, json={"revision": 2, "rooms": [corner, {**insert, **shift}]}).status_code == 422


def test_furniture_must_fit_rotated_footprint_and_can_touch_edges(client, rooms):
    outline = polygon(rooms[0], (0, 0), (400, 0), (400, 300), (220, 300),
                      (220, 150), (180, 150), (180, 300), (0, 300))
    sofa = {"kind": "sofa", "x": 200, "y": 230, "rotation": 0, "binding_id": None}
    rotated = {**sofa, "rotation": 270, "x": 80, "y": 180}
    lamp = {**LAMP, "x": 143, "y": 260}
    for items in (
        [sofa],  # All four corners are inside, but the notch cuts through the centre.
        [{**rotated, "x": 138}], [rotated, {**lamp, "x": 142}], [lamp, {**lamp, "y": 221}],
    ):
        assert client.put(PLAN, json={"revision": 0, "rooms": [{**outline, "items": items}]}).status_code == 422
    outline["items"] = [rotated, lamp, {**lamp, "y": 220}]
    assert client.put(PLAN, json={"revision": 0, "rooms": [outline]}).json()["rooms"] == [outline]


def test_legacy_furniture_overlap_remains_readable_until_repaired(client, rooms, database):
    layout = {**room(rooms[0]), "items": [LAMP]}
    client.put(PLAN, json={"revision": 0, "rooms": [layout]}).raise_for_status()
    # Previous versions allowed stacked furniture. Simulate the old persisted rows.
    with connect(database) as db:
        db.execute("""INSERT INTO floor_items (room_id, position, kind, x, y, rotation)
                      SELECT room_id, 1, kind, x, y, rotation FROM floor_items WHERE position = 0""")
    legacy = {"revision": 1, "rooms": [{**layout, "items": [LAMP, LAMP]}]}
    assert client.get(PLAN).json() == legacy
    assert client.put(PLAN, json=legacy).status_code == 422
    assert client.get(PLAN).json() == legacy
    legacy["rooms"][0]["items"][1] = {**LAMP, "x": 60}
    assert client.put(PLAN, json=legacy).json() == {**legacy, "revision": 2}


def test_same_wall_spacing_and_hinge_round_trip_preserves_order(client, rooms):
    first = {"wall": "north", "kind": "door", "offset": 55}
    middle = {"wall": "north", "kind": "window", "offset": 170}
    last = {"wall": "north", "kind": "door", "offset": 285, "hinge": "end"}
    layout = {**room(rooms[0]), "items": [], "openings": [last, first, middle]}
    saved = {"revision": 1, "rooms": [layout]}
    assert client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json() == saved
    assert client.get(PLAN).json() == saved
    for openings in (
        [last, first, {**middle, "offset": 169}], [{**last, "offset": 284}, first, middle],
        [last, first, {"wall": "north", "kind": "window"}], [last, first, last],
        [{**middle, "hinge": "end"}], [{**first, "hinge": None}], [{**first, "hinge": "north"}],
    ):
        invalid = {**layout, "openings": openings}
        assert client.put(PLAN, json={"revision": 1, "rooms": [invalid]}).status_code == 422, openings
    assert client.get(PLAN).json() == saved


def test_opening_count_is_limited_per_room(client, rooms):
    windows = [{"wall": wall, "kind": "window", "offset": 70 + i * 130}
               for wall in ("north", "south", "east") for i in range(11)]
    layout = {**room(rooms[0]), "width": 2000, "depth": 2000, "items": [], "openings": windows}
    assert client.put(PLAN, json={"revision": 0, "rooms": [layout]}).status_code == 422
    layout["openings"] = windows[:32]
    assert client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json()["rooms"] == [layout]


def test_sloped_wall_spacing_and_inward_swing_in_both_windings(client, rooms):
    triangle = polygon(rooms[0], (0, 0), (400, 0), (0, 300))
    window = {"wall": 1, "kind": "window", "offset": 70}
    door = {"wall": 1, "kind": "door", "offset": 185, "hinge": "start"}
    triangle["openings"] = [door, window]
    saved = client.put(PLAN, json={"revision": 0, "rooms": [triangle]}).json()
    assert saved == {"revision": 1, "rooms": [triangle]}
    triangle["openings"] = [door, {**window, "offset": 71}]
    assert client.put(PLAN, json={"revision": 1, "rooms": [triangle]}).status_code == 422
    # The start hinge at offset 432 is 90.4 cm from the west wall. One more
    # centimetre along the sloped edge puts it only 89.6 cm from the wall.
    for revision, reverse in enumerate((False, True), start=1):
        if reverse:
            triangle["vertices"].reverse()
        for position in (445, 433, 432):
            opening = {**door, "offset": position}
            if reverse:
                opening = {"kind": "door", "wall": 0, "offset": 500 - position, "hinge": "end"}
            triangle["openings"] = [opening]
            response = client.put(PLAN, json={"revision": revision, "rooms": [triangle]})
            if position == 432:
                assert response.json()["rooms"] == [triangle]
            else:
                assert response.status_code == 422 and "墙体" in response.json()["detail"]


def test_wall_can_touch_but_not_cut_across_the_opening_arc(client, rooms):
    # Both ends of the notch are outside the arc, but the horizontal span can cross it.
    for y in (89, 90):
        layout = polygon(rooms[0], (0, 0), (400, 0), (400, 300), (250, 300),
                         (250, y), (50, y), (50, 300), (0, 300))
        layout["openings"] = [{"wall": 0, "kind": "door", "offset": 145}]
        response = client.put(PLAN, json={"revision": 0, "rooms": [layout]})
        assert response.status_code == (422 if y == 89 else 200)


def test_true_door_sector_blocks_furniture_but_allows_tangency(client, rooms):
    door = {"wall": "north", "kind": "door", "offset": 145}
    layout = {**room(rooms[0]), "openings": [door]}
    # Hinge (100, 0). (54, 72) is exactly 90 cm from it. A bed covers
    # the entire sweep without any of its four edges entering the interior.
    revision = 0
    for kind, x, y, expected in (
        ("lamp", 174, 92, 200), ("lamp", 173, 92, 422),
        ("lamp", 80, 50, 200), ("lamp", 81, 50, 422),
        ("lamp", 200, 100, 200), ("bed", 145, 100, 422),
    ):
        layout["items"] = [{**LAMP, "kind": kind, "x": x, "y": y}]
        result = client.put(PLAN, json={"revision": revision, "rooms": [layout]})
        assert result.status_code == expected
        if expected == 200:
            revision += 1
        else:
            assert "家具" in result.json()["detail"]


def test_door_sweep_intersections_include_aligned_radii_and_arc_lenses(client, rooms):
    first = {"wall": "north", "kind": "door", "offset": 145}
    layout = {**room(rooms[0]), "items": []}
    revision = 0
    for depth, offset, hinge, expected in (
        (160, 255, "end", 422), (160, 345, "start", 200),  # aligned axes, same or opposite sides
        (179, 255, "end", 422), (180, 255, "end", 200),  # exact tangent
        (150, 246, "start", 422), (150, 245, "start", 200),  # arc-only overlap, then 1 cm farther
    ):
        second = {"wall": "south", "kind": "door", "offset": offset, "hinge": hinge}
        layout.update(depth=depth, openings=[first, second])
        result = client.put(PLAN, json={"revision": revision, "rooms": [layout]})
        assert result.status_code == expected, (depth, offset, hinge, result.json())
        if expected == 200:
            revision += 1
        else:
            assert "门扇开启范围" in result.json()["detail"]


def test_old_blocked_door_loads_until_hinge_repair(client, rooms, database):
    layout = {**room(rooms[0]), "openings": [], "items": [{**LAMP, "x": 120, "y": 100}]}
    client.put(PLAN, json={"revision": 0, "rooms": [layout]}).raise_for_status()
    layout["openings"] = [{"wall": "north", "kind": "door", "offset": 145}]
    with connect(database) as db:
        shape = {key: value for key, value in layout.items() if key not in ("room_id", "items")}
        db.execute("UPDATE floor_rooms SET layout = ?", (json.dumps(shape),))
    old = {"revision": 1, "rooms": [layout]}
    assert client.get(PLAN).json() == old
    assert client.put(PLAN, json=old).status_code == 422
    assert client.get(PLAN).json() == old
    layout["openings"][0]["hinge"] = "end"
    assert client.put(PLAN, json=old).json() == {**old, "revision": 2}
    assert client.get(PLAN).json() == {**old, "revision": 2}


def test_custom_opening_sizes_and_modes_round_trip(client, rooms):
    window = {"wall": "north", "kind": "window"}
    door = {"wall": "north", "kind": "door"}
    openings = [
        {**window, "width": 20, "height": 20, "sill": 430, "offset": 20},
        {**window, "width": 600, "height": 450, "sill": 0, "offset": 340},
        {**door, "door_type": "single", "direction": "out", "hinge": "end",
         "width": 600, "height": 450, "offset": 950},
        {**door, "door_type": "double", "direction": "in", "width": 151, "offset": 1400},
        {**door, "door_type": "sliding", "slide": "end", "width": 200, "offset": 1600},
        {**door, "width": 50, "height": 100, "offset": 1800},
        {"wall": "south", "kind": "door"}, {"wall": "west", "kind": "window"},
    ]
    layout = {**room(rooms[0]), "width": 2000, "height": 450, "items": [], "openings": openings}
    saved = {"revision": 1, "rooms": [layout]}
    assert client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json() == saved
    assert client.get(PLAN).json() == saved
    # Changing the second opening's centre by one cm leaves less than 10 cm.
    invalid = {**layout, "openings": [openings[0], {**openings[1], "offset": 339}]}
    assert client.put(PLAN, json={"revision": 1, "rooms": [invalid]}).status_code == 422
    assert client.get(PLAN).json() == saved


def test_rejects_incompatible_opening_options_and_above_wall_height(client, rooms):
    door = {"wall": "north", "kind": "door"}
    window = {"wall": "north", "kind": "window"}
    sliding = {**door, "door_type": "sliding"}
    double = {**door, "door_type": "double"}
    for opening in (
        {**door, "width": 49}, {**door, "height": 99}, {**door, "height": 281},
        {**door, "sill": 0}, {**door, "slide": "start"}, {**door, "door_type": "folding"},
        {**door, "direction": "up"}, {**double, "hinge": "start"}, {**double, "slide": "start"},
        {**sliding, "hinge": "end"}, {**sliding, "direction": "out"}, {**sliding, "slide": "both"},
        {**window, "width": 19}, {**window, "height": 19}, {**window, "width": 601},
        {**window, "height": 191}, {**window, "sill": 161}, {**window, "sill": -1},
        {**window, "height": 20, "sill": 261}, {**window, "door_type": "single"},
        {**window, "direction": "in"}, {**window, "slide": "end"}, {**window, "sill": True},
        {**door, "width": 90.5}, {**door, "height": "100"}, {**window, "sill": None},
        {**sliding, "slide": None}, {**door, "width": None}, {**window, "height": None},
        {**door, "door_type": None}, {**door, "direction": None},
    ):
        layout = {**room(rooms[0]), "width": 1000, "items": [], "openings": [opening]}
        assert client.put(PLAN, json={"revision": 0, "rooms": [layout]}).status_code == 422, opening
    assert client.get(PLAN).json() == EMPTY


def test_double_leaves_keep_half_centimetres_and_sliding_stays_in_opening(client, rooms):
    door = {"wall": "north", "kind": "door", "width": 151}
    double = {**door, "door_type": "double"}
    sliding = {**door, "door_type": "sliding"}
    revision = 0
    # The double door has two 75.5 cm leaves at x=124.5 and 275.5.
    for opening, x, y, expected in (
        (double, 140, 95, 422), (double, 260, 95, 422), (double, 140, 96, 200),
        (door, 140, 96, 422), ({**double, "direction": "out"}, 140, 95, 200),
        (sliding, 140, 20, 200), ({**sliding, "slide": "end"}, 260, 20, 200),
    ):
        layout = {**room(rooms[0]), "openings": [opening], "items": [{**LAMP, "x": x, "y": y}]}
        response = client.put(PLAN, json={"revision": revision, "rooms": [layout]})
        assert response.status_code == expected, (opening, x, y)
        if expected == 200:
            revision += 1


def test_outward_sweep_checks_neighbour_walls_furniture_and_inward_leaves(client, rooms):
    door = {"wall": "north", "kind": "door", "direction": "out", "offset": 145}
    host = {**room(rooms[0], -50), "y": 250, "openings": [door], "items": []}
    adjacent = {**room(rooms[1], -50), "y": -50, "openings": [], "items": []}
    assert client.put(PLAN, json={"revision": 0, "rooms": [host]}).status_code == 200
    for changes, issue in (
        ({"y": -51}, "墙体"),  # A 1 cm gap moves the wall into the swept area.
        ({"items": [{**LAMP, "x": 120, "y": 191}]}, "家具"),
        ({"openings": [{"kind": "door", "wall": "south", "offset": 255}]}, "门扇开启范围"),
    ):
        for layout in ([host, {**adjacent, **changes}], [{**adjacent, **changes}, host]):
            response = client.put(PLAN, json={"revision": 1, "rooms": layout})
            assert response.status_code == 422 and issue in response.json()["detail"]
    # A collinear wall and a lamp touching the open leaf are both permitted.
    adjacent["items"] = [{**LAMP, "x": 120, "y": 190}]
    saved = client.put(PLAN, json={"revision": 1, "rooms": [host, adjacent]})
    assert saved.json() == {"revision": 2, "rooms": [host, adjacent]}


def test_different_radius_outward_doors_can_intersect_across_a_gap(client, rooms):
    first = {"wall": "north", "kind": "door", "width": 120, "offset": 160, "direction": "out"}
    a = {**room(rooms[0]), "y": 450, "openings": [first], "items": []}
    b = {**room(rooms[1]), "y": 0, "items": []}
    # Across the 150 cm gap only the arcs intersect. The hinge midpoint lies
    # outside the 60 cm leaf. At a horizontal distance of 100 cm they clear.
    for offset, status in ((231, 422), (230, 200)):
        b["openings"] = [{"wall": "south", "kind": "door", "width": 60, "offset": offset, "direction": "out"}]
        response = client.put(PLAN, json={"revision": 0, "rooms": [a, b]})
        assert response.status_code == status


def test_outward_door_can_hit_its_own_concave_wall(client, rooms):
    for x, expected in ((200, 422), (215, 200)):
        layout = polygon(rooms[0], (0, 0), (125, 0), (125, 220), (x, 220), (x, 0),
                         (400, 0), (400, 300), (0, 300))
        layout["openings"] = [{"kind": "door", "wall": 1, "direction": "out"}]
        response = client.put(PLAN, json={"revision": 0, "rooms": [layout]})
        assert response.status_code == expected


def test_sloped_shared_wall_outward_sweep_checks_furniture(client, rooms):
    a = polygon(rooms[0], (0, 0), (400, 0), (0, 300))
    b = polygon(rooms[1], (400, 0), (400, 300), (0, 300))
    a["openings"] = [{"wall": 1, "kind": "door", "direction": "out"}]
    b["items"] = [{**LAMP, "x": 250, "y": 175}]
    response = client.put(PLAN, json={"revision": 0, "rooms": [a, b]})
    assert response.status_code == 422 and "家具" in response.json()["detail"]
    b["items"] = []
    assert client.put(PLAN, json={"revision": 0, "rooms": [a, b]}).status_code == 200


def test_maximum_room_and_double_door_counts(client):
    openings = [
        {"wall": wall, "kind": "door", "door_type": "double", "width": 50, "offset": 35 + i * 60}
        for wall in ("north", "south") for i in range(16)
    ]
    layouts = []
    for i in range(40):
        room_id = client.post(ROOMS, json={"name": f"房间 {i}"}).json()["id"]
        layouts.append({
            **room(room_id), "width": 1000, "x": (i % 10) * 1000 - 5000, "y": (i // 10) * 300,
            "openings": openings, "items": [],
        })
    result = client.put(PLAN, json={"revision": 0, "rooms": layouts})
    assert result.json() == {"revision": 1, "rooms": layouts}


@pytest.mark.parametrize("has_dimensions", [False, True])
def test_upgrade_preserves_legacy_dimensions_binding_and_revision(browser, owner, database, has_dimensions):
    with browser() as client:
        client.post("/api/auth/setup", json=owner).raise_for_status()
        room_id = client.post(ROOMS, json={"name": "书房"}).json()["id"]
        with connect(database) as db:
            db.execute("""INSERT INTO room_bindings (id, kind, target_id, name, room_id)
                          VALUES ('legacy', 'entity', 'desk', '台灯', ?)""", (room_id,))
        layout = room(room_id)
        layout["items"][1] = {**LAMP, "binding_id": "legacy"}
        if has_dimensions:
            layout["items"][1].update(width=19, depth=23, height=191, rotation=37)
        saved = client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json()

    # Simulate the previous schema on the isolated test database with both rows in place.
    with connect(database) as db:
        db.execute("DROP INDEX model_placements")
        db.execute("ALTER TABLE floor_items DROP COLUMN model_id")
        db.execute("DROP TABLE furniture_models")
        missing = ["material", "color"]
        if not has_dimensions:
            missing.extend(["width", "depth", "height"])
        for column in missing:
            db.execute(f"ALTER TABLE floor_items DROP COLUMN {column}")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(initialize, [database, database]))
    with connect(database) as db:
        refs = db.execute("PRAGMA foreign_key_list(floor_items)").fetchall()
        assert any(row["from"] == "model_id" and row["table"] == "furniture_models" for row in refs)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with browser() as upgraded:
        upgraded.post("/api/auth/login", json=owner).raise_for_status()
        assert upgraded.get(PLAN).json() == saved == {"revision": 1, "rooms": [layout]}
        light = {**layout["items"][1], "x": 285, "y": 100, "rotation": 37, "width": 39,
                 "depth": 65, "height": 280, "material": "matte", "color": "#DA38aF"}
        layout["items"][1] = light
        updated = upgraded.put(PLAN, json={"revision": 1, "rooms": [layout]})
        assert updated.json() == {"revision": 2, "rooms": [layout]}
        assert upgraded.put(PLAN, json=saved).status_code == 409
    with browser() as restarted:
        restarted.post("/api/auth/login", json=owner).raise_for_status()
        assert restarted.get(PLAN).json() == updated.json()
        with connect(database) as db:
            db.execute("DELETE FROM room_bindings WHERE id = 'legacy'")
        layout["items"][1] = {**light, "binding_id": None}
        assert restarted.get(PLAN).json() == {"revision": 3, "rooms": [layout]}


def test_item_overrides_are_independent_integer_centimetres(client, rooms):
    layout = {**room(rooms[0]), "openings": [], "items": [
        {**LAMP, "width": 10, "x": 35, "y": 45, "rotation": 359},
        {**LAMP, "depth": 10, "x": 125, "y": 45, "rotation": 1},
        {**LAMP, "height": 10, "x": 220, "y": 45, "rotation": 45},
    ]}
    snapshot = {"revision": 1, "rooms": [layout]}
    assert client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json() == snapshot
    assert client.get(PLAN).json() == snapshot
    item = {**LAMP, "x": 200, "y": 150}
    for change in (
        {"rotation": -1}, {"rotation": 360}, {"rotation": 25.5}, {"rotation": "30"},
        {"width": 9}, {"depth": 9}, {"height": 9}, {"width": 2001}, {"depth": 2001},
        {"height": 451}, {"height": 281}, {"width": True}, {"depth": 61.5}, {"height": "70"},
        {"width": None}, {"depth": None}, {"height": None}, {"x": 120.5}, {"rotation": None},
    ):
        bad = {**layout, "items": [{**item, **change}]}
        assert client.put(PLAN, json={"revision": 1, "rooms": [bad]}).status_code == 422, change
    missing = {**layout, "items": [{k: v for k, v in item.items() if k != "rotation"}]}
    assert client.put(PLAN, json={"revision": 1, "rooms": [missing]}).status_code == 422
    assert client.get(PLAN).json() == snapshot
    largest = {**item, "kind": "bed", "x": 1000, "y": 1000, "rotation": 270,
               "width": 2000, "depth": 2000, "height": 450}
    full = {**layout, "width": 2000, "depth": 2000, "height": 450, "items": [largest]}
    assert client.put(PLAN, json={"revision": 1, "rooms": [full]}).json()["rooms"] == [full]


def test_rotated_furniture_uses_both_sets_of_axes_and_permits_contact(client, rooms):
    table = {**LAMP, "kind": "table", "x": 150, "y": 110, "width": 160, "depth": 20}
    revision = 0
    for a, b, x, y, expected in (
        (45, 45, 150, 139, 200), (45, 45, 150, 138, 422),  # overlapping bounds, distinct footprints
        (45, 315, 150, 110, 422),  # crossing through the middle, no corner inside the other table
        (30, 210, 190, 110, 200), (30, 210, 189, 110, 422),  # exactly touching, then moved 1 cm
        (45, 45, 180, 80, 200), (45, 45, 180, 140, 422),  # clockwise in y-down space
    ):
        pair = [{**table, "rotation": a}, {**table, "rotation": b, "x": x, "y": y}]
        layout = {**room(rooms[0], -200), "items": pair, "openings": []}
        response = client.put(PLAN, json={"revision": revision, "rooms": [layout]})
        assert response.status_code == expected, (a, b, x, y, response.json())
        if expected == 200:
            revision += 1
        else:
            assert "家具不能重叠" in response.json()["detail"]


def test_rotated_item_fits_sloped_wall_and_cannot_bridge_notch(client, rooms):
    triangle = polygon(rooms[0], (0, 0), (300, 0), (0, 300))
    triangle["width"] = 300
    sofa = {**LAMP, "kind": "sofa", "x": 143, "y": 142, "width": 200, "depth": 20, "rotation": 135}
    for bad in ({**sofa, "x": 144}, {**sofa, "rotation": 45}):
        triangle["items"] = [bad]
        assert client.put(PLAN, json={"revision": 0, "rooms": [triangle]}).status_code == 422
    triangle["items"] = [sofa]
    assert client.put(PLAN, json={"revision": 0, "rooms": [triangle]}).json()["rooms"] == [triangle]
    # The centre and all four corners fit. A notch still crosses the right half.
    notched = polygon(rooms[0], (0, 0), (400, 0), (400, 300), (220, 300),
                      (220, 150), (180, 150), (180, 300), (0, 300))
    notched["items"] = [{**sofa, "x": 140, "y": 220, "rotation": 30}]
    assert client.put(PLAN, json={"revision": 1, "rooms": [notched]}).status_code == 422
    notched["items"][0]["width"] = 60
    assert client.put(PLAN, json={"revision": 1, "rooms": [notched]}).status_code == 200


def test_outward_door_uses_neighbour_rotated_edges_not_bounding_box(client, rooms):
    door = {"wall": "north", "kind": "door", "direction": "out", "offset": 145}
    host = {**room(rooms[0], -50), "y": 250, "openings": [door], "items": []}
    adjacent = {**room(rooms[1], -50), "y": -50, "openings": []}
    table = {**LAMP, "kind": "table", "x": 170, "width": 120, "depth": 20}
    for y, angle, expected in ((230, 45, 422), (228, 315, 422), (228, 45, 200)):
        adjacent["items"] = [{**table, "y": y, "rotation": angle}]
        response = client.put(PLAN, json={"revision": 0, "rooms": [host, adjacent]})
        assert response.status_code == expected
        if expected == 422:
            assert "门扇开启时与家具相撞" in response.json()["detail"]


def test_model_library_and_independent_appearance_overrides(client, rooms):
    kinds = (
        "sofa", "bed", "table", "lamp", "armchair", "ottoman", "bench", "chair",
        "coffee_table", "desk", "nightstand", "dresser", "wardrobe", "bookcase", "tv_console", "single_bed",
    )
    materials = ("fabric", "leather", "wood", "metal", "stone", "matte")
    items = []
    for i, kind in enumerate(kinds):
        item = {"kind": kind, "x": 150 + 300 * (i % 4), "y": 150 + 300 * (i // 4),
                "rotation": i * 21, "binding_id": None}
        # Each row includes default, material only, colour only and both.
        if i % 2:
            item["material"] = materials[(i // 2) % len(materials)]
        if i % 4 >= 2:
            item["color"] = "#aB900F"
        items.append(item)
    layout = {**room(rooms[0]), "width": 1200, "depth": 1200, "openings": [], "items": items}
    saved = client.put(PLAN, json={"revision": 0, "rooms": [layout]})
    assert saved.json() == client.get(PLAN).json() == {"revision": 1, "rooms": [layout]}
    for item in items:
        item.pop("material", None)
        item.pop("color", None)
    reset = client.put(PLAN, json={"revision": 1, "rooms": [layout]})
    assert reset.json() == client.get(PLAN).json() == {"revision": 2, "rooms": [layout]}


def test_invalid_model_or_appearance_rejected_atomically(client, rooms):
    desk = {**LAMP, "kind": "desk", "x": 100, "y": 90, "material": "wood", "color": "#000000"}
    layout = {**room(rooms[0]), "openings": [], "items": [desk]}
    saved = client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json()
    assert saved == {"revision": 1, "rooms": [layout]}
    for change in (
        {"kind": "custom"}, {"kind": "Armchair"}, {"texture": "wall.png"},
        {"material": "plastic"}, {"material": "Wood"}, {"material": ""}, {"material": True},
        {"material": None}, {"color": None}, {"color": 123456}, {"color": ["#abcdef"]},
        {"color": "#aaa"}, {"color": "#11223344"}, {"color": "abcdef"}, {"color": "#12x345"},
        {"color": " #aabbcc"}, {"color": "#ffffff\n"}, {"color": "rgb(10,20,30)"}, {"color": "url(abc)"},
    ):
        invalid = {**layout, "items": [{**desk, **change}]}
        data = {"revision": 1, "rooms": [room(rooms[1], 400), invalid]}
        assert client.put(PLAN, json=data).status_code == 422, change
    assert client.get(PLAN).json() == saved


def test_new_models_use_rotated_default_dimensions_even_with_materials(client, rooms):
    # The 160 × 60 cm wardrobe rotated 90° touches the west wall at x=30.
    wardrobe = {**LAMP, "kind": "wardrobe", "x": 30, "y": 80, "rotation": 90, "material": "metal"}
    bed = {**LAMP, "kind": "single_bed", "x": 110, "y": 100, "color": "#ffffff"}
    layout = {**room(rooms[0]), "height": 220, "openings": [], "items": [wardrobe, bed]}
    saved = client.put(PLAN, json={"revision": 0, "rooms": [layout]}).json()
    assert saved == {"revision": 1, "rooms": [layout]}
    for pair in (
        [{**wardrobe, "x": 29}, bed], [wardrobe, {**bed, "x": 109}],
        [wardrobe, {**bed, "height": 221}], [{**wardrobe, "depth": 61}, bed],
    ):
        invalid = {**layout, "items": pair}
        assert client.put(PLAN, json={"revision": 1, "rooms": [invalid]}).status_code == 422
    assert client.get(PLAN).json() == saved
