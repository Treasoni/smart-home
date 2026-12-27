"""Structure references, world-space clearance and room-scoped projection."""

import secrets
import sqlite3

import pytest

from app.database import connect, initialize
from test_levels import BASEMENT, GROUND, LEGACY, PLAN, ROOMS, UPPER, VISIBLE, room


def layout(client, name, **changes):
    return {**room(client, name), "width": 600, "depth": 600, "openings": [], **changes}


def link(first, second, kind="stairs", **changes):
    return {
        "id": "staircase", "kind": kind, "upper_level_id": "upper",
        "lower_room_id": first["room_id"], "upper_room_id": second["room_id"],
        "x": 100, "y": 100, "width": 300, "depth": 100,
        **({"direction": "east"} if kind == "stairs" else {}), **changes,
    }


def building(first, second, *links, revision=0):
    return {"revision": revision, "levels": [
        {**GROUND, "rooms": [first], **({"structures": list(links)} if links else {})},
        {**UPPER, "rooms": [second]},
    ]}


def lamp(x, y):
    return {"kind": "lamp", "x": x, "y": y, "rotation": 45, "binding_id": None}


def test_structure_roundtrip_and_reference_protection(client, database):
    first, second = layout(client, "客厅"), layout(client, "二楼")
    stairs = link(first, second)
    hole = link(first, second, "opening", id="hole", x=460, width=30, depth=30)
    void = link(first, second, "void", id="double-height", y=210, width=360, depth=320)
    plan = building(first, second, hole, stairs, void)
    saved = {**plan, "revision": 1}
    assert client.put(PLAN, json={**plan, "levels": plan["levels"][::-1]}).json() == saved
    initialize(database)
    assert client.get(PLAN).json() == saved
    assert client.get(LEGACY).status_code == 409
    assert client.put(PLAN, json=plan).status_code == 409
    for endpoint in (first, second):
        assert client.delete(f"{ROOMS}/{endpoint['room_id']}").status_code == 409
        with connect(database) as db, pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM floor_rooms WHERE room_id = ?", (endpoint["room_id"],))
    cleared = building(first, second, revision=1)
    for removed in ([], ["hole"], ["hole", "staircase", "double-height", "hole"]):
        assert client.put(PLAN, json={**cleared, "removed_structure_ids": removed}).status_code == 422
    assert client.get(PLAN).json() == saved
    removed = ["hole", "double-height", "staircase"]
    assert client.put(PLAN, json={**cleared, "removed_structure_ids": removed}).json() == {**cleared, "revision": 2}
    assert client.delete(f"{ROOMS}/{first['room_id']}").status_code == 204
    assert client.get(PLAN).json()["revision"] == 3
    with connect(database) as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_invalid_structure_fields_and_endpoints_are_atomic(client):
    first, second = layout(client, "一楼"), layout(client, "阁楼")
    stairs = link(first, second)
    hole = link(first, second, "opening", width=60)
    invalid = [
        {**stairs, "id": ""}, {**stairs, "id": "abc/def"}, {**stairs, "x": "10"},
        {**stairs, "y": True}, {**stairs, "width": 255}, {**stairs, "depth": 69},
        {**stairs, "direction": None}, {**stairs, "direction": "vertical"},
        {k: v for k, v in stairs.items() if k != "direction"},
        {**stairs, "lower_room_id": second["room_id"]}, {**stairs, "upper_room_id": first["room_id"]},
        {**stairs, "upper_level_id": "ground"}, {**stairs, "upper_level_id": "missing"},
        {**hole, "kind": "void"}, {**hole, "direction": "west"}, {**hole, "direction": None},
        {**hole, "depth": 29}, {**hole, "upper_x": 123}, {**hole, "kind": "fake"},
    ]
    for bad in invalid:
        assert client.put(PLAN, json=building(first, second, bad)).status_code == 422, bad
    assert client.put(PLAN, json=building(first, second, hole, {**hole, "y": 420})).status_code == 422
    for rise in (294, 601, -320):
        plan = building(first, second, hole)
        plan["levels"][1]["elevation"] = rise
        assert client.put(PLAN, json=plan).status_code == 422
    plan = building(first, second, stairs)
    plan["levels"].append({**BASEMENT, "elevation": 100})
    assert client.put(PLAN, json=plan).status_code == 422
    plan["levels"].pop()
    plan["levels"][1]["structures"] = plan["levels"][0].pop("structures")
    assert client.put(PLAN, json=plan).status_code == 422
    assert client.get(PLAN).json() == {"revision": 0, "levels": [GROUND]}


@pytest.mark.parametrize("direction", ["east", "west", "north", "south"])
def test_landings_and_rotated_furniture_on_both_levels(client, direction):
    first, second = layout(client, "下层"), layout(client, "上层")
    along_x = direction in ("east", "west")
    stairs = link(first, second, direction=direction, x=160, y=160,
                  width=256 if along_x else 70, depth=70 if along_x else 256)
    start, finish = (130, 446) if direction in ("east", "south") else (446, 130)

    def at(n):
        return lamp(n, 195) if along_x else lamp(195, n)

    for lower, upper in (([at(start)], []), ([], [at(finish)])):
        data = building({**first, "items": lower}, {**second, "items": upper}, stairs)
        assert client.put(PLAN, json=data).status_code == 422
    valid = building({**first, "items": [at(finish)]}, {**second, "items": [at(start)]}, stairs)
    assert client.put(PLAN, json=valid).status_code == 200


