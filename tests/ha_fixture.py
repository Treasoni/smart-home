"""Loopback-only WebSocket fixture for Playwright and disposable Compose tests."""

import asyncio
import json
import os
from http import HTTPStatus
from uuid import uuid4

from websockets.exceptions import ConnectionClosed
from websockets.asyncio.server import serve

TOKEN = os.environ["SMART_HOME_E2E_HA_TOKEN"]
VERSION = "2026.12.3"
mode = "normal"
LAMP = "light.floor_lamp"
STRIP = "light.strip"
strip_state = "off"
lamp_state = "on"
subscriptions = {}
calls = []


async def change_lamp(state, entity=LAMP):
    global lamp_state, strip_state
    if entity == STRIP:
        old, strip_state = strip_state, state
    else:
        old, lamp_state = lamp_state, state
    context = {"id": uuid4().hex}
    row = next(item for item in snapshot(mode == "updated")["get_states"] if item["entity_id"] == entity)
    event = {
        "event_type": "state_changed",
        "context": context,
        "data": {
            "entity_id": entity,
            "old_state": {"state": old},
            "new_state": {**row, "context": context},
        },
    }
    for client, listeners in list(subscriptions.items()):
        try:
            for number, event_type in list(listeners.items()):
                if event_type == event["event_type"]:
                    await client.send(json.dumps({"type": "event", "id": number, "event": event}))
        except ConnectionClosed:
            subscriptions.pop(client, None)
    return context


async def process_request(connection, request):
    global mode, lamp_state, strip_state
    if request.path == "/health":
        return connection.respond(HTTPStatus.OK, "ready")
    if request.path == "/config/integrations/dashboard/add?domain=hue":
        # A real cross-origin navigation that stops before any configuration.
        return connection.respond(HTTPStatus.OK, "Test integration prompt")
    if request.path == "/marketplace":
        return connection.respond(HTTPStatus.OK, "Test Marketplace")
    if request.path == "/calls":
        response = connection.respond(HTTPStatus.OK, json.dumps(calls))
        del response.headers["Content-Type"]
        response.headers["Content-Type"] = "application/json"
        return response
    if request.path in {"/external/on", "/external/off"}:
        await change_lamp(request.path.rsplit("/", 1)[1])
        return connection.respond(HTTPStatus.OK, lamp_state)
    if request.path in {"/mode/normal", "/mode/updated", "/mode/offline", "/mode/accepted", "/mode/dual"}:
        mode = request.path.split("/")[-1]
        if mode in {"normal", "dual"}:
            calls.clear()
            strip_state = "off"
            lamp_state = "on"
        elif mode == "updated":
            lamp_state = "off"
        elif mode == "offline":
            for client in list(subscriptions):
                await client.close()
        return connection.respond(HTTPStatus.OK, mode)
    if request.path != "/api/websocket":
        return connection.respond(HTTPStatus.NOT_FOUND, "Unknown test endpoint")


def snapshot(updated):
    devices = [
        dict(id="floor", name="Floor Lamp", name_by_user="客厅落地灯", manufacturer="Philips Hue", model="Signe"),
        dict(id="meter", name="书房温湿度计", manufacturer="Aqara", model="T1"),
        dict(id="plug", name="玄关插座", manufacturer="Shelly", model="Plug S"),
    ]
    rows = [
        (LAMP, "floor", "落地灯", lamp_state, None),
        ("sensor.study_temperature", "meter", "书房温度", "23.5", "°C"),
        ("sensor.study_humidity", "meter", "书房湿度", "56", "%"),
        ("sun.sun", None, "太阳", "above_horizon", None),
        ("switch.plug", "plug", "插座", "unavailable", None),
    ]
    if mode == "dual":
        devices[0]["name_by_user"] = "双路控制器"
        # The string "floor" is also the dual controller's device ID.
        devices[1]["model"] = "Floor sensor"
        rows[0] = (LAMP, "floor", "主灯", lamp_state, None)
        rows.append((STRIP, "floor", "灯带", strip_state, None))
    if updated:
        devices.pop()
        rows.pop()
    return {
        "get_states": [
            dict(entity_id=key, state=value, attributes={
                "friendly_name": name, "unit_of_measurement": unit, "extra": "fixture-private-attribute",
            }) for key, _, name, value, unit in rows
        ],
        "config/device_registry/list": devices,
        "config/entity_registry/list": [
            dict(id="entry-" + key.replace(".", "-"), entity_id=key, device_id=device) for key, device, *_ in rows
        ],
    }


async def handle(ws):
    async def send(kind, **fields):
        await ws.send(json.dumps(dict(type=kind, **fields)))

    if mode == "offline":
        return
    listeners = {}
    subscriptions[ws] = listeners
    try:
        await send("auth_required", ha_version=VERSION)
        if json.loads(await ws.recv()) != {"type": "auth", "access_token": TOKEN}:
            await send("auth_invalid", message="Test authentication rejected")
            return
        await send("auth_ok", ha_version=VERSION)
        async for message in ws:
            if mode == "offline":
                return
            command = json.loads(message)
            number = command["id"]
            kind = command["type"]
            if kind == "subscribe_events" and command.get("event_type") in {
                "state_changed", "device_registry_updated", "entity_registry_updated",
            }:
                listeners[number] = command["event_type"]
                result = None
            elif kind == "config/entity_registry/get":
                registry = snapshot(mode == "updated")["config/entity_registry/list"]
                result = next((item for item in registry if item["entity_id"] == command.get("entity_id")), None)
                if result is None:
                    await send("result", id=number, success=False, error={"code": "not_found"})
                    continue
            elif (kind == "call_service" and command.get("domain") == "light"
                  and (command.get("target") == {"entity_id": LAMP} or
                       (mode == "dual" and command.get("target") == {"entity_id": STRIP}))
                  and command.get("service") in ("turn_on", "turn_off")):
                service = command["service"]
                entity = command["target"]["entity_id"]
                calls.append({"entity_id": entity, "service": service})
                # An accepted command may take effect later, with no usable push.
                context = {"id": uuid4().hex} if mode == "accepted" else await change_lamp(
                    "on" if service == "turn_on" else "off", entity,
                )
                result = {"context": context}
            elif kind in {"get_states", "config/device_registry/list", "config/entity_registry/list"}:
                result = snapshot(mode == "updated")[kind]
            else:
                await send("result", id=number, success=False, error={"code": "invalid_format"})
                continue
            await send("result", id=number, success=True, result=result)
    except ConnectionClosed:
        pass
    finally:
        subscriptions.pop(ws, None)


async def main():
    port = int(os.getenv("SMART_HOME_E2E_HA_PORT", "18733"))
    async with serve(handle, "127.0.0.1", port, process_request=process_request) as server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
