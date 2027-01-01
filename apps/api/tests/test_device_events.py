"""Authorized stream projections against the real session, permission and device tables."""

import asyncio
import json
import secrets
import threading
from contextlib import aclosing

import pytest
from fastapi import HTTPException, Request
from httpx2 import ASGITransport, AsyncClient

from app import device_events, ha_client
from app.database import connect
from app.main import app
from app.security import COOKIE
from test_devices import SOURCE, change, credentials, devices
from test_devices import isolated_ha as isolated_ha

pytestmark = pytest.mark.anyio
ENDPOINT = "/api/device-events"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def browser():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1",
                       headers={"X-Smart-Home": "1"})


async def open_feed(client, *ids):
    # Test the streaming iterator directly. In-process HTTP clients buffer an
    # infinite response, so proxy and browser tests exercise the wire format.
    cookie = f"{COOKIE}={client.cookies.get(COOKIE)}"
    request = Request({"type": "http", "method": "GET", "app": app, "scheme": "http",
                       "path": ENDPOINT, "query_string": b"", "state": {"lan": False, "combined": False},
                       "headers": [(b"host", b"127.0.0.1"), (b"cookie", cookie.encode()),
                                   (b"last-event-id", b"999")]})
    response = await device_events.stream(request, list(ids))
    assert response.headers["X-Accel-Buffering"] == "no"
    return response.body_iterator


async def frame(feed):
    data = await asyncio.wait_for(anext(feed), 2)
    assert data.startswith("data: ") and data.endswith("\n\n"), data[:30]
    return json.loads(data[6:])


@pytest.fixture
async def household(database, owner):
    async with app.router.lifespan_context(app), browser() as admin, browser() as member:
        (await admin.post("/api/auth/setup", json=owner)).raise_for_status()
        (await admin.put("/api/ha", json=credentials())).raise_for_status()
        ids = []
        for name, target, kind in [("客厅", "desk", "device"), ("私人房间", "corridor", "entity")]:
            room = (await admin.post("/api/rooms", json={"name": name})).raise_for_status().json()["id"]
            ids.append(room)
            (await admin.put("/api/bindings", json=change(room, target, kind))).raise_for_status()
        account = {"username": "家人", "password": secrets.token_urlsafe(20)}
        user = (await admin.post("/api/users", json={**account, "role": "member"})).raise_for_status().json()
        (await member.post("/api/auth/login", json=account)).raise_for_status()

        async def grant(previous, access):
            patch = {"changes": [{"room_id": ids[0], "previous": previous, "access": access}]}
            (await admin.patch(f"/api/users/{user['id']}/room-permissions", json=patch)).raise_for_status()

        yield admin, member, grant, ids


async def test_scope_revocation_and_reconnect_always_use_current_grants(household):
    admin, member, grant, ids = household
    living, hidden = ids
    async with aclosing(await open_feed(member, *ids, "missing")) as feed:
        first = await frame(feed)
        assert first["type"] == "snapshot" and first["version"] == 1
        assert first["rooms"] == {} and not first["removed"]
        await grant("none", "control")
        update = await frame(feed)
        assert update["type"] == "update" and update["version"] == 2
        assert update["rooms"] == {living: (await member.get(devices(living))).json()}
        assert update["rooms"][living]["devices"][0]["entities"][0]["can_control"]
        assert hidden not in str(update) and "light.private" not in str(update)
        await grant("control", "view")
        downgrade = await frame(feed)
        assert not downgrade["rooms"][living]["devices"][0]["entities"][0]["can_control"]
        await grant("view", "none")
        lost = await frame(feed)
        assert lost["removed"] == [living] and lost["rooms"] == {}
        assert "light.desk" not in str(lost)
    async with aclosing(await open_feed(member, *ids)) as feed:
        assert await frame(feed) == first
    async with aclosing(await open_feed(admin, hidden)) as feed:
        assert (await frame(feed))["rooms"] == {hidden: (await admin.get(devices(hidden))).json()}


