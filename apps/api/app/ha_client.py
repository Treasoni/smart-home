"""Local Home Assistant snapshots, state notifications and single-light actions."""

import asyncio
import ipaddress
import json
import logging
import re
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from pydantic import BaseModel
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException


class HAError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Device(BaseModel):
    id: str
    name: str
    manufacturer: str | None = None
    model: str | None = None


class Entity(BaseModel):
    entity_id: str
    device_id: str | None = None
    registry_id: str | None = None
    name: str
    state: str
    unit: str | None = None
    can_control: bool = False


class Snapshot(BaseModel):
    version: str
    devices: list[Device]
    entities: list[Entity]


_TIMEOUT_SECONDS = 11
_MAX_BYTES = 8 * 1024 * 1024  # per WebSocket message
_MAX_ROWS = 20000
_LAN = tuple(ipaddress.ip_network(block) for block in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7",
))
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_ENTITY_ID = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*\.[a-z0-9]+(?:_[a-z0-9]+)*")
_INVALID_URL = "请填写本机或局域网内的 Home Assistant 根地址，仅支持 http 或 https。"
_INVALID_DATA = "Home Assistant 返回的数据格式异常，请检查地址和版本。"
_AUTH_FAILED = "Home Assistant 令牌无效或已失效，请重新配置。"
_OFFLINE = "Home Assistant 连接中断或超时，请检查网络和服务。"
_TOO_LARGE = "Home Assistant 返回的数据量超过单次同步上限。"

# WebSocket debug frames include the authentication payload. Never propagate them.
_WS_LOG = logging.Logger("ha.snapshot")
_WS_LOG.disabled = True


def _check_ip(address: str) -> None:
    ip = ipaddress.ip_address(address)
    if not any(ip in network for network in _LAN) or str(ip) == "fd00:ec2::254":
        raise HAError("invalid_url", _INVALID_URL)


def normalize_url(url: str) -> str:
    """Validate the origin now. Resolve DNS only immediately before connecting."""
    url = url.strip()
    if not re.fullmatch(r"https?://[a-z0-9.\[\]:-]+/?", url, re.ASCII | re.IGNORECASE):
        raise HAError("invalid_url", _INVALID_URL)
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise HAError("invalid_url", _INVALID_URL) from None
    if not host or len(host) > 253 or port == 0 or parts.netloc.endswith(":"):
        raise HAError("invalid_url", _INVALID_URL)
    if ":" in host:
        if not re.fullmatch(r"\[[0-9a-f:.]+\](?::[0-9]+)?", parts.netloc.lower()):
            raise HAError("invalid_url", _INVALID_URL)
        _check_ip(host)
        host = f"[{ipaddress.IPv6Address(host)}]"
    elif host.replace(".", "").isdigit():
        try:
            _check_ip(host)
        except ValueError:
            raise HAError("invalid_url", _INVALID_URL) from None
    elif (not all(_LABEL.fullmatch(part) for part in host.split("."))
          or host in {"metadata", "metadata.google.internal", "instance-data.ec2.internal"}
          or re.fullmatch(r"(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*", host)):
        raise HAError("invalid_url", _INVALID_URL)
    default = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")


async def _local_socket(host: str, port: int) -> socket.socket:
    loop = asyncio.get_running_loop()
    addresses = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    # Reject mixed public/private answers too. Connect only to a checked literal.
    for _, _, _, _, endpoint in addresses:
        _check_ip(endpoint[0])
    for family, _, _, _, endpoint in addresses:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.setblocking(False)
            await asyncio.wait_for(loop.sock_connect(sock, endpoint), timeout=3)
            return sock
        except OSError:
            sock.close()
        except BaseException:
            sock.close()
            raise
    raise HAError("offline", "无法连接 Home Assistant，请检查地址和网络。")


async def _receive(ws: ClientConnection) -> dict:
    message = json.loads(await ws.recv())
    if not isinstance(message, dict):
        raise HAError("error", _INVALID_DATA)
    return message


