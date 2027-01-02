"""Cross-brand attribution, optional HA capabilities and atomic room assignment."""

import asyncio
import json
import secrets
from unittest.mock import AsyncMock

import pytest
from websockets.asyncio.server import serve

from app import ha, ha_client, ha_events, ha_onboarding
from app.ha_client import Device, Entity, HAError, Snapshot

TOKEN = "local-test-only-credential"
IMPORT = "/api/ha/onboarding?config_version=1"
BATCH = "/api/bindings/batch"
BINDINGS = "/api/bindings?config_version=1"
DEVICES = [
    dict(id="first", name="灯", config_entry_id="cloud", manufacturer="Yeelight",
         model_id="m1", area_id="kitchen", connections=[["mac", "hidden-address"]]),
    dict(id="second", name="灯", config_entries=["lan"], connections=[["mac", "hidden-address"]]),
    dict(id="third", name="灯", config_entries=["cloud", "lan"]),
    dict(id="child", name="子设备", config_entry_id="unavailable", parent_device_id="first",
         connections=[["mac", "hidden-address"]]),
]
CONFIGS = [
    dict(entry_id="cloud", domain="xiaomi_home", state="loaded", title="private-account"),
    dict(entry_id="lan", domain="yeelight", state="setup_retry"),
    dict(entry_id="ignored", domain="hue", state="not_loaded", source="ignore"),
]
FLOWS = [
    dict(flow_id="opaque-flow", handler="hue",
         context=dict(source="zeroconf", title_placeholders=dict(name="网桥", url="private-url"))),
    dict(flow_id="expired", handler="tuya", context={"source": "reauth", "unique_id": "private-account"}),
    dict(flow_id="user-flow-id", handler="xiaomi_home", context={"source": "user"}),
]
SNAPSHOT = Snapshot(
    version="2026.12.4", devices=[Device(id=key, name=key) for key in ("first", "second")],
    entities=[Entity(entity_id="light." + key, name=key, state="on", device_id=key, can_control=True)
              for key in ("first", "second")],
)


def test_sources_do_not_use_manufacturer_or_disclose_raw_registry_data():
    result = ha_onboarding.project(
        {d["id"]: d for d in DEVICES}, CONFIGS, [dict(area_id="kitchen", name="厨房")],
        FLOWS, dict(components=["marketplace"]), dict(xiaomi_home=dict(domain="xiaomi_home", config_flow=True)),
    )
    assert result.marketplace and result.installed["xiaomi_home"] and result.areas_available
    assert result.configurations == {"xiaomi_home": ["loaded"], "yeelight": ["setup_retry"]}
    assert result.sources["first"].model_dump() == dict(
        domain="xiaomi_home", area="厨房", group="first", model_id="m1",
    )
    assert result.sources["second"].domain == "yeelight"
    assert result.sources["second"].group == "first"
    assert result.sources["third"].domain is None and not result.sources["third"].group
    assert result.sources["child"].domain is None and not result.sources["child"].group
    assert result.reauth == ["tuya"]
    assert [it.model_dump() for it in result.discoveries] == [dict(domain="hue", name="网桥")]
    for private in ("private-", "opaque-flow", "hidden-address", "mac", "user-flow-id"):
        assert private not in result.model_dump_json()


@pytest.mark.parametrize("state", ["STARTING", "STOPPING", "FINAL_WRITE"])
def test_partial_startup_state_is_not_a_missing_integration(state):
    with pytest.raises(HAError, match="启动或停止"):
        ha_onboarding.project({}, [], [], [], {"state": state}, False)


@pytest.mark.parametrize("mode", ["existing", "bundled", "skip"])
def test_installer_selection_does_not_automatically_connect(isolated, client, monkeypatch, mode):
    monkeypatch.setenv("SMART_HOME_HA_MODE", mode)
    state = client.get("/api/ha").json()
    assert state["installation"] == mode and state["status"] == "unconfigured" and state["url"] is None
    ha_client.fetch_snapshot.assert_not_awaited()


