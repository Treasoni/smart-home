"""Whole-home plan contract and migration from the single-level schema."""

import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.database import connect, initialize
from test_models import triangle, upload as upload_model
from test_textures import image, upload as upload_texture

LEGACY = "/api/floor-plan"
PLAN = LEGACY + "?version=2"
VISIBLE = LEGACY + "/visible"
ROOMS = "/api/rooms"
GROUND = {"id": "ground", "name": "1F", "elevation": 0, "rooms": []}
UPPER = {"id": "upper", "name": "2F", "elevation": 320, "rooms": []}
BASEMENT = {"id": "lower", "name": "B1", "elevation": -300, "rooms": []}


def room(client, name):
    room_id = client.post(ROOMS, json={"name": name}).json()["id"]
    return {
        "room_id": room_id, "x": 0, "y": 0, "width": 400, "depth": 300, "height": 280,
        "openings": [{"wall": "north", "kind": "door", "direction": "out"}], "items": [],
    }


def grant_control(client, room_id):
    account = {"username": "家人", "password": secrets.token_urlsafe(16)}
    user = client.post("/api/users", json=account).json()
    client.patch(f"/api/users/{user['id']}/room-permissions", json={
        "changes": [{"room_id": room_id, "previous": "none", "access": "control"}],
    }).raise_for_status()
    return account


def visible_level(index, *rooms):
    return {"id": f"view-{index}", "name": f"楼层 {index}", "elevation": (index - 1) * 300, "rooms": list(rooms)}


def test_visible_plan_is_empty_for_no_placed_grants_and_never_grants_edit_access(client, browser):
    first = room(client, "客厅")
    second = room(client, "书房")
    empty = {"levels": []}
    assert client.get(VISIBLE).json() == empty
    guest = browser()
    assert guest.get(VISIBLE).status_code == 401
    guest.post("/api/auth/login", json=grant_control(client, first["room_id"])).raise_for_status()
    client.put(PLAN, json={"revision": 0, "levels": [{**GROUND, "rooms": [second]}, UPPER]}).raise_for_status()
    response = guest.get(VISIBLE)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == empty
    assert client.get(VISIBLE).json() == {"levels": [visible_level(1, second)]}
    assert guest.get(PLAN).status_code == guest.get(LEGACY).status_code == 403
    assert guest.put(VISIBLE, json=empty).status_code == 405
    assert guest.get(f"{LEGACY}/rooms/{first['room_id']}").status_code == 404


def test_visible_plan_keeps_relative_layout_and_recomputes_aliases_after_revocation(client, browser):
    first = {**room(client, "客厅"), "x": 1213, "y": -673}
    second = {**room(client, "书房"), "x": 813, "y": 119}
    third = {**room(client, "卧室"), "x": -105, "y": 71}
    hidden = {**room(client, "储藏室"), "x": -2600, "y": -1700}
    private = room(client, "私密楼层")
    levels = [
        {**BASEMENT, "name": "隐藏真实名称", "rooms": [first, hidden, second]},
        {**GROUND, "rooms": [private]},
        {**UPPER, "rooms": [third]},
    ]
    client.put(PLAN, json={"revision": 0, "levels": levels}).raise_for_status()
    account = {"username": "访客", "password": secrets.token_urlsafe(16)}
    user = client.post("/api/users", json=account).json()

    def grant(layout, previous, access):
        client.patch(f"/api/users/{user['id']}/room-permissions", json={
            "changes": [{"room_id": layout["room_id"], "previous": previous, "access": access}],
        }).raise_for_status()

    guest = browser()
    guest.post("/api/auth/login", json=account).raise_for_status()
    assert guest.get(VISIBLE).json() == {"levels": []}
    grant(third, "none", "view")
    grant(first, "none", "control")
    grant(second, "none", "view")
    upper = {**third, "x": 0, "y": 0}
    expected = {"levels": [
        visible_level(1, {**first, "x": 400, "y": 0}, {**second, "x": 0, "y": 792}),
        visible_level(2, upper),
    ]}
    assert guest.get(VISIBLE).json() == expected
    # A hidden edit must not affect ordering, local coordinates or any revision in the projection.
    hidden.update(x=1700, y=1700)
    levels[1]["name"] = "私有"
    client.put(PLAN, json={"revision": 1, "levels": levels}).raise_for_status()
    assert guest.get(VISIBLE).json() == expected
    grant(second, "view", "none")
    assert guest.get(VISIBLE).json() == {"levels": [
        visible_level(1, {**first, "x": 0, "y": 0}), visible_level(2, upper),
    ]}
    grant(first, "control", "none")
    assert guest.get(VISIBLE).json() == {"levels": [visible_level(1, upper)]}
    grant(third, "view", "none")
    assert guest.get(VISIBLE).json() == {"levels": []}
    assert client.get(PLAN).json() == {"revision": 2, "levels": levels}


