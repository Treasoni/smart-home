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
IMPORT_MODES = {"onboard", "installed", "imported", "paired", "expired", "legacy", "partial", "restricted", "many"}
LAMP = "light.floor_lamp"
STRIP = "light.strip"
strip_state = "off"
lamp_state = "on"
imported_lights = {"light.mi": "off", "light.wifi": "off"}
subscriptions = {}
calls = []


async def change_lamp(state, entity=LAMP):
    global lamp_state, strip_state
    if entity in imported_lights:
        old, imported_lights[entity] = imported_lights[entity], state
    elif entity == STRIP:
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
    if mode in IMPORT_MODES and request.path in {
        "/marketplace/repository?owner=XiaoMi&repository=ha_xiaomi_home&category=integration",
        "/config/integrations/dashboard/add?domain=xiaomi_home", "/config/integrations",
        "/marketplace/repository?owner=AlexxIT&repository=SonoffLAN&category=integration",
        "/config/integrations/dashboard/add?domain=sonoff",
    }:
        return connection.respond(HTTPStatus.OK, "Isolated HA onboarding page")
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
    if request.path in ({"/mode/normal", "/mode/updated", "/mode/offline", "/mode/accepted", "/mode/dual"}
                        | {"/mode/" + name for name in IMPORT_MODES}):
        mode = request.path.split("/")[-1]
        if mode in {"normal", "dual"}:
            calls.clear()
            imported_lights.update(dict.fromkeys(imported_lights, "off"))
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
    if mode in IMPORT_MODES:
        devices[0].update(config_entry_id="bridge", area_id="living")
        devices[1].update(config_entries=["sensors"])
        if mode in {"imported", "paired", "expired", "partial"}:
            devices.extend([
                dict(id="mi-lamp", name="米家灯", manufacturer="Yeelight", config_entry_id="mi", area_id="living"),
                dict(id="other", name="同名厂商的旧协议灯", manufacturer="Xiaomi", config_entry_id="old"),
            ])
            rows.extend([("light.mi", "mi-lamp", "灯", imported_lights["light.mi"], None),
                         ("light.legacy", "other", "旧灯", "on", None)])
            if mode != "partial":
                devices.append(dict(id="mi-sensor", name="门厅感应", manufacturer="Xiaomi",
                                    model_id="xiaomi.motion.pir1", config_entry_id="mi", area_id="unmapped"))
                rows.append(("sensor.lux", "mi-sensor", "照度", "150", "lx"))
        if mode == "many":
            for i in range(34):
                key = "extra-" + str(i)
                device = dict(id=key, name="备选灯 " + str(i), area_id="living", config_entry_id="bridge")
                if i < 2:
                    device["connections"] = [["mac", "shared-test-connection"]]
                devices.append(device)
                rows.append(("light.extra_" + str(i), key, "灯", "off", None))
        if mode == "paired":
            devices.append(dict(id="wifi", name="书房台灯", config_entry_id="wifi", area_id="study"))
            rows.append(("light.wifi", "wifi", "台灯", imported_lights["light.wifi"], None))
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


def onboarding_result(kind, domain):
    if mode == "restricted":
        return None
    entries = [dict(entry_id="bridge", domain="hue", state="loaded"),
               dict(entry_id="sensors", domain="zha", state="loaded")]
    flows = [dict(handler="yeelight", flow_id="candidate", context={
        "source": "zeroconf", "title_placeholders": {"name": "书房台灯", "url": "not-a-public-url"},
    })]
    if mode in {"imported", "paired", "expired", "partial"}:
        entries.extend([dict(entry_id="mi", domain="xiaomi_home", state="loaded"),
                        dict(entry_id="old", domain="xiaomi_miio", state="loaded")])
    if mode == "paired":
        entries.append(dict(entry_id="wifi", domain="yeelight", state="loaded"))
        flows.clear()
    if mode == "expired":
        flows.append(dict(handler="xiaomi_home", flow_id="expired", context={"source": "reauth"}))
    return {
        "config_entries/get": entries,
        "config/area_registry/list": [{"area_id": "living", "name": "客厅"}, {"area_id": "study", "name": "书房"}],
        "config_entries/flow/progress": flows,
        "get_config": {"components": [] if mode == "legacy" else ["marketplace"]},
        "manifest/get": None if mode in {"onboard", "legacy"} else {"domain": domain, "config_flow": True},
    }.get(kind)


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
        await send("auth_ok", ha_version="2026.10.4" if mode == "legacy" else VERSION)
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
                       (mode == "dual" and command.get("target") == {"entity_id": STRIP}) or
                       (mode == "paired" and any(command.get("target") == {"entity_id": lamp}
                                                 for lamp in imported_lights)))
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
            elif mode in IMPORT_MODES:
                result = onboarding_result(kind, command.get("integration"))
                if result is None:
                    code = "not_found" if kind == "manifest/get" and mode != "restricted" else "unknown_command"
                    await send("result", id=number, success=False, error={"code": code})
                    continue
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