def test_opening_checks_concave_notch_and_separate_origins(client):
    first = layout(client, "下层", x=-50, y=-120)
    notch = [(0, 0), (220, 0), (220, 200), (260, 200), (260, 0), (600, 0), (600, 600), (0, 600)]
    second = layout(client, "上层", x=-20, y=-100, vertices=[{"x": x, "y": y} for x, y in notch])
    for y in (50, 109):
        # The notch enters either the opening or its ten-centimetre margin.
        hole = link(first, second, "opening", y=y)
        assert client.put(PLAN, json=building(first, second, hole)).status_code == 422
    hole = link(first, second, "opening", y=110)
    assert client.put(PLAN, json=building(first, second, hole)).status_code == 200


def test_opening_and_landing_conflicts_include_outward_neighbour_door(client):
    first, second = layout(client, "一楼"), layout(client, "二楼")
    neighbour = layout(client, "相邻房间", x=-600, openings=[
        {"kind": "door", "wall": "east", "offset": 150, "direction": "out"},
    ])
    stairs = link(first, second)
    hole = link(first, second, "opening", x=50)
    for entry, index in ((stairs, 0), (hole, 1)):
        data = building(first, second, entry)
        data["levels"][index]["rooms"].append(neighbour)
        assert "门扇" in client.put(PLAN, json=data).json()["detail"]
    invalid = building(first, {**second, "items": [lamp(100, 150)]}, hole)
    assert client.put(PLAN, json=invalid).status_code == 422
    valid = building({**first, "items": [lamp(100, 150)]}, second, hole)
    assert client.put(PLAN, json=valid).status_code == 200


def test_structure_spacing_and_continuous_void(client):
    first, second, third = (layout(client, name) for name in ("负一层", "客厅", "上层"))
    base = link(first, second, "void", id="base", upper_level_id="ground")
    top = link(second, third, "void", id="top")
    landing = link(second, third, x=200, y=400)
    for next_link in ({**top, "width": 250}, {**top, "kind": "opening"}, {**top, "y": 209}, {**top, "id": "base"}):
        data = building(second, third, next_link)
        data["levels"].append({**BASEMENT, "rooms": [first], "structures": [base]})
        assert client.put(PLAN, json=data).status_code == 422
    conflict = link(second, third, "opening", id="hole", x=100, y=410, width=41)
    assert client.put(PLAN, json=building(second, third, conflict, landing)).status_code == 422
    data = building(second, third, top, {**conflict, "width": 40}, landing)
    data["levels"].insert(0, {**BASEMENT, "rooms": [first], "structures": [base]})
    assert client.put(PLAN, json=data).json() == {**data, "revision": 1}


def test_structure_limit_is_for_the_whole_building(client):
    first, second, third = (layout(client, name) for name in ("地下室", "楼下", "楼上"))
    links = [
        link(second, third, "opening", id=f"hole-{i}", x=10 + i % 8 * 40, y=10 + i // 8 * 40,
             width=30, depth=30)
        for i in range(64)
    ]
    data = building(second, third, *links)
    extra = link(first, second, "opening", upper_level_id="ground", x=400, width=80)
    data["levels"].insert(0, {**BASEMENT, "rooms": [first], "structures": [extra]})
    assert client.put(PLAN, json=data).status_code == 422
    data["levels"][1]["structures"].pop()
    assert client.put(PLAN, json=data).json() == {**data, "revision": 1}
    assert client.get(PLAN).json() == {**data, "revision": 1}


def test_visible_structure_requires_both_grants_and_projects_each_endpoint(client, browser):
    first = layout(client, "下层", x=5000, y=5000)
    second = layout(client, "上层", x=4900, y=4850)
    west = layout(client, "下层西侧", x=-5000, y=-5000)
    hidden = layout(client, "上层隐藏", x=-5000, y=-5000)
    stairs = link(first, second, x=5100, y=5100, id="private-id")
    other = link(west, hidden, "opening", x=-4800, y=-4800, id="secret-id")
    data = building(first, second, other, stairs)
    data["levels"][0]["rooms"].append(west)
    data["levels"][1]["rooms"].append(hidden)
    client.put(PLAN, json=data).raise_for_status()
    account = {"username": "家人", "password": secrets.token_urlsafe(16)}
    user = client.post("/api/users", json=account).json()
    guest = browser()
    guest.post("/api/auth/login", json=account).raise_for_status()

    def grant(target, previous="none", access="view"):
        client.patch(f"/api/users/{user['id']}/room-permissions", json={
            "changes": [{"room_id": target["room_id"], "previous": previous, "access": access}],
        }).raise_for_status()

    grant(first, access="control")
    grant(west)
    result = guest.get(VISIBLE)
    assert "structures" not in result.text and second["room_id"] not in result.text
    grant(second)
    result = guest.get(VISIBLE)
    assert hidden["room_id"] not in result.text and "private-id" not in result.text and "secret-id" not in result.text
    lower, upper = result.json()["levels"]
    assert upper["elevation"] == 300 and "structures" not in upper
    assert lower["structures"] == [{
        **stairs, "id": "view-1-link-1", "upper_level_id": "view-2",
        "x": 10100, "y": 10100, "upper_x": 200, "upper_y": 250,
    }]
    grant(first, "control", "none")
    assert "structures" not in guest.get(VISIBLE).text
    assert guest.get(PLAN).status_code == 403