def test_visible_plan_supports_full_coordinate_span_without_relaxing_editor_limits(client):
    first = {**room(client, "西北角"), "x": -5000, "y": -5000}
    second = {**room(client, "东南角"), "x": 5000, "y": 5000}
    client.put(LEGACY, json={"revision": 0, "rooms": [first, second]}).raise_for_status()
    view = visible_level(1, {**first, "x": 0, "y": 0}, {**second, "x": 10000, "y": 10000})
    assert client.get(VISIBLE).json() == {"levels": [view]}
    assert client.put(LEGACY, json={"revision": 1, "rooms": view["rooms"]}).status_code == 422


def test_visible_plan_redacts_assets_and_only_exposes_own_lamp_bindings(client, browser, database):
    first, other = room(client, "主卧"), room(client, "次卧")
    room_id = first["room_id"]
    account = grant_control(client, room_id)
    with connect(database) as db:
        db.execute("""INSERT INTO room_bindings (id, kind, target_id, name, room_id)
                      VALUES ('desk', 'entity', 'registry-id', '台灯', ?)""", (room_id,))
    model = upload_model(client, triangle()).json()
    texture = upload_texture(client, image()).json()
    lamp = {"kind": "lamp", "x": 45, "y": 40, "rotation": 0, "binding_id": "desk"}
    custom = {"kind": "custom", "x": 200, "y": 125, "rotation": 15,
              "width": 70, "depth": 60, "height": 85, "binding_id": None}
    first["items"] = [lamp, {**custom, "model_id": model["id"]}]
    finish = {"material": "texture", "texture_id": texture["id"], "color": "#cbdafe"}
    first["surfaces"] = {
        "floor": finish, "ceiling": finish, "walls": {"material": "brick"},
        "overrides": [{"wall": "west", "finish": finish}],
    }
    client.put(LEGACY, json={"revision": 0, "rooms": [first]}).raise_for_status()
    guest = browser()
    guest.post("/api/auth/login", json=account).raise_for_status()
    plain = {"material": "paint", "color": finish["color"]}
    projected = {**first, "items": [lamp, custom], "surfaces": {
        "floor": plain, "ceiling": plain, "walls": {"material": "brick"},
        "overrides": [{"wall": "west", "finish": plain}],
    }}
    assert guest.get(VISIBLE).json() == {"levels": [visible_level(1, projected)]}
    for asset in (f"/api/models/{model['id']}/file", f"/api/textures/{texture['id']}/file"):
        assert guest.get(asset).status_code == 403
    assert client.get(LEGACY).json()["rooms"] == [first]
    # Simulate a stale placement whose binding already belongs to another room.
    with connect(database) as db:
        db.execute("UPDATE room_bindings SET room_id = ? WHERE id = 'desk'", (other["room_id"],))
    assert guest.get(VISIBLE).json()["levels"][0]["rooms"][0]["items"][0]["binding_id"] is None


