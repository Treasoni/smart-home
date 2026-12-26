import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app.database import connect
from app.rooms import require_room_access

ROOMS = "/api/rooms"
USERS = "/api/users"
LOGIN = "/api/auth/login"


def credentials(name):
    return {"username": name, "password": secrets.token_urlsafe(16)}


def change(room, previous, access):
    return {"room_id": room["id"], "previous": previous, "access": access}


def permission(room, access):
    return {"room_id": room["id"], "name": room["name"], "kind": room["kind"], "access": access}


@pytest.fixture
def member(client):
    data = credentials("成员")
    user = client.post(USERS, json=data).json()
    return user["id"], data


@pytest.fixture
def rooms(client):
    return [
        client.post(ROOMS, json=data).json()
        for data in (
            {"name": "客厅", "kind": "living", "area": 24},
            {"name": "书房", "kind": "study", "area": 10},
            {"name": "卧室", "kind": "bedroom", "area": 15},
        )
    ]


def test_grants_apply_to_current_session_and_filter_list_and_detail(client, browser, member, rooms):
    user_id, data = member
    url = f"{USERS}/{user_id}/room-permissions"
    living, study, private = rooms
    assert client.get(url).json() == [permission(room, "none") for room in rooms]
    with browser() as viewer:
        assert viewer.post(LOGIN, json=data).status_code == 200
        assert viewer.get(ROOMS).json() == []
        grants = {"changes": [change(study, "none", "control"), change(living, "none", "view")]}
        result = client.patch(url, json=grants)
        assert result.status_code == 200
        assert result.json() == client.get(url).json() == [
            permission(living, "view"), permission(study, "control"), permission(private, "none")
        ]
        assert viewer.get(ROOMS).json() == [
            {**living, "access": "view"}, {**study, "access": "control"}
        ]
        study_url = f"{ROOMS}/{study['id']}"
        assert viewer.get(study_url).json() == {**study, "access": "control"}
        hidden = viewer.get(f"{ROOMS}/{private['id']}")
        missing = viewer.get(f"{ROOMS}/unknown")
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json() == missing.json()
        assert viewer.put(study_url, json={"name": "改名"}).status_code == 403
        assert viewer.delete(study_url).status_code == 403
        assert viewer.post(ROOMS, json={"name": "新建"}).status_code == 403
        assert client.get(ROOMS).json() == rooms
        assert client.get(study_url).json() == study

        other = credentials("访客")
        client.post(USERS, json=other)
        with browser() as visitor:
            assert visitor.post(LOGIN, json=other).status_code == 200
            assert visitor.get(ROOMS).json() == []
            assert visitor.get(study_url).status_code == 404

        update = client.patch(url, json={"changes": [change(study, "control", "view")]})
        assert update.json()[1]["access"] == "view"
        assert viewer.get(study_url).json()["access"] == "view"
        revoke = client.patch(url, json={"changes": [change(study, "view", "none")]})
        assert revoke.json()[1]["access"] == "none"
        assert viewer.get(study_url).status_code == 404
        assert viewer.get(ROOMS).json() == [{**living, "access": "view"}]


def test_only_admin_can_manage_members_and_not_admins(client, browser, member, rooms):
    user_id, data = member
    owner_id = client.get(USERS).json()[0]["id"]
    url = f"{USERS}/{user_id}/room-permissions"
    patch = {"changes": [change(rooms[0], "none", "view")]}
    with browser() as viewer:
        assert viewer.get(url).status_code == 401
        assert viewer.patch(url, json=patch).status_code == 401
        assert viewer.post(LOGIN, json=data).status_code == 200
        assert viewer.get(url).status_code == 403
        assert viewer.patch(url, json=patch).status_code == 403
        assert viewer.get(ROOMS).json() == []
    for target, code in (("missing", 404), (owner_id, 409)):
        invalid_url = f"{USERS}/{target}/room-permissions"
        assert client.get(invalid_url).status_code == code
        assert client.patch(invalid_url, json=patch).status_code == code


def test_rejects_invalid_changes_without_partial_writes(client, member, rooms):
    url = f"{USERS}/{member[0]}/room-permissions"
    good = change(rooms[0], "none", "view")
    other = change(rooms[1], "none", "control")
    for changes in (
        [], [good, good], [good, {**good, "access": "none"}], [good, {}],
        [good, {**other, "room_id": ""}], [good, {**other, "room_id": "  "}],
        [good, {**other, "access": "admin"}], [good, {**other, "previous": "unknown"}],
        [good, {**other, "user_id": member[0]}],
    ):
        assert client.patch(url, json={"changes": changes}).status_code == 422
    assert client.get(url).json() == [permission(room, "none") for room in rooms]


def test_stale_or_deleted_room_rejects_whole_patch(client, member, rooms):
    url = f"{USERS}/{member[0]}/room-permissions"
    living, study, deleted = rooms
    assert client.patch(url, json={"changes": [change(study, "none", "control")]}).status_code == 200
    assert client.delete(f"{ROOMS}/{deleted['id']}").status_code == 204
    for stale in (change(study, "none", "view"), change(deleted, "none", "view")):
        changes = [change(living, "none", "view"), stale]
        assert client.patch(url, json={"changes": changes}).status_code == 409
        assert client.get(url).json() == [permission(living, "none"), permission(study, "control")]
    # A stale copy of a different room should not prevent a disjoint update.
    changes = [change(living, "none", "view")]
    assert client.patch(url, json={"changes": changes}).json() == [
        permission(living, "view"), permission(study, "control")
    ]