async def _command(ws: ClientConnection, number: int, command: str, **params):
    await ws.send(json.dumps({"id": number, "type": command, **params}))
    reply = await _receive(ws)
    if reply.get("type") != "result" or reply.get("id") != number:
        raise HAError("error", _INVALID_DATA)
    if reply.get("success") is not True:
        if reply.get("error", {}).get("code") in ("unauthorized", "not_allowed", "forbidden"):
            raise HAError("error", "Home Assistant 账号无权执行该操作，请检查权限。")
        if command == "call_service":
            raise HAError("error", "Home Assistant 未能执行灯光控制，请刷新状态。")
        if command == "subscribe_events":
            raise HAError("error", "Home Assistant 无法订阅设备状态。")
        raise HAError("error", "Home Assistant 无法提供设备或实体数据，请检查集成和版本。")
    return reply.get("result")


async def _read(ws: ClientConnection, number: int, command: str, key: str) -> dict:
    rows = await _command(ws, number, command)
    if not isinstance(rows, list):
        raise HAError("error", _INVALID_DATA)
    if len(rows) > _MAX_ROWS:
        raise HAError("error", _TOO_LARGE)
    index = {}
    for item in rows:
        value = item.get(key) if isinstance(item, dict) else None
        if not isinstance(value, str) or not value or len(value) > 255 or value in index:
            raise HAError("error", _INVALID_DATA)
        index[value] = item
    return index


def _light_id(key: str) -> bool:
    return (
        isinstance(key, str) and len(key) <= 255 and key.startswith("light.")
        and key not in ("light.all", "light.none") and _ENTITY_ID.fullmatch(key) is not None
    )


def _snapshot(version: str, states: dict, devices: dict, registry: dict) -> Snapshot:
    inventory = [
        Device(
            id=key,
            name=item.get("name_by_user") or item.get("name") or key,
            manufacturer=item.get("manufacturer"),
            model=item.get("model"),
        )
        for key, item in devices.items()
    ]
    entities = []
    # HA may know about a disabled entity without a state, or have a state
    # without any registry entry. Neither case should create a synthetic device.
    for key in dict.fromkeys([*registry, *states]):
        item = registry.get(key, {})
        state = states.get(key, {})
        attrs = state.get("attributes") or {}
        device_id = item.get("device_id")
        # An entity_id can be reused. Use HA's registry entry id for standalone
        # entities only. A missing parent must never turn into a standalone binding.
        registry_id = item.get("id") if device_id is None else None
        if not isinstance(registry_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,255}", registry_id):
            registry_id = None
        target_available = registry_id is not None or (
            device_id in devices and not devices[device_id].get("disabled_by")
        )
        value = state.get("state") or ("disabled" if item.get("disabled_by") else "unknown")
        unit = attrs.get("unit_of_measurement") or item.get("unit_of_measurement")
        name = item.get("name") or attrs.get("friendly_name") or item.get("original_name") or key
        # Mask before building the snapshot shared by storage and API responses.
        if attrs.get("mode") == "password":
            unit = None
            if value not in ("unknown", "unavailable", "disabled"):
                if value in name:
                    name = key
                value = "已隐藏"
        entities.append(Entity(
            entity_id=key,
            device_id=device_id if device_id in devices else None,
            registry_id=registry_id,
            name=name,
            state=value,
            unit=unit,
            can_control=(
                _light_id(key) and value in ("on", "off")
                and target_available
                and not item.get("disabled_by") and item.get("platform") != "group"
                and "entity_id" not in attrs and not attrs.get("is_hue_group")
            ),
        ))
    return Snapshot(version=version, devices=inventory, entities=entities)


async def _authenticate(ws: ClientConnection, token: str) -> str:
    greeting = await _receive(ws)
    if greeting.get("type") != "auth_required":
        raise HAError("error", _INVALID_DATA)
    await ws.send(json.dumps({"type": "auth", "access_token": token}))
    auth = await _receive(ws)
    if auth.get("type") == "auth_invalid":
        raise HAError("auth_failed", _AUTH_FAILED)
    if auth.get("type") != "auth_ok":
        raise HAError("error", _INVALID_DATA)
    return auth.get("ha_version") or greeting.get("ha_version") or "unknown"


