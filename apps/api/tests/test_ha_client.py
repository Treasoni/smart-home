"""Isolated HA protocol checks. All connections terminate at loopback fixtures."""

import asyncio
import json
import logging
import socket
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from websockets.asyncio.server import serve

from app import ha_client as ha

TOKEN = "synthetic-only-credential"
COMMANDS = ("get_states", "config/device_registry/list", "config/entity_registry/list")


@pytest.mark.parametrize(("url", "expected"), [
    (" HTTPS://HomeAssistant:443/ ", "https://homeassistant"),
    ("http://localhost:8123/", "http://localhost:8123"),
    ("http://host.docker.internal", "http://host.docker.internal"),
    ("http://192.168.0.2:80", "http://192.168.0.2"),
    ("http://[::1]:8123", "http://[::1]:8123"),
    ("http://[fd00::1]", "http://[fd00::1]"),
    ("https://ha.example.lan", "https://ha.example.lan"),
])
def test_normalize(url, expected):
    assert ha.normalize_url(url) == expected


@pytest.mark.parametrize("url", [
    "ftp://localhost", "ws://localhost", "http://user:pass@localhost", "http://host:",
    "http://localhost/?", "http://localhost#", "http://localhost/api", "http://localhost//",
    "http://localhost:65536", "http://localhost:0", "http://localhost\\foo",
    "http://user%40host", "http://1.1.1.1", "http://0.0.0.0", "http://169.254.169.254",
    "http://metadata.google.internal", "http://[fd00:ec2::254]", "http://[fe80::1]",
    "http://[::ffff:127.0.0.1]", "http://[ff02::1]", "http://[::]", "http://[::1]junk",
    "http://224.0.0.1", "http://127.1", "http://2130706433", "http://0x7f000001",
    "http://100.100.100.200", "http://localhost\n:8123", "http://[not-ip]",
])
def test_reject_unsafe_urls(url):
    with pytest.raises(ha.HAError) as error:
        ha.normalize_url(url)
    assert error.value.code == "invalid_url"
    assert url not in error.value.message


async def run_server(handler, host="127.0.0.1", *, operation=ha.fetch_snapshot, **options):
    async with serve(handler, "127.0.0.1", 0, **options) as server:
        port = server.sockets[0].getsockname()[1]
        return await operation(f"http://{host}:{port}", TOKEN)


async def authenticate(ws):
    assert ws.request.path == "/api/websocket"
    await ws.send(json.dumps({"type": "auth_required", "ha_version": "2026.12"}))
    assert json.loads(await ws.recv()) == {"type": "auth", "access_token": TOKEN}


async def respond(ws, results):
    await authenticate(ws)
    await ws.send('{"type":"auth_ok"}')
    await snapshot_rows(ws, results)


async def snapshot_rows(ws, results, start=1):
    for number, rows in enumerate(results, start):
        assert json.loads(await ws.recv()) == {"id": number, "type": COMMANDS[number - start]}
        await ws.send(json.dumps({"type": "result", "id": number, "success": True, "result": rows}))


def test_snapshot_with_unpaired_records_and_pinned_dns(monkeypatch):
    queries = []

    async def resolver(loop, host, port, **kwargs):
        queries.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    async def handler(ws):
        assert ws.request.headers["Host"].startswith("ha.example.lan:")
        await respond(ws, [
            [
                {"entity_id": "light.a", "state": "unavailable", "attributes": {"extra": "private"}},
                {"entity_id": "sensor.a", "state": "unknown",
                 "attributes": {"friendly_name": "温度", "unit_of_measurement": "°C"}},
            ],
            [
                {"id": "a", "name": "L1", "name_by_user": "灯", "manufacturer": "X", "model": "1",
                 "serial_number": "private"},
                {"id": "b", "name": "桥"},
            ],
            [
                {"entity_id": "light.a", "name": "主灯", "device_id": "a"},
                {"entity_id": "switch.b", "device_id": "a", "disabled_by": "user"},
                {"entity_id": "sensor.b", "device_id": "missing", "original_name": "湿度"},
            ],
        ])

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolver)
    monkeypatch.setenv("WS_PROXY", "http://127.0.0.1:1")
    result = asyncio.run(run_server(handler, "ha.example.lan"))
    assert queries == ["ha.example.lan"]
    assert result.version == "2026.12"
    assert result.devices == [
        ha.Device(id="a", name="灯", manufacturer="X", model="1"),
        ha.Device(id="b", name="桥"),
    ]
    entities = {item.entity_id: item for item in result.entities}
    assert len(entities) == 4
    assert entities["sensor.a"] == ha.Entity(entity_id="sensor.a", name="温度", state="unknown", unit="°C")
    assert entities["light.a"] == ha.Entity(entity_id="light.a", name="主灯", device_id="a", state="unavailable")
    assert entities["switch.b"].state == "disabled"
    assert entities["sensor.b"].device_id is None
    assert entities["sensor.b"].state == "unknown"
    assert "private" not in result.model_dump_json()