def test_unknown_capabilities_are_not_empty_or_absent_integrations():
    for value in (None, {}, [None], [{"id": "wrong"}], CONFIGS * 2):
        result = ha_onboarding.project({"d": {"config_entry_id": "lan"}}, value, value, value, value, value)
        assert result.marketplace is result.installed["xiaomi_home"] is None
        assert result.configurations is result.discoveries is None
        assert not result.areas_available and result.sources["d"].domain is None


@pytest.mark.parametrize("status", ["not_found", "unauthorized", "unknown_command", "reflected"])
def test_optional_protocol_commands_cannot_spoil_normal_sync(status):
    async def handle(ws):
        await ws.send('{"type":"auth_required"}')
        assert json.loads(await ws.recv())["access_token"] == TOKEN
        await ws.send('{"type":"auth_ok","ha_version":"2026.10.4"}')
        results = [
            ("get_states", []), ("config/device_registry/list", DEVICES), ("config/entity_registry/list", []),
            ("config_entries/get", CONFIGS), ("config/area_registry/list", [dict(area_id="kitchen", name=TOKEN)]
             if status == "reflected" else None), ("config_entries/flow/progress", None),
            ("get_config", dict(components=["config"])), *[("manifest/get", None)] * 4,
        ]
        for number, (command, result) in enumerate(results, 1):
            message = json.loads(await ws.recv())
            assert message["id"] == number and message["type"] == command
            if command == "manifest/get":
                assert message["integration"] in {"xiaomi_home", "sonoff", "localtuya", "xiaomi_miot"}
            await ws.send(json.dumps(dict(type="result", id=number, success=result is not None,
                                          error=dict(code=status), result=result)))

    async def run():
        async with serve(handle, "127.0.0.1", 0) as server:
            url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            if status == "reflected":
                with pytest.raises(HAError, match="敏感信息"):
                    await ha_onboarding.inspect(url, TOKEN)
                return
            snapshot, guidance = await ha_onboarding.inspect(url, TOKEN)
            assert len(snapshot.devices) == 4 and guidance.sources["first"].domain == "xiaomi_home"
            assert guidance.discoveries is None and guidance.marketplace is False
            assert guidance.installed["xiaomi_home"] is (False if status == "not_found" else None)
    asyncio.run(run())


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setattr(ha_events, "listen", AsyncMock(return_value=None))
    monkeypatch.setattr(ha, "refresh_loop", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_client, "fetch_snapshot", AsyncMock(return_value=SNAPSHOT))
    monkeypatch.setattr(ha_onboarding, "inspect", AsyncMock(return_value=(
        SNAPSHOT, ha_onboarding.project({}, CONFIGS, [], FLOWS, None, None),
    )))


@pytest.fixture
def plan(isolated, client):
    assert client.post("/api/ha/onboarding?config_version=0").status_code == 409
    client.put("/api/ha", json={"url": "http://ha.local", "token": TOKEN}).raise_for_status()
    rooms = [client.post("/api/rooms", json={"name": name}).json()["id"] for name in ("餐厅", "厨房")]
    ha_client.fetch_snapshot.reset_mock()
    return dict(config_version=1, assignments=[
        dict(target_id="first", room_id=rooms[0]), dict(target_id="second", room_id=rooms[1]),
    ])


def test_only_admin_may_inspect_or_assign(plan, client, browser):
    account = {"username": "家人", "password": secrets.token_urlsafe(16)}
    client.post("/api/users", json=account).raise_for_status()
    guest = browser()
    for status in (401, 403):
        if status == 403:
            guest.post("/api/auth/login", json=account).raise_for_status()
        assert guest.post(IMPORT).status_code == status
        assert guest.post(BATCH, json=plan).status_code == status
    ha_onboarding.inspect.assert_not_awaited()
    ha_client.fetch_snapshot.assert_not_awaited()
    result = client.post(IMPORT)
    assert result.json()["guidance"]["reauth"] == ["tuya"]
    assert result.json()["state"]["config_version"] == 1 and TOKEN not in result.text
    ha_onboarding.inspect.side_effect = HAError("offline", "连接中断")
    failed = client.post(IMPORT).json()
    assert failed["guidance"] is None and failed["state"]["status"] == "offline"
    assert len(failed["state"]["devices"]) == 2


