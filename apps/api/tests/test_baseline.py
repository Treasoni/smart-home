"""One household from the single-floor schema through a connected multi-floor restart."""

import secrets
from contextlib import closing

from app import ha, ha_client
from app.database import connect
from test_devices import LIGHT, SOURCE, bind, change, control, credentials, devices, grant
from test_devices import isolated_ha as isolated_ha  # Reuse the autouse fixture for all three lifespans.
from test_levels import GROUND, LEGACY, PLAN, VISIBLE, visible_level
from test_structures import building, lamp, layout, link


def test_bound_lamp_and_member_projection_survive_upgrade_and_connected_floors(browser, owner, database):
    account = {"username": "家人", "password": secrets.token_urlsafe(16)}
    with browser() as initial, closing(browser()) as viewer:
        initial.post("/api/auth/setup", json=owner).raise_for_status()
        initial.put("/api/ha", json=credentials()).raise_for_status()
        lower = layout(initial, "客厅", x=-50, y=30)
        living = lower["room_id"]
        binding = bind(initial, change(living))
        lower["items"] = [{**lamp(65, 47), "binding_id": binding}]
        user = initial.post("/api/users", json=account).json()
        permissions = f"/api/users/{user['id']}/room-permissions"
        grant(initial, permissions, living, "none", "control")
        legacy = {"revision": 1, "rooms": [lower]}
        assert initial.put(LEGACY, json={**legacy, "revision": 0}).json() == legacy
        viewer.post("/api/auth/login", json=account).raise_for_status()
        visible = viewer.get(VISIBLE).json()
        assert visible == {"levels": [visible_level(1, {**lower, "x": 0, "y": 0})]}
        inventory = viewer.get("/api/room-devices", params={"room_id": living}).json()
        desk, = inventory[living]["devices"]
        assert desk["binding_id"] == binding
        assert [e["entity_id"] for e in desk["entities"] if e["can_control"]] == [LIGHT["entity_id"]]

    # Restore only this fixture's pre-level schema. The next startup runs the real migration.
    with connect(database) as db:
        db.execute("DROP TABLE floor_structures")
        db.execute("ALTER TABLE floor_rooms DROP COLUMN level_id")
        db.execute("DROP TABLE floor_levels")

    with browser() as upgraded:
        upgraded.post("/api/auth/login", json=owner).raise_for_status()
        assert upgraded.get(LEGACY).json() == legacy
        assert upgraded.get(PLAN).json() == {"revision": 1, "levels": [{**GROUND, "rooms": [lower]}]}
        upper = layout(upgraded, "楼上走廊", x=-35, y=55)
        hall = upper["room_id"]
        upstairs = bind(upgraded, change(hall, "corridor", "entity"))
        upper["items"] = [{**lamp(65, 47), "binding_id": upstairs}]
        stairs = link(lower, upper, y=140)
        opening = link(lower, upper, "opening", id="opening", x=450, y=300, width=65, depth=65)
        void = link(lower, upper, "void", id="void", y=290, width=225, depth=210)
        proposal = building(lower, upper, stairs, opening, void, revision=1)
        saved = {**proposal, "revision": 2}
        assert upgraded.put(PLAN, json=proposal).json() == saved

    with browser() as restarted, closing(browser()) as viewer:
        restarted.post("/api/auth/login", json=owner).raise_for_status()
        viewer.post("/api/auth/login", json=account).raise_for_status()
        assert restarted.get(PLAN).json() == saved
        query = {"room_id": [living, hall]}
        # Binding the upstairs lamp refreshes HA's timestamp but leaves the original access and devices intact.
        assert viewer.get(VISIBLE).json() == visible
        current = viewer.get("/api/room-devices", params=query).json()
        assert current == {living: {**inventory[living], "last_sync": current[living]["last_sync"]}}
        grant(restarted, permissions, hall, "none", "view")
        first, second = viewer.get(VISIBLE).json()["levels"]
        assert [s["kind"] for s in first["structures"]] == ["stairs", "opening", "void"]
        assert second == visible_level(2, {**upper, "x": 0, "y": 0})
        devices = viewer.get("/api/room-devices", params=query).json()
        assert devices[living] == current[living]
        assert not devices[hall]["devices"][0]["entities"][0]["can_control"]
        grant(restarted, permissions, living, "control", "none")
        assert viewer.get(VISIBLE).json() == {"levels": [visible_level(1, {**upper, "x": 0, "y": 0})]}
        assert viewer.get("/api/room-devices", params=query).json() == {hall: devices[hall]}
        assert viewer.post(control(living, binding), json=LIGHT).status_code == 404
        ha_client.set_light.assert_not_awaited()
        assert restarted.get(PLAN).json() == saved


def test_background_refresh_after_authorization_defers_light_confirmation(client, database):
    client.put("/api/ha", json=credentials()).raise_for_status()
    room = layout(client, "客厅")["room_id"]
    binding = bind(client, change(room))

    def revision():
        with connect(database) as db:
            return db.execute("SELECT revision FROM ha_connection WHERE id = 1").fetchone()[0]

    def lamp_state():
        desk, = client.get(devices(room)).json()["devices"]
        return next(e["state"] for e in desk["entities"] if e["entity_id"] == LIGHT["entity_id"])

    target = SOURCE.model_copy(deep=True)
    next(e for e in target.entities if e.entity_id == LIGHT["entity_id"]).state = LIGHT["state"]
    before = revision()

    async def switch_then_refresh(url, token, entity_id, state, authorize, *, channel, config_version):
        await authorize(SOURCE)
        assert (entity_id, state) == (LIGHT["entity_id"], LIGHT["state"])
        # The background reader still sees "off" while the command's read-back is in flight.
        await ha._refresh(database)
        assert revision() == before + 1
        return target

    ha_client.set_light.side_effect = switch_then_refresh
    assert client.post(control(room, binding), json=LIGHT).json() == {"confirmed": False}
    assert revision() == before + 1
    assert lamp_state() == "off"

    ha_client.fetch_snapshot.return_value = target
    client.post("/api/ha/sync").raise_for_status()
    assert revision() == before + 2
    assert lamp_state() == "on"
    ha_client.set_light.assert_awaited_once()