def test_password_state_and_unit_are_removed_before_serializing():
    async def handler(ws):
        await respond(ws, [
            [
                {"entity_id": "text.code", "state": "private-code",
                 "attributes": {"mode": "password", "unit_of_measurement": "private-unit"}},
                {"entity_id": "input_text.pin", "state": "private-pin",
                 "attributes": {"mode": "password", "friendly_name": "PIN private-pin"}},
                {"entity_id": "input_text.note", "state": "hello", "attributes": {"mode": "text"}},
            ],
            [{"id": "a", "name": "设备"}],
            [{"entity_id": "text.code", "device_id": "a", "name": "密码",
              "unit_of_measurement": "private-fallback"}],
        ])

    result = asyncio.run(run_server(handler))
    assert "private-" not in result.model_dump_json()
    entities = {item.entity_id: item for item in result.entities}
    assert entities["text.code"] == ha.Entity(
        entity_id="text.code", device_id="a", name="密码", state="已隐藏", unit=None,
    )
    assert entities["input_text.pin"].state == "已隐藏"
    assert entities["input_text.pin"].device_id is None
    assert entities["input_text.note"].state == "hello"


@pytest.mark.parametrize("status", ["unknown", "unavailable", "disabled"])
def test_password_keeps_unavailable_status_without_unit(status):
    result = ha._snapshot(
        "2026.12",
        {"text.code": {"state": status, "attributes": {"mode": "password"}}},
        {},
        {"text.code": {"unit_of_measurement": "private-fallback"}},
    )
    assert result.entities[0].state == status
    assert result.entities[0].unit is None


def test_mixed_dns_rejected_before_connect(monkeypatch):
    async def resolver(loop, host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in ("127.0.0.1", "203.0.113.1")]

    async def forbidden(*args, **kwargs):
        pytest.fail("Invalid addresses must fail before connecting")

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolver)
    monkeypatch.setattr(asyncio.BaseEventLoop, "sock_connect", forbidden)
    with pytest.raises(ha.HAError) as error:
        asyncio.run(ha.fetch_snapshot("http://ha.example.lan", TOKEN))
    assert error.value.code == "invalid_url"


@pytest.mark.parametrize(("case", "code"), [
    ("auth", "auth_failed"), ("permission", "error"), ("echo", "error"),
    ("broken", "error"), ("wrong_id", "error"), ("disconnect", "offline"),
    ("timeout", "offline"), ("oversize", "error"),
])
def test_failure_is_sanitized(case, code, monkeypatch, caplog):
    async def handler(ws):
        if case == "echo":
            return await respond(ws, [[{"entity_id": "light.a", "state": TOKEN}], [], []])
        await authenticate(ws)
        if case == "auth":
            return await ws.send('{"type":"auth_invalid","message":"private-error"}')
        await ws.send('{"type":"auth_ok"}')
        await ws.recv()
        if case == "permission":
            return await ws.send(json.dumps({"type": "result", "id": 1, "success": False,
                                             "error": {"code": "unauthorized", "message": "private-error"}}))
        if case == "disconnect":
            return await ws.close(reason="private-error")
        if case == "timeout":
            return await ws.wait_closed()
        if case == "oversize":
            return await ws.send("a" * 2048)
        if case == "wrong_id":
            return await ws.send('{"type":"result","id":5,"success":true,"result":[]}')
        await ws.send("private-error")

    if case == "timeout":
        monkeypatch.setattr(ha, "_TIMEOUT_SECONDS", 0.4)
    if case == "oversize":
        monkeypatch.setattr(ha, "_MAX_BYTES", 1024)
    caplog.set_level(logging.DEBUG, logger="websockets.client")
    with pytest.raises(ha.HAError) as error:
        asyncio.run(run_server(handler))
    assert error.value.code == code
    if case == "permission":
        assert "权限" in error.value.message
    for value in (TOKEN, "private-error"):
        assert value not in str(error.value)
        assert value not in caplog.text