def test_concurrent_patch_allows_only_one_winner(client, browser, member, rooms, owner):
    url = f"{USERS}/{member[0]}/room-permissions"
    with browser() as second:
        assert second.post(LOGIN, json=owner).status_code == 200
        with ThreadPoolExecutor(2) as pool:
            results = [
                pool.submit(c.patch, url, json={"changes": [change(rooms[0], "none", access)]})
                for c, access in ((client, "view"), (second, "control"))
            ]
        responses = [job.result() for job in results]
        assert sorted(r.status_code for r in responses) == [200, 409]
        winner = next(r for r in responses if r.status_code == 200)
        assert client.get(url).json() == winner.json()


def test_permission_survives_rename_but_not_deletion_or_role_change(client, member, rooms, database):
    user_url = f"{USERS}/{member[0]}"
    url = f"{user_url}/room-permissions"
    living, study, private = rooms
    update = {"changes": [change(room, "none", "control") for room in rooms]}
    assert client.patch(url, json=update).status_code == 200
    renamed = client.put(f"{ROOMS}/{study['id']}", json={"name": "办公室", "kind": "study"}).json()
    assert client.delete(f"{ROOMS}/{private['id']}").status_code == 204
    new = client.post(ROOMS, json={"name": private["name"]}).json()
    assert new["id"] != private["id"]
    assert client.get(url).json() == [
        permission(living, "control"), permission(renamed, "control"), permission(new, "none")
    ]
    with connect(database) as db:
        assert db.execute("SELECT COUNT(*) FROM room_permissions").fetchone()[0] == 2
    assert client.patch(user_url, json={"enabled": False}).status_code == 200
    assert client.patch(user_url, json={"enabled": True}).status_code == 200
    assert client.get(url).json()[0]["access"] == "control"
    assert client.patch(user_url, json={"role": "admin"}).status_code == 200
    assert client.get(url).status_code == 409
    assert client.patch(user_url, json={"role": "member"}).status_code == 200
    assert all(item["access"] == "none" for item in client.get(url).json())
    assert client.patch(url, json={"changes": [change(living, "none", "view")]}).status_code == 200
    with connect(database) as db:
        db.execute("DELETE FROM users WHERE id = ?", (member[0],))
        assert db.execute("SELECT COUNT(*) FROM room_permissions").fetchone()[0] == 0


def test_access_guard_checks_current_role_visibility_and_control(client, member, rooms, database):
    user_id, _ = member
    owner_id = client.get(USERS).json()[0]["id"]
    url = f"{USERS}/{user_id}/room-permissions"
    target = rooms[0]["id"]
    with connect(database) as db:
        assert require_room_access(db, owner_id, target, required="control").id == target
        with pytest.raises(HTTPException) as error:
            require_room_access(db, owner_id, None, required="control")
        assert error.value.status_code == 404
        with pytest.raises(HTTPException) as error:
            require_room_access(db, user_id, target, required="control")
        assert error.value.status_code == 404
        assert client.patch(url, json={"changes": [change(rooms[0], "none", "view")]}).status_code == 200
        assert require_room_access(db, user_id, target).access == "view"
        with pytest.raises(HTTPException) as error:
            require_room_access(db, user_id, target, required="control")
        assert error.value.status_code == 403
        assert client.patch(url, json={"changes": [change(rooms[0], "view", "control")]}).status_code == 200
        assert require_room_access(db, user_id, target, required="control").access == "control"
        assert client.patch(f"{USERS}/{user_id}", json={"enabled": False}).status_code == 200
        with pytest.raises(HTTPException) as error:
            require_room_access(db, user_id, target)
        assert error.value.status_code == 404


def test_upgrade_from_21_and_restart_preserve_data_and_grants(database, browser, owner):
    data = credentials("家人")
    with browser() as admin, browser() as viewer:
        admin.post("/api/auth/setup", json=owner)
        room = admin.post(ROOMS, json={"name": "原有房间"}).json()
        user_id = admin.post(USERS, json=data).json()["id"]
        viewer.post(LOGIN, json=data)
        session = viewer.cookies
    # Reproduce the v2.1 schema on this test's temporary database.
    with connect(database) as db:
        db.executescript("DROP TRIGGER clear_grants_on_role_change; DROP TABLE room_permissions;")
    url = f"{USERS}/{user_id}/room-permissions"
    with browser() as admin, browser() as viewer:
        assert admin.post(LOGIN, json=owner).status_code == 200
        viewer.cookies.update(session)
        assert viewer.get(ROOMS).json() == []
        assert admin.get(ROOMS).json() == [room]
        assert admin.patch(url, json={"changes": [change(room, "none", "view")]}).status_code == 200
    with browser() as viewer:
        assert viewer.post(LOGIN, json=data).status_code == 200
        assert viewer.get(ROOMS).json() == [{**room, "access": "view"}]