async def test_revocation_supersedes_a_projection_already_being_read(household, monkeypatch):
    _, member, grant, ids = household
    await grant("none", "control")
    async with aclosing(await open_feed(member, *ids)) as feed:
        assert (await frame(feed))["rooms"][ids[0]]["access"] == "control"
        read, release = threading.Event(), threading.Event()
        project = device_events._project

        def delayed(*args):
            result = project(*args)
            read.set()
            assert release.wait(3)
            return result

        monkeypatch.setattr(device_events, "_project", delayed)
        await grant("control", "view")
        pending = asyncio.create_task(anext(feed))
        try:
            assert await asyncio.to_thread(read.wait, 2)
            await grant("view", "none")
        finally:
            release.set()
        result = await asyncio.wait_for(pending, 2)
        assert json.loads(result.removeprefix("data: ")) == {
            "type": "update", "version": 2, "accessChanged": True, "removed": [ids[0]], "rooms": {},
        }


async def test_only_changed_visible_room_advances_the_sequence(household, monkeypatch):
    admin, member, grant, ids = household
    await grant("none", "view")
    monkeypatch.setattr(device_events, "HEARTBEAT_SECONDS", 0.08)
    async with aclosing(await open_feed(member, *ids)) as feed:
        initial = await frame(feed)
        snapshot = SOURCE.model_copy(deep=True)
        ha_client.fetch_snapshot.return_value = snapshot
        snapshot.entities[-1].state = "on"  # A private lamp and a new global last_sync.
        (await admin.post("/api/ha/sync")).raise_for_status()
        assert await asyncio.wait_for(anext(feed), 1) == "event: heartbeat\ndata: {}\n\n"
        snapshot.entities[0].state = "on"
        (await admin.post("/api/ha/sync")).raise_for_status()
        update = await frame(feed)
        assert update["version"] == initial["version"] + 1
        assert list(update["rooms"]) == [ids[0]]
        assert update["rooms"][ids[0]]["devices"][0]["entities"][0]["state"] == "on"


async def test_temperature_choice_alone_updates_authorized_subscribers(household):
    admin, member, grant, ids = household
    await grant("none", "view")
    snapshot = SOURCE.model_copy(deep=True)
    snapshot.entities.append(ha_client.Entity(
        entity_id="sensor.air", device_id="desk", name="室内温度", state="21", unit="°C",
    ))
    ha_client.fetch_snapshot.return_value = snapshot
    (await admin.post("/api/ha/sync")).raise_for_status()
    room = ids[0]
    path = f"/api/rooms/{room}/temperature-source"
    async with aclosing(await open_feed(member, *ids)) as feed:
        initial = (await frame(feed))["rooms"][room]
        target = {"binding_id": initial["devices"][0]["binding_id"], "entity_id": "sensor.air"}
        (await admin.put(path, json={"previous_id": None, "target": target})).raise_for_status()
        update = await frame(feed)
        assert list(update["rooms"]) == [room]
        assert update["rooms"][room]["devices"] == initial["devices"]
        selected = update["rooms"][room]["temperature_source"]
        assert selected["target"] == target
        (await admin.put(path, json={"previous_id": selected["id"], "target": None})).raise_for_status()
        assert (await frame(feed))["rooms"][room]["temperature_source"] is None


@pytest.mark.parametrize("action", ["logout", "expire", "disable"])
async def test_expiration_closes_without_more_device_data(household, database, monkeypatch, action):
    admin, member, grant, ids = household
    await grant("none", "view")
    monkeypatch.setattr(device_events, "HEARTBEAT_SECONDS", 0.08)
    async with aclosing(await open_feed(member, *ids)) as feed:
        assert (await frame(feed))["rooms"]
        if action == "logout":
            (await member.post("/api/auth/logout")).raise_for_status()
        elif action == "expire":
            with connect(database) as db:
                db.execute("UPDATE sessions SET expires_at = 0")
        else:
            user = (await member.get("/api/auth/session")).json()["user"]
            (await admin.patch("/api/users/" + user["id"], json={"enabled": False})).raise_for_status()
        assert await asyncio.wait_for(anext(feed), 1) == "event: expired\ndata: {}\n\n"
        with pytest.raises(StopAsyncIteration):
            await anext(feed)


async def test_no_anonymous_or_cross_origin_subscription(household):
    admin, member, _, ids = household
    async with browser() as guest:
        with pytest.raises(HTTPException) as error:
            await open_feed(guest, *ids)
        assert error.value.status_code == 401
    for name, value in [("Origin", "http://127.0.0.1:9000"), ("Sec-Fetch-Site", "cross-site")]:
        assert (await member.get(ENDPOINT, headers={name: value}, params={"room_id": ids})).status_code == 403
    assert (await admin.get(ENDPOINT, params={"room_id": ["fake"] * 41})).status_code == 422
    assert (await admin.get(ENDPOINT)).status_code == 422