def test_redirect_is_never_followed():
    visits = []

    async def redirect(connection, request):
        visits.append(request.path)
        response = connection.respond(302, "moved")
        response.headers["Location"] = "/other"
        return response

    async def handler(ws):
        pytest.fail("redirects must stop before authentication")

    with pytest.raises(ha.HAError):
        asyncio.run(run_server(handler, process_request=redirect))
    assert visits == ["/api/websocket"]


LAMP = "light.floor_lamp"


def lamp_rows(state="on"):
    return [
        [{"entity_id": LAMP, "state": state}],
        [{"id": "floor", "name": "落地灯"}],
        [{"entity_id": LAMP, "device_id": "floor", "platform": "hue", "id": "registry-floor",
          "unique_id": "private-provider-id"}],
    ]


@pytest.mark.parametrize(("entity_id", "state"), [
    ("switch.plug", "off"), ("light.all", "on"), ("light.none", "on"),
    ("light.a,light.b", "on"), ("light.*", "off"), ("light.a.b", "off"),
    ("light.a\n", "on"), ("light.a__b", "off"), ("light._a", "off"),
    ("light.a_", "off"), (LAMP, "toggle"), (LAMP, "turn_off"),
])
def test_invalid_light_action_never_connects(monkeypatch, entity_id, state):
    dial = AsyncMock()
    monkeypatch.setattr(ha, "_local_socket", dial)
    with pytest.raises(ha.HAError):
        asyncio.run(ha.set_light("http://localhost", TOKEN, entity_id, state, AsyncMock()))
    dial.assert_not_awaited()


@pytest.mark.parametrize(("before", "after"), [("on", "off"), ("off", "on")])
@pytest.mark.parametrize("standalone", [True, False])
def test_single_light_roundtrip_and_authorization_order(before, after, standalone):
    steps = []

    def rows(state):
        results = lamp_rows(state)
        if standalone:
            results[1] = []
            results[2][0]["device_id"] = None
        return results

    async def handler(ws):
        await respond(ws, rows(before))
        steps.append(json.loads(await ws.recv()))
        await ws.send('{"type":"result","id":4,"success":true,"result":{"context":{}}}')
        await snapshot_rows(ws, rows(after), start=5)

    async def authorize(snapshot):
        steps.append((snapshot.entities[0].state, snapshot.entities[0].can_control))

    async def operate(url, token):
        return await ha.set_light(url, token, LAMP, after, authorize)

    snapshot = asyncio.run(run_server(handler, operation=operate))
    assert steps == [(before, True), {
        "type": "call_service", "id": 4, "domain": "light",
        "service": "turn_" + after, "target": {"entity_id": LAMP},
    }]
    assert snapshot.entities[0].state == after
    assert snapshot.entities[0].device_id == (None if standalone else "floor")
    assert snapshot.entities[0].registry_id == ("registry-floor" if standalone else None)
    assert "private-provider-id" not in snapshot.model_dump_json()


@pytest.mark.parametrize("registry_id", [None, "", "  ", "\n", 42, "x" * 256])
def test_standalone_light_requires_valid_registry_id(registry_id):
    entry = {"id": registry_id, "unique_id": "private-provider-id"}
    snapshot = ha._snapshot("test", {LAMP: {"state": "on"}}, {}, {LAMP: entry})
    assert snapshot.entities[0].registry_id is None
    assert not snapshot.entities[0].can_control
    assert "private-provider-id" not in snapshot.model_dump_json()


def test_registry_id_only_for_standalone_entities():
    result = ha._snapshot("test", {}, {"floor": {}}, {
        "sensor.a": {"id": "standalone"},
        "sensor.b": {"id": "attached", "device_id": "floor"},
        "sensor.c": {"id": "missing-parent", "device_id": "missing"},
    })
    assert [entity.registry_id for entity in result.entities] == ["standalone", None, None]


def test_reused_light_name_cannot_bypass_authorization():
    rows = lamp_rows("off")
    rows[2][0].update(device_id=None, id="new-entry")
    commands = []

    async def handler(ws):
        await respond(ws, rows)
        async for message in ws:
            commands.append(message)
            break

    async def authorize(snapshot):
        if snapshot.entities[0].registry_id != "old-entry":
            raise HTTPException(status_code=404)

    async def operate(url, token):
        return await ha.set_light(url, token, LAMP, "on", authorize)

    with pytest.raises(HTTPException) as error:
        asyncio.run(run_server(handler, operation=operate))
    assert error.value.status_code == 404
    assert not commands


