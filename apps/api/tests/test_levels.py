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
    assert client.get(LEGACY + "?version=3").status_code == 422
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