async def _sync(ws: ClientConnection, token: str, version: str, first_id: int = 1) -> Snapshot:
    states = await _read(ws, first_id, "get_states", "entity_id")
    devices = await _read(ws, first_id + 1, "config/device_registry/list", "id")
    registry = await _read(ws, first_id + 2, "config/entity_registry/list", "entity_id")
    result = _snapshot(version, states, devices, registry)
    # Check after decoding and projecting, so JSON escapes cannot hide a reflected credential.
    if json.dumps(token, ensure_ascii=False)[1:-1] in result.model_dump_json():
        raise HAError("error", "Home Assistant 响应包含敏感信息，已停止同步。")
    return result


@asynccontextmanager
async def _connection(url: str, token: str) -> AsyncIterator[tuple[ClientConnection, str, asyncio.Timeout]]:
    origin = normalize_url(url)
    if not token or not token.strip():
        raise HAError("auth_failed", _AUTH_FAILED)
    parts = urlsplit(origin)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    uri = "ws" + origin[4:] + "/api/websocket"
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS) as deadline:
            # A connected socket pins the DNS result and disables redirects.
            # The original hostname is retained for Host, TLS SNI and verification.
            with await _local_socket(parts.hostname, port) as sock:
                async with connect(
                    uri, sock=sock, proxy=None, compression=None, logger=_WS_LOG,
                    open_timeout=4, close_timeout=0.5, max_size=_MAX_BYTES, max_queue=2,
                ) as ws:
                    yield ws, await _authenticate(ws, token), deadline
    except HAError:
        raise
    except InvalidStatus as exc:
        if exc.response.status_code in (401, 403):
            raise HAError("auth_failed", _AUTH_FAILED) from None
        raise HAError("error", "Home Assistant 拒绝连接，请检查根地址和服务配置。") from None
    except ConnectionClosed as exc:
        if exc.sent and exc.sent.code == 1009:
            raise HAError("error", _TOO_LARGE) from None
        raise HAError("offline", _OFFLINE) from None
    except OSError:
        raise HAError("offline", _OFFLINE) from None
    except (WebSocketException, ValueError, TypeError, AttributeError, RecursionError):
        raise HAError("error", _INVALID_DATA) from None


async def fetch_snapshot(url: str, token: str) -> Snapshot:
    async with _connection(url, token) as (ws, version, _):
        return await _sync(ws, token, version)


async def set_light(
    url: str, token: str, entity_id: str, state: str,
    authorize: Callable[[Snapshot], Awaitable[None]],
) -> Snapshot:
    if not _light_id(entity_id) or state not in ("on", "off"):
        raise HAError("error", "只能开启或关闭一盏灯。")
    async with _connection(url, token) as (ws, version, _):
        snapshot = await _sync(ws, token, version)
        target = next((item for item in snapshot.entities if item.entity_id == entity_id), None)
        if target is None or not target.can_control:
            raise HAError("error", "灯具不可用或不支持单独控制，请刷新设备。")
        needs_change = target.state != state
        await authorize(snapshot)
        if not needs_change:
            return snapshot
        await _command(
            ws, 4, "call_service", domain="light", service="turn_" + state,
            target={"entity_id": entity_id},
        )
        # Service acceptance alone doesn't confirm the new state. Never retry a write.
        return await _sync(ws, token, version, first_id=5)


async def watch_states(
    url: str, token: str, changed: Callable[[str], Awaitable[None]],
) -> None:
    async with _connection(url, token) as (ws, _, deadline):
        await _command(ws, 1, "subscribe_events", event_type="state_changed")
        # Only the handshake and subscription use the round-trip deadline.
        # WebSocket ping/pong detects connection loss when no events arrive.
        deadline.reschedule(None)
        await changed("")
        while True:
            message = await _receive(ws)
            event = message.get("event", {})
            if (message.get("type") != "event" or message.get("id") != 1
                    or event.get("event_type") != "state_changed"):
                raise HAError("error", _INVALID_DATA)
            key = event.get("data", {}).get("entity_id")
            if not isinstance(key, str) or len(key) > 255 or not _ENTITY_ID.fullmatch(key) or token in key:
                raise HAError("error", _INVALID_DATA)
            del message, event
            await changed(key)