def test_upgrade_preserves_plan_permissions_bindings_and_assets(browser, owner, database):
    with browser() as client:
        client.post("/api/auth/setup", json=owner).raise_for_status()
        first = room(client, "客厅")
        second = {**room(client, "书房"), "x": 400}
        room_id = first["room_id"]
        account = grant_control(client, room_id)
        with connect(database) as db:
            db.execute("""INSERT INTO room_bindings (id, kind, target_id, name, room_id)
                          VALUES ('desk', 'entity', 'desk', '台灯', ?)""", (room_id,))
        model = upload_model(client, triangle()).json()
        texture = upload_texture(client, image()).json()
        first["items"] = [
            {"kind": "lamp", "x": 50, "y": 40, "rotation": 0, "binding_id": "desk"},
            {"kind": "custom", "model_id": model["id"], "x": 200, "y": 100, "rotation": 15,
             "width": 70, "depth": 60, "height": 85, "binding_id": None},
        ]
        first["surfaces"] = {"floor": {"material": "texture", "texture_id": texture["id"], "offset_x": -25}}
        layouts = [second, first]
        old = {"revision": 1, "rooms": layouts}
        assert client.put(LEGACY, json={"revision": 0, "rooms": layouts}).json() == old

    # Recreate the pre-level schema on the private test database with real child rows in place.
    with connect(database) as db:
        db.execute("ALTER TABLE floor_rooms DROP COLUMN level_id")
        db.execute("DROP TABLE floor_levels")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(initialize, [database, database]))
    with connect(database) as db:
        refs = db.execute("PRAGMA foreign_key_list(floor_rooms)").fetchall()
        assert any(r["from"] == "level_id" and r["table"] == "floor_levels" for r in refs)
        for level in (None, "missing"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("UPDATE floor_rooms SET level_id = ?", (level,))
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with browser() as upgraded:
        upgraded.post("/api/auth/login", json=owner).raise_for_status()
        assert upgraded.get(LEGACY).json() == old
        assert upgraded.get(PLAN).json() == {"revision": 1, "levels": [{**GROUND, "rooms": layouts}]}
        levels = [{**GROUND, "name": "首层", "rooms": [second]}, {**UPPER, "rooms": [first]}]
        assert upgraded.put(PLAN, json={"revision": 1, "levels": levels}).json() == {"revision": 2, "levels": levels}
    with browser() as restarted:
        restarted.post("/api/auth/login", json=owner).raise_for_status()
        assert restarted.get(PLAN).json() == {"revision": 2, "levels": levels}
        assert restarted.get("/api/models").json() == [{**model, "uses": 1}]
        assert restarted.get("/api/textures").json() == [{**texture, "uses": 1}]
        with connect(database) as db:
            db.execute("DELETE FROM room_bindings WHERE id = 'desk'")
        first["items"][0]["binding_id"] = None
        assert restarted.get(PLAN).json() == {"revision": 3, "levels": levels}
        restarted.post("/api/auth/logout").raise_for_status()
        restarted.post("/api/auth/login", json=account).raise_for_status()
        visible, = restarted.get(ROOMS).json()
        assert visible["id"] == room_id and visible["access"] == "control"


def test_level_metadata_and_versions_are_strict(client):
    empty = {"revision": 0, "levels": [GROUND]}
    assert client.get(PLAN).json() == empty
    assert client.get(LEGACY + "?version=4").status_code == 422
    assert client.put(LEGACY, json=empty).status_code == 422
    assert client.put(PLAN, json={"revision": 0, "rooms": []}).status_code == 422
    for change in (
        {"id": "ground"}, {"id": ""}, {"id": "a/b"}, {"id": "a" * 65},
        {"name": " 1f "}, {"name": "   "}, {"name": "楼" * 21},
        {"elevation": 0}, {"elevation": 30001}, {"elevation": -30001},
        {"elevation": 3.5}, {"elevation": False}, {"elevation": "320"}, {"unexpected": 1},
    ):
        data = {"revision": 0, "levels": [GROUND, {**UPPER, **change}]}
        assert client.put(PLAN, json=data).status_code == 422, change
    levels = [GROUND] + [{**UPPER, "name": f"{i}F", "id": str(i), "elevation": i * 300} for i in range(2, 34)]
    for invalid in ([], [UPPER], [{**GROUND, "elevation": 1}], levels):
        assert client.put(PLAN, json={"revision": 0, "levels": invalid}).status_code == 422
    assert client.get(PLAN).json() == empty
    assert client.put(PLAN, json={"revision": 0, "levels": levels[:32]}).status_code == 200


def test_same_coordinates_and_door_sweeps_across_storeys_only(client):
    first, second = room(client, "一楼"), room(client, "二楼")
    ground = {**GROUND, "rooms": [first]}
    upper = {**UPPER, "rooms": [second]}
    # Identical rooms and exterior door arcs may be stacked vertically.
    saved = {"revision": 1, "levels": [BASEMENT, ground, upper]}
    data = {"revision": 0, "levels": [{**upper, "name": " 2F "}, ground, BASEMENT]}
    assert client.put(PLAN, json=data).json() == saved
    assert client.get(LEGACY).status_code == 409
    assert client.put(LEGACY, json={"revision": 1, "rooms": [second]}).status_code == 409
    assert client.put(PLAN, json=data).status_code == 409
    for levels in (
        [BASEMENT, ground, {**upper, "rooms": [second, {**first, "x": 400}]}],
        [BASEMENT, {**ground, "rooms": [first, second]}, UPPER],
    ):
        assert client.put(PLAN, json={"revision": 1, "levels": levels}).status_code == 422
    assert client.get(PLAN).json() == saved
    edited = {**upper, "name": "书房层", "elevation": 350, "rooms": [{**second, "width": 450}]}
    changed = {"revision": 2, "levels": [BASEMENT, ground, edited]}
    assert client.put(PLAN, json={**changed, "revision": 1}).json() == changed
    assert client.get(PLAN).json() == changed
    client.delete(f"{ROOMS}/{second['room_id']}").raise_for_status()
    assert client.get(PLAN).json() == {"revision": 3, "levels": [BASEMENT, ground, {**edited, "rooms": []}]}
    assert client.put(PLAN, json=changed).status_code == 409


def test_device_binding_cannot_be_reused_upstairs(client, database):
    first, second = room(client, "客厅"), room(client, "卧室")
    with connect(database) as db:
        db.execute("""INSERT INTO room_bindings (id, kind, target_id, name, room_id)
                      VALUES ('lamp', 'entity', 'standing', '落地灯', ?)""", (first["room_id"],))
    lamp = {"kind": "lamp", "x": 50, "y": 40, "rotation": 0, "binding_id": "lamp"}
    ground = {**GROUND, "rooms": [{**first, "items": [lamp]}]}
    upstairs = {**UPPER, "rooms": [{**second, "items": [lamp]}]}
    assert client.put(PLAN, json={"revision": 0, "levels": [ground, upstairs]}).status_code == 422
    assert client.put(PLAN, json={"revision": 0, "levels": [GROUND, upstairs]}).status_code == 409
    assert client.get(PLAN).json() == {"revision": 0, "levels": [GROUND]}


def test_concurrent_writes_share_one_revision_even_on_different_levels(client, browser, owner):
    other = browser()
    other.post("/api/auth/login", json=owner).raise_for_status()
    data = {"revision": 0, "levels": [GROUND, UPPER]}
    assert client.put(PLAN, json=data).status_code == 200
    edits = [[{**GROUND, "name": "一楼"}, UPPER], [GROUND, {**UPPER, "name": "二楼"}]]
    with ThreadPoolExecutor(2) as pool:
        writes = [pool.submit(actor.put, PLAN, json={"revision": 1, "levels": levels})
                  for actor, levels in zip((client, other), edits)]
        success, stale = sorted((w.result() for w in writes), key=lambda result: result.status_code)
    assert (success.status_code, stale.status_code) == (200, 409)
    assert success.json()["revision"] == 2 and success.json()["levels"] in edits
    assert client.get(PLAN).json() == success.json()


def test_explicit_removal_and_nonempty_level_protection(client):
    first, second = room(client, "客厅"), room(client, "卧室")
    ground = {**GROUND, "rooms": [first]}
    upper = {**UPPER, "rooms": [second]}
    saved = {"revision": 1, "levels": [BASEMENT, ground, upper]}
    assert client.put(PLAN, json={**saved, "revision": 0}).json() == saved
    remove_room = [second["room_id"]]
    for change in (
        {"levels": [ground, upper]},
        {"levels": [BASEMENT, ground, UPPER]},
        {"levels": [BASEMENT, ground], "removed_level_ids": ["upper"], "removed_room_ids": remove_room},
        {"removed_level_ids": ["lower"]}, {"removed_room_ids": remove_room},
        {"levels": [ground, upper], "removed_level_ids": ["lower", "lower"]},
        {"levels": [BASEMENT, ground, UPPER], "removed_room_ids": [first["room_id"]]},
    ):
        assert client.put(PLAN, json={**saved, **change}).status_code == 422, change
        assert client.get(PLAN).json() == saved
    cleared = {"revision": 2, "levels": [BASEMENT, ground, UPPER]}
    assert client.put(PLAN, json={**cleared, "revision": 1, "removed_room_ids": remove_room}).json() == cleared
    assert client.get(f"{ROOMS}/{second['room_id']}").status_code == 200
    single = {"revision": 3, "levels": [ground]}
    assert client.put(PLAN, json={**single, "revision": 2, "removed_level_ids": ["upper", "lower"]}).json() == single
    assert client.get(LEGACY).json() == {"revision": 3, "rooms": [first]}


def test_room_count_is_shared_between_levels(client):
    rooms = [{**room(client, f"房间{i}"), "x": (i % 5) * 500, "y": (i // 5) * 500} for i in range(41)]
    ground = {**GROUND, "rooms": rooms[:20]}
    upper = {**UPPER, "rooms": rooms[20:]}
    assert client.put(PLAN, json={"revision": 0, "levels": [ground, upper]}).status_code == 422
    upper["rooms"].pop()
    assert client.put(PLAN, json={"revision": 0, "levels": [ground, upper]}).status_code == 200


def test_members_cannot_learn_level_names_or_overwrite_building(client, browser):
    private = room(client, "书房")
    member = grant_control(client, private["room_id"])
    upper = {**UPPER, "name": "阁楼", "rooms": [private]}
    saved = client.put(PLAN, json={"revision": 0, "levels": [GROUND, upper]}).json()
    assert client.get(PLAN).headers["cache-control"] == "no-store"
    guest = browser()
    for status in (401, 403):
        if status == 403:
            guest.post("/api/auth/login", json=member).raise_for_status()
        for path in (LEGACY, PLAN):
            data = saved if path == PLAN else {"revision": 1, "rooms": []}
            for result in (guest.get(path), guest.put(path, json=data)):
                assert result.status_code == status
                assert private["room_id"] not in result.text and "阁楼" not in result.text
    assert client.get(PLAN).json() == saved