def test_reconnect_refresh_does_not_masquerade_as_instance_change(plan, client):
    async def race(*args):
        ha_onboarding.inspect.side_effect = None
        (await asyncio.to_thread(client.post, "/api/ha/sync")).raise_for_status()
        return ha_onboarding.inspect.return_value
    ha_onboarding.inspect.side_effect = race
    assert client.post(IMPORT).json()["state"]["status"] == "connected"
    assert ha_onboarding.inspect.await_count == 2


def test_renewal_invalidates_pending_read(plan, client):
    async def stale(*args):
        renew = await asyncio.to_thread(client.put, "/api/ha?config_version=1",
                                        json={"url": "http://ha.local", "token": TOKEN})
        renew.raise_for_status()
        return ha_onboarding.inspect.return_value
    ha_onboarding.inspect.side_effect = stale
    assert client.post(IMPORT).status_code == 409
    assert client.post(BATCH, json=plan).status_code == 409
    assert client.post(IMPORT).status_code == 409
    ha_onboarding.inspect.assert_awaited_once()


def test_atomic_assignment_one_read_no_overwriting(plan, client):
    response = client.post(BATCH, json=plan)
    assert response.status_code == 200
    assert [(it["target_id"], it["room_id"]) for it in response.json()] == [
        (it["target_id"], it["room_id"]) for it in plan["assignments"]
    ]
    assert client.post(BATCH, json=plan).status_code == 409
    assert client.get(BINDINGS).json() == response.json()
    ha_client.fetch_snapshot.assert_awaited_once()


def test_duplicates_share_one_review_group_and_do_not_inherit_a_room(plan, client):
    devices = {row["id"]: row for row in DEVICES}
    devices["third"] = dict(connections=DEVICES[0]["connections"], identifiers=[["hub", "stable"]])
    devices["fourth"] = dict(identifiers=[["hub", "stable"]])
    assert ha_onboarding.duplicate_groups(devices) == dict.fromkeys(("first", "second", "third", "fourth"), "first")

    async def live(*args, device_rows):
        device_rows.update(devices)
        return SNAPSHOT

    ha_client.fetch_snapshot.side_effect = live
    assert client.post(BATCH, json=plan).status_code == 409
    assert client.get(BINDINGS).json() == []
    first, second = plan["assignments"]
    client.post(BATCH, json={**plan, "assignments": [second]}).raise_for_status()
    assert client.post(BATCH, json={**plan, "assignments": [first]}).status_code == 409
    assert [row["target_id"] for row in client.get(BINDINGS).json()] == ["second"]


def test_batch_checks_input_and_changed_targets(plan, client):
    first, second = plan["assignments"]
    for rows, status in (([], 422), ([first, first], 422), ([first, {**second, "room_id": "missing"}], 404),
                         ([first, {**second, "target_id": "missing"}], 409),
                         ([first, {**second, "previous_id": "old"}], 422)):
        assert client.post(BATCH, json={**plan, "assignments": rows}).status_code == status
    ha_client.fetch_snapshot.assert_not_awaited()
    ha_client.fetch_snapshot.return_value = SNAPSHOT.model_copy(update={"entities": SNAPSHOT.entities[:1]})
    assert client.post(BATCH, json=plan).status_code == 409
    assert client.get(BINDINGS).json() == []
    ha_client.fetch_snapshot.side_effect = HAError("offline", "离线")
    assert client.post(BATCH, json=plan).status_code == 502
    assert client.get(BINDINGS).json() == []


def test_concurrent_binding_wins_without_committing_first_row(plan, client):
    async def intervening_edit(*args, **kwargs):
        ha_client.fetch_snapshot.side_effect = None
        data = {**plan["assignments"][1], "kind": "device", "previous_id": None, "config_version": 1}
        (await asyncio.to_thread(client.put, "/api/bindings", json=data)).raise_for_status()
        return SNAPSHOT
    ha_client.fetch_snapshot.side_effect = intervening_edit
    assert client.post(BATCH, json=plan).status_code == 409
    assert [b["target_id"] for b in client.get(BINDINGS).json()] == ["second"]