@pytest.mark.parametrize("case", [
    "revoked", "already_on", "unavailable", "unknown", "orphan", "missing", "entity_disabled",
    "device_disabled", "group", "group_members", "hue_group", "echo", "state_only", "no_id",
])
def test_no_service_call_for_unavailable_groups_or_revoked_access(case):
    rows = lamp_rows("on" if case == "already_on" else "off")
    if case in ("unknown", "unavailable"):
        rows[0][0]["state"] = case
    if case == "missing":
        rows = [[], [], []]
    if case == "orphan":
        rows[1] = []
    if case == "state_only":
        rows[2] = []
    if case == "no_id":
        rows[2][0].pop("id")
        rows[2][0]["device_id"] = None
    if case == "entity_disabled":
        rows[2][0]["disabled_by"] = "user"
    if case == "device_disabled":
        rows[1][0]["disabled_by"] = "user"
    if case == "group":
        rows[2][0]["platform"] = "group"
    if case == "group_members":
        rows[0][0]["attributes"] = {"entity_id": ["light.one", "light.two"]}
    if case == "hue_group":
        rows[0][0]["attributes"] = {"is_hue_group": True}
    if case == "echo":
        rows[1][0]["name"] = TOKEN
    commands = []
    denied = HTTPException(status_code=403)
    authorize = AsyncMock(side_effect=denied if case == "revoked" else None)

    async def handler(ws):
        await respond(ws, rows)
        async for message in ws:
            commands.append(message)
            break

    async def operate(url, token):
        return await ha.set_light(url, token, LAMP, "on", authorize)

    if case == "already_on":
        result = asyncio.run(run_server(handler, operation=operate))
        assert result.entities[0].state == "on"
        authorize.assert_awaited_once()
    elif case == "revoked":
        with pytest.raises(HTTPException) as error:
            asyncio.run(run_server(handler, operation=operate))
        assert error.value is denied
    else:
        with pytest.raises(ha.HAError) as error:
            asyncio.run(run_server(handler, operation=operate))
        assert error.value.code == "error"
        authorize.assert_not_awaited()
    assert not commands


@pytest.mark.parametrize("case", ["disconnected", "rejected", "no_change", "echo_after_write"])
def test_unconfirmed_control_never_replays_or_invents_state(case):
    calls = []

    async def handler(ws):
        await respond(ws, lamp_rows())
        calls.append(json.loads(await ws.recv()))
        if case == "disconnected":
            return
        if case == "rejected":
            await ws.send(json.dumps({"type": "result", "id": 4, "success": False,
                                      "error": {"code": "unauthorized", "message": TOKEN}}))
            return
        await ws.send('{"type":"result","id":4,"success":true}')
        await snapshot_rows(ws, lamp_rows(TOKEN if case == "echo_after_write" else "on"), start=5)

    async def operate(url, token):
        return await ha.set_light(url, token, LAMP, "off", AsyncMock())

    if case == "no_change":
        assert asyncio.run(run_server(handler, operation=operate)).entities[0].state == "on"
    else:
        with pytest.raises(ha.HAError) as error:
            asyncio.run(run_server(handler, operation=operate))
        assert TOKEN not in str(error.value)
        assert error.value.code == ("offline" if case == "disconnected" else "error")
    assert len(calls) == 1
    assert calls[0]["service"] == "turn_off"


@pytest.mark.parametrize("case", ["normal", "rejected", "wrong_id", "other_event", "reflected"])
def test_watch_states_only_forwards_ids_and_reports_disconnect(case):
    seen = []

    async def handler(ws):
        await respond(ws, [])
        assert json.loads(await ws.recv()) == {"type": "subscribe_events", "event_type": "state_changed", "id": 1}
        if case == "rejected":
            await ws.send(json.dumps({"type": "result", "id": 1, "success": False,
                                      "error": {"code": "unauthorized", "message": TOKEN}}))
            return
        await ws.send('{"type":"result","id":1,"success":true,"result":null}')
        await ws.send(json.dumps({
            "type": "event", "id": 2 if case == "wrong_id" else 1,
            "event": {
                "event_type": "other" if case == "other_event" else "state_changed",
                "data": {"entity_id": TOKEN if case == "reflected" else LAMP, "new_state": {"private": TOKEN}},
            },
        }))

    async def changed(key, receipt):
        assert receipt is None
        seen.append(key)

    async def operate(url, token):
        await ha.watch_states(url, token, changed)

    with pytest.raises(ha.HAError) as error:
        asyncio.run(run_server(handler, operation=operate))
    assert TOKEN not in str(error.value)
    assert error.value.code == ("offline" if case == "normal" else "error")
    assert seen == (["", LAMP] if case == "normal" else [] if case == "rejected" else [""])
