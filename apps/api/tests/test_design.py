"""Whole-level editing, derived shared walls, and the version 3 save barrier."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app import ha, ha_client, ha_events
from app.database import connect, initialize
from test_levels import GROUND, LEGACY, PLAN, ROOMS, UPPER, VISIBLE, room
from test_structures import link

DESIGN = LEGACY + "?version=3"
RESTORE = LEGACY + "/restore"


def area(key, x, y=0, width=300, depth=300, **fields):
    return {"room_id": key, "x": x, "y": y, "width": width, "depth": depth, "height": 280,
            "openings": [], "items": [], **fields}


def draft(*rooms, revision=0, **fields):
    return {"revision": revision, "levels": [{**GROUND, "rooms": list(rooms)}], **fields}


def item(x=50, y=50, kind="lamp", binding=None):
    return {"kind": kind, "x": x, "y": y, "rotation": 0, "binding_id": binding}


@pytest.fixture
def pair(client):
    living = room(client, "客厅")["room_id"]
    dining = room(client, "餐厅")["room_id"]
    return area(living, 0), area(dining, 300)


def test_whole_floor_save_is_atomic_and_retains_geometry(client, database):
    ids = [str(uuid4()) for _ in range(3)]
    names = [{"id": key, "name": name} for key, name in zip(ids, ("客厅", "餐厅", "卧室"))]
    # 7 x 6 m. A shared wall with two shorter neighbors on its east side.
    living = area(ids[0], 0, width=400, depth=600, items=[item(285, 450, "table")],
                  openings=[{"kind": "door", "wall": "east", "offset": 150},
                            {"kind": "passage", "wall": "east", "offset": 450, "width": 120}])
    dining, bedroom = area(ids[1], 400), area(ids[2], 400, 300)
    initial = client.get(DESIGN).json()
    assert initial == draft(converted=False, has_backup=False)
    for bad in (names[:2], names + [names[0]]):
        assert client.put(DESIGN, json=draft(living, dining, bedroom, new_rooms=bad)).status_code == 409
    duplicate = [*names[:2], {**names[2], "name": "客厅"}]
    assert client.put(DESIGN, json=draft(living, dining, bedroom, new_rooms=duplicate)).status_code == 422
    invalid = {**living, "openings": [{"kind": "passage", "wall": "east", "offset": 300}]}
    assert client.put(DESIGN, json=draft(invalid, dining, bedroom, new_rooms=names)).status_code == 422
    assert client.get(ROOMS).json() == [] and client.get(DESIGN).json() == initial
    result = client.put(DESIGN, json=draft(living, dining, bedroom, new_rooms=names))
    assert result.json() == draft(living, dining, bedroom, revision=1, converted=True, has_backup=False)
    assert [r["id"] for r in client.get(ROOMS).json()] == ids
    assert client.post(RESTORE, json={"revision": 1}).status_code == 404
    # Move the divider 30 cm, with no change to furniture coordinates.
    living.update(width=370)
    dining.update(x=370, width=330)
    bedroom.update(x=370, width=330)
    saved = client.put(DESIGN, json=draft(living, dining, bedroom, revision=1))
    assert saved.json() == draft(living, dining, bedroom, revision=2, converted=True, has_backup=False)
    initialize(database)
    assert client.get(DESIGN).json() == saved.json()
    assert client.delete(ROOMS + "/" + ids[1]).status_code == 409
    # Another 30 cm would cut through the table. No partial update.
    assert client.put(DESIGN, json=draft({**living, "width": 340}, {**dining, "x": 340, "width": 360},
                                         {**bedroom, "x": 340, "width": 360}, revision=2)).status_code == 422
    assert client.get(DESIGN).json() == saved.json()
    with connect(database) as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("SELECT count(*) FROM floor_neighbors").fetchone()[0] == 2


def test_shared_apertures_and_door_leaf_are_distinct(client, pair):
    a, b = pair
    passage = {"wall": "east", "kind": "passage"}
    a["openings"] = [passage]
    a["items"] = [item(250, 140)]
    assert client.put(PLAN, json=draft(a, b)).status_code == 422
    for option in ({"kind": "door"}, {"hinge": "end"}, {"door_type": "sliding"}, {"direction": "in"},
                   {"sill": 0}, {"slide": "start"}, {"width": 49}, {"height": 281}):
        assert client.put(DESIGN, json=draft({**a, "openings": [{**passage, **option}]}, b)).status_code == 422
    opposite = {"kind": "passage", "wall": "west", "width": 50}
    for center in (150, 229):
        duplicate = {**b, "openings": [{**opposite, "offset": center}]}
        assert client.put(DESIGN, json=draft(a, duplicate)).status_code == 422
    b["openings"] = [{**opposite, "offset": 230}]
    assert client.put(DESIGN, json=draft(a, b)).status_code == 200
    assert client.get(DESIGN).json()["levels"] == draft(a, b)["levels"]


def test_open_boundaries_allow_footprints_but_do_not_move_ownership(client, pair):
    a, b = pair
    a["open_sides"], b["open_sides"] = [b["room_id"]], [a["room_id"]]
    a["items"] = [item(290, 150, "table")]
    assert client.put(DESIGN, json=draft(a, b)).status_code == 200
    entered = client.get(DESIGN).json()
    for other in ({"x": 301}, {"y": 300}, {"open_sides": []}, {"open_sides": [a["room_id"]] * 2},
                  {"items": [item(30, 150)]}, {"openings": [{"kind": "door", "wall": "west"}]}):
        assert client.put(DESIGN, json=draft(a, {**b, **other}, revision=1)).status_code == 422
    for invalid in (item(301, 150), item(5, 150, "table"), item(290, 5, "table")):
        assert client.put(DESIGN, json=draft({**a, "items": [invalid]}, b, revision=1)).status_code == 422
    # Part of the table protrudes through the solid part above the shorter room.
    assert client.put(DESIGN, json=draft(a, {**b, "y": 140}, revision=1)).status_code == 422
    assert client.get(DESIGN).json() == entered
    assert client.delete(ROOMS + "/" + a["room_id"]).status_code == 409
    assert client.put(DESIGN, json=draft({**a, "items": [item(295, 150)]}, b, revision=1)).status_code == 200


def test_cross_boundary_furniture_also_blocks_neighbor_stairs(client, pair):
    a, b = pair
    a.update(open_sides=[b["room_id"]], items=[item(290, 150, "table")])
    b.update(open_sides=[a["room_id"]], width=500)
    top = area(room(client, "上层")["room_id"], 300, width=500)
    stair = link(b, top, x=360, y=100)
    data = {"revision": 0, "levels": [{**GROUND, "rooms": [a, b], "structures": [stair]}, {**UPPER, "rooms": [top]}]}
    conflict = client.put(DESIGN, json=data)
    assert conflict.status_code == 422 and "家具" in conflict.json()["detail"]
    stair.update(x=410)
    assert client.put(DESIGN, json=data).status_code == 200


def test_projection_requires_both_room_grants_for_each_connection(client, pair, browser):
    a, b = pair
    third = area(room(client, "卧室")["room_id"], 0, 300)
    a.update(open_sides=[b["room_id"]], openings=[{"kind": "passage", "wall": "south"},
                                               {"kind": "window", "wall": "north"}])
    b.update(open_sides=[a["room_id"]])
    assert client.put(DESIGN, json=draft(a, b, third)).status_code == 200
    account = {"username": "家人", "password": secrets.token_urlsafe(16)}
    member = client.post("/api/users", json=account).json()
    guest = browser()
    guest.post("/api/auth/login", json=account).raise_for_status()

    def grant(target, previous="none", access="view"):
        client.patch(f"/api/users/{member['id']}/room-permissions", json={
            "changes": [{"room_id": target["room_id"], "previous": previous, "access": access}],
        }).raise_for_status()

    grant(a, access="control")
    initial = guest.get(VISIBLE)
    assert b["room_id"] not in initial.text and third["room_id"] not in initial.text
    projected, = initial.json()["levels"][0]["rooms"]
    assert projected["openings"] == a["openings"][1:] and "open_sides" not in projected
    grant(b)
    assert guest.get(VISIBLE).json()["levels"][0]["rooms"][0]["open_sides"] == a["open_sides"]
    grant(third)
    assert guest.get(VISIBLE).json()["levels"][0]["rooms"] == [a, b, third]
    grant(b, "view", "none")
    grant(third, "view", "none")
    assert guest.get(VISIBLE).json() == initial.json()
    assert guest.get(DESIGN).status_code == guest.put(DESIGN, json=draft(a, b, third, revision=1)).status_code == 403
    assert guest.post(RESTORE, json={"revision": 1}).status_code == 403


@pytest.mark.parametrize("multi", [True, False])
def test_conversion_and_restore_do_not_replace_rooms_or_grants(client, pair, database, multi):
    a, b = pair
    a["openings"] = [{"kind": "door", "wall": "east"}]
    b["openings"] = [{"kind": "door", "wall": "west"}]
    old = draft(a, b)
    if multi:
        top = area(room(client, "楼上")["room_id"], 0)
        old["levels"].append({**UPPER, "rooms": [top]})
        old["levels"][0]["structures"] = [link(a, top, kind="opening", width=50)]
    assert client.put(PLAN if multi else LEGACY, json=old if multi else {"revision": 0, "rooms": [a, b]}).status_code == 200
    for _ in range(2):
        assert client.get(DESIGN).json() == {**old, "revision": 1, "converted": False, "has_backup": False}
    changed = {**old["levels"][0], "rooms": [a, {**b, "openings": []}]}
    once = {"revision": 1, "levels": [changed, *old["levels"][1:]]}
    assert client.put(DESIGN, json=once).json() == {**once, "revision": 2, "converted": True, "has_backup": True}
    assert client.put(PLAN, json={**once, "revision": 2}).status_code == 409
    assert client.put(LEGACY, json={"revision": 2, "rooms": []}).status_code == 409
    assert client.put(DESIGN, json={**once, "revision": 2}).status_code == 200
    client.put(ROOMS + "/" + a["room_id"], json={"name": "更名后"}).raise_for_status()
    account = {"username": "新成员", "password": secrets.token_urlsafe(16)}
    member = client.post("/api/users", json=account).json()
    grant = {"room_id": a["room_id"], "previous": "none", "access": "view"}
    client.patch(f"/api/users/{member['id']}/room-permissions", json={"changes": [grant]}).raise_for_status()
    initialize(database)
    assert client.post(RESTORE, json={"revision": 2}).status_code == 409
    restored = client.post(RESTORE, json={"revision": 3})
    assert restored.json() == {**old, "revision": 4, "converted": True, "has_backup": True}
    assert client.get(DESIGN).json() == restored.json()
    assert client.get(ROOMS + "/" + a["room_id"]).json()["name"] == "更名后"
    with connect(database) as db:
        assert db.execute("SELECT access FROM room_permissions WHERE user_id = ?", (member["id"],)).fetchone()[0] == "view"
    assert client.put(PLAN, json={**old, "revision": 4}).status_code == 409


@pytest.mark.parametrize("conflict", ["stacked", "blocked"])
def test_only_restoring_the_original_backup_allows_legacy_collisions(client, pair, database, conflict):
    a, _ = pair
    a["items"] = [item(50, 100)]
    if conflict == "stacked":
        a["items"].append(item(120, 100))
    else:
        a["openings"] = [{"wall": "north", "kind": "door", "offset": 145}]
    client.put(PLAN, json=draft(a)).raise_for_status()
    # Reproduce a stored plan from before these two furniture checks existed.
    with connect(database) as db:
        db.execute("UPDATE floor_items SET x = 120 WHERE position = 0")
    original = client.get(DESIGN).json()["levels"]
    client.put(DESIGN, json=draft(a, revision=1)).raise_for_status()
    restored = client.post(RESTORE, json={"revision": 2})
    assert restored.json() == {"revision": 3, "levels": original, "converted": True, "has_backup": True}
    rejected = client.put(DESIGN, json={"revision": 3, "levels": original})
    assert rejected.status_code == 422 and "家具" in rejected.json()["detail"]
    assert client.get(DESIGN).json() == restored.json()
    client.put(DESIGN, json=draft(a, revision=3)).raise_for_status()


def test_concurrent_conversion_creates_only_winners_room(client, browser, owner, pair):
    other = browser()
    other.post("/api/auth/login", json=owner).raise_for_status()
    assert client.put(PLAN, json=draft(*pair)).status_code == 200
    ids = [str(uuid4()), str(uuid4())]
    with ThreadPoolExecutor(2) as pool:
        pending = [
            pool.submit(actor.put, DESIGN, json=draft(*pair, area(key, 600), revision=1,
                                                     new_rooms=[{"id": key, "name": name}]))
            for actor, key, name in zip((client, other), ids, ("南卧", "北卧"))
        ]
    success, stale = sorted((p.result() for p in pending), key=lambda response: response.status_code)
    assert (success.status_code, stale.status_code) == (200, 409)
    assert success.json()["revision"] == 2 and client.get(DESIGN).json() == success.json()
    assert [r["id"] for r in client.get(ROOMS).json()] == [r["room_id"] for r in success.json()["levels"][0]["rooms"]]


@pytest.fixture(autouse=True)
def isolated_ha(monkeypatch):
    monkeypatch.setattr(ha_events, "listen", AsyncMock(return_value=None))
    monkeypatch.setattr(ha, "refresh_loop", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_client, "set_light", AsyncMock())


def test_unbinding_does_not_reactivate_on_restore(client, pair, database):
    a, b = pair
    a["items"] = [item(295, 100, binding="standing")]
    with connect(database) as db:
        db.execute("""INSERT INTO room_bindings (id, kind, target_id, name, room_id)
                      VALUES ('standing', 'entity', 'lamp', '台灯', ?)""", (a["room_id"],))
    # Original position wholly inside the room, then move it to touch a virtual partition.
    old = {**a, "items": [item(270, 100, binding="standing")]}
    client.put(PLAN, json=draft(old, b)).raise_for_status()
    a.update(open_sides=[b["room_id"]])
    b.update(open_sides=[a["room_id"]])
    client.put(DESIGN, json=draft(a, b, revision=1)).raise_for_status()
    assert client.get(DESIGN).json()["levels"][0]["rooms"][0]["items"] == a["items"]
    with connect(database) as db:
        db.execute("DELETE FROM room_bindings WHERE id = 'standing'")
    current = client.get(DESIGN).json()
    assert current["revision"] == 3 and current["levels"][0]["rooms"][0]["items"][0]["binding_id"] is None
    assert client.post(RESTORE, json={"revision": 3}).status_code == 409
    assert client.get(DESIGN).json() == current
    ha_client.set_light.assert_not_awaited()


def test_virtual_sloped_wall_keeps_furniture_center_and_handles_collinear_vertices(client, pair):
    a, b = pair
    a.update(vertices=[{"x": 0, "y": 0}, {"x": 300, "y": 0}, {"x": 0, "y": 300}],
             openings=[{"kind": "passage", "wall": 1}])
    b.update(x=0, vertices=[{"x": 300, "y": 0}, {"x": 150, "y": 150},
                           {"x": 0, "y": 300}, {"x": 300, "y": 300}])
    # The passage spans a redundant vertex in the opposite wall.
    client.put(DESIGN, json=draft(a, b)).raise_for_status()
    a.update(open_sides=[b["room_id"]], openings=[], items=[{**item(147, 150, "table"), "rotation": 40}])
    b.update(open_sides=[a["room_id"]])
    client.put(DESIGN, json=draft(a, b, revision=1)).raise_for_status()
    invalid = {**a, "items": [{**a["items"][0], "x": 151}]}
    assert client.put(DESIGN, json=draft(invalid, b, revision=2)).status_code == 422
    assert client.get(DESIGN).json()["levels"] == draft(a, b)["levels"]


def test_restore_cannot_recreate_a_deleted_room_or_conflate_its_name(client, pair):
    a, b = pair
    client.put(PLAN, json=draft(a, b)).raise_for_status()
    client.put(DESIGN, json=draft(a, revision=1, removed_room_ids=[b["room_id"]])).raise_for_status()
    client.delete(ROOMS + "/" + b["room_id"]).raise_for_status()
    new = room(client, "餐厅")
    assert new["room_id"] != b["room_id"]
    assert client.post(RESTORE, json={"revision": 2}).status_code == 409
    assert client.get(DESIGN).json() == draft(a, revision=2, converted=True, has_backup=True)
    assert [r["id"] for r in client.get(ROOMS).json()] == [a["room_id"], new["room_id"]]


def test_virtual_partition_keeps_one_lamp_command_in_the_authorized_room(client, browser, pair, monkeypatch):
    from test_devices import LIGHT, SOURCE, bind, change, control, credentials, grant

    monkeypatch.setattr(ha_client, "fetch_snapshot", AsyncMock(return_value=SOURCE))

    async def switch(url, token, entity_id, state, authorize, *, channel, config_version):
        await authorize(SOURCE)
        reply = SOURCE.model_copy(deep=True)
        next(e for e in reply.entities if e.entity_id == entity_id).state = state
        return reply

    ha_client.set_light.side_effect = switch
    client.put("/api/ha", json=credentials()).raise_for_status()
    a, b = pair
    left, right = a["room_id"], b["room_id"]
    desk = bind(client, change(left))
    other = bind(client, change(right, "corridor", "entity"))
    a.update(open_sides=[right], items=[item(270, 100, binding=desk)])
    b.update(open_sides=[left], items=[item(100, 100, binding=other)])
    client.put(DESIGN, json=draft(a, b)).raise_for_status()

    account = {"username": "房客", "password": secrets.token_urlsafe(16)}
    member = client.post("/api/users", json=account).json()
    guest = browser()
    guest.post("/api/auth/login", json=account).raise_for_status()
    endpoint = f"/api/users/{member['id']}/room-permissions"
    grant(client, endpoint, left, "none", "control")
    grant(client, endpoint, right, "none", "view")

    # The virtual boundary moves 20 cm. Both lamp centres stay at 270 and 400 cm.
    a.update(width=280)
    b.update(x=280, width=320, items=[item(120, 100, binding=other)])
    client.put(DESIGN, json=draft(a, b, revision=1)).raise_for_status()
    assert guest.get(VISIBLE).json()["levels"][0]["rooms"] == [a, b]
    assert guest.post(control(right, other), json={**LIGHT, "entity_id": "light.private"}).status_code == 403
    ha_client.set_light.assert_not_awaited()
    assert guest.post(control(left, desk), json=LIGHT).json() == {"confirmed": True}
    ha_client.set_light.assert_awaited_once()
    assert ha_client.set_light.await_args.args[2:4] == ("light.desk", "on")


def test_reading_an_unconverted_plan_hides_the_private_side_without_writing(client, pair, browser):
    a, b = pair
    a["openings"] = [{"kind": "door", "wall": "east"}, {"kind": "door", "wall": "north"}]
    client.put(PLAN, json=draft(a, b)).raise_for_status()
    account = {"username": "仅客厅", "password": secrets.token_urlsafe(16)}
    member = client.post("/api/users", json=account).json()
    grant = {"room_id": a["room_id"], "previous": "none", "access": "view"}
    client.patch(f"/api/users/{member['id']}/room-permissions", json={"changes": [grant]}).raise_for_status()
    guest = browser()
    guest.post("/api/auth/login", json=account).raise_for_status()
    visible, = guest.get(VISIBLE).json()["levels"][0]["rooms"]
    assert visible["openings"] == a["openings"][1:]
    assert client.get(DESIGN).json() == draft(a, b, revision=1, converted=False, has_backup=False)
