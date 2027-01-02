"""On-demand guidance for the administrator. No account data in the snapshot."""

import json
import re
from collections import defaultdict

from pydantic import BaseModel

from . import ha_client as ha

_PROJECTS = ("xiaomi_home", "sonoff", "localtuya", "xiaomi_miot")
_DOMAIN = re.compile(r"[a-z0-9_]{1,64}")
_DISCOVERY = {"zeroconf", "ssdp", "dhcp", "bluetooth", "homekit", "mqtt", "usb", "discovery", "integration_discovery"}


class Origin(BaseModel):
    domain: str | None
    area: str | None
    model_id: str | None
    group: str | None


class Candidate(BaseModel):
    domain: str
    name: str | None


class Guidance(BaseModel):
    marketplace: bool | None
    installed: dict[str, bool | None]
    sources: dict[str, Origin]
    configurations: dict[str, list[str]] | None
    areas_available: bool
    discoveries: list[Candidate] | None
    reauth: list[str]


def _label(value) -> str | None:
    if (isinstance(value, str) and 0 < len(value) <= 128 and value.isprintable()
            and "://" not in value and value.strip()):
        return value.strip()
    return None


def _domain(value) -> str | None:
    return value if isinstance(value, str) and _DOMAIN.fullmatch(value) else None


def _rows(value, key: str) -> dict[str, dict] | None:
    if not isinstance(value, list) or len(value) > ha._MAX_ROWS:
        return None
    rows = {}
    for item in value:
        identifier = item.get(key) if isinstance(item, dict) else None
        if not isinstance(identifier, str) or not 0 < len(identifier) <= 255 or identifier in rows:
            return None
        rows[identifier] = item
    return rows


def _source(row: dict, domains: dict[str, str]) -> str | None:
    # HA now has one entry per device. Older registries can have several.
    primary = row.get("config_entry_id") or row.get("primary_config_entry")
    if isinstance(primary, str):
        return domains.get(primary)
    entries = row.get("config_entries")
    if not isinstance(entries, list) or not all(isinstance(key, str) for key in entries):
        return None
    matches = {domains.get(key) for key in entries}
    return matches.pop() if len(matches) == 1 else None


def duplicate_groups(devices: dict[str, dict]) -> dict[str, str]:
    # Match HA's list_linked_devices rule in one pass, without returning MACs,
    # serial numbers or identifiers. Never infer identity from the display name.
    seen: dict[tuple[str, str, str], str] = {}
    linked = defaultdict(set)
    for key, row in devices.items():
        if row.get("parent_device_id"):
            continue
        for field in ("connections", "identifiers"):
            pairs = row.get(field)
            if not isinstance(pairs, list):
                continue
            for pair in pairs:
                if (not isinstance(pair, list) or len(pair) != 2
                        or not all(isinstance(v, str) and 0 < len(v) <= 255 for v in pair)):
                    continue
                other = seen.setdefault((field, *pair), key)
                if other != key:
                    linked[key].add(other)
                    linked[other].add(key)
    # A single registry ID identifies a review group. Keep the response linear
    # even when many entries use the same connection or overlap transitively.
    groups = {}
    for key in sorted(linked):
        if key in groups:
            continue
        pending = [key]
        while pending:
            item = pending.pop()
            if item not in groups:
                groups[item] = key
                pending.extend(linked[item])
    return groups


def _installed(domain: str, manifest) -> bool | None:
    if isinstance(manifest, dict) and manifest.get("domain") == domain and manifest.get("config_flow") is True:
        return True
    return False if manifest is False else None


def project(devices: dict[str, dict], entries, areas, flows, config, manifests) -> Guidance:
    if isinstance(config, dict) and config.get("state") in (
        "NOT_RUNNING", "STARTING", "STOPPING", "FINAL_WRITE", "STOPPED",
    ):
        # Early registry responses can look empty while HA is restarting.
        raise ha.HAError("offline", "Home Assistant 正在启动或停止，请稍后重新检查。")
    records = _rows(entries, "entry_id")
    rooms = _rows(areas, "area_id")
    pending = _rows(flows, "flow_id")
    domains = {}
    states = defaultdict(set)
    for key, row in (records or {}).items():
        domain = _domain(row.get("domain"))
        if not domain or row.get("source") == "ignore":
            continue
        domains[key] = domain
        state = row.get("state")
        if row.get("disabled_by"):
            state = "disabled"
        states[domain].add(state if state in (
            "loaded", "setup_retry", "setup_error", "not_loaded", "failed_unload", "disabled",
        ) else "pending")

    candidates = []
    reauth = set()
    for item in (pending or {}).values():
        domain = _domain(item.get("handler"))
        context = item.get("context")
        if not domain or not isinstance(context, dict):
            continue
        source = context.get("source")
        if source == "reauth":
            reauth.add(domain)
        elif isinstance(source, str) and source in _DISCOVERY:
            titles = context.get("title_placeholders")
            name = _label(titles.get("name")) if isinstance(titles, dict) else None
            candidates.append(Candidate(domain=domain, name=name))

    sources = {}
    groups = duplicate_groups(devices)
    for key, row in devices.items():
        area = row.get("area_id")
        room = (rooms or {}).get(area) if isinstance(area, str) else None
        sources[key] = Origin(
            domain=_source(row, domains), area=_label(room.get("name")) if room else None,
            model_id=_label(row.get("model_id")), group=groups.get(key),
        )

    components = config.get("components") if isinstance(config, dict) else None
    available = manifests if isinstance(manifests, dict) else {}
    return Guidance(
        marketplace="marketplace" in components if isinstance(components, list) else None,
        installed={name: _installed(name, available.get(name)) for name in _PROJECTS},
        sources=sources, areas_available=rooms is not None,
        configurations={name: sorted(values) for name, values in states.items()} if records is not None else None,
        discoveries=candidates if pending is not None else None, reauth=sorted(reauth),
    )


async def inspect(url: str, token: str) -> tuple[ha.Snapshot, Guidance]:
    # Keep optional commands off the background sync and light-control paths.
    devices = {}
    async with ha._connection(url, token) as (ws, version, _):
        snapshot = await ha._sync(ws, token, version, device_rows=devices)
        result = project(
            devices,
            await ha._command(ws, 4, "config_entries/get", optional=True),
            await ha._command(ws, 5, "config/area_registry/list", optional=True),
            await ha._command(ws, 6, "config_entries/flow/progress", optional=True),
            await ha._command(ws, 7, "get_config", optional=True),
            {name: await ha._command(ws, number, "manifest/get", optional=True, integration=name)
             for number, name in enumerate(_PROJECTS, 8)},
        )
        if json.dumps(token, ensure_ascii=False)[1:-1] in result.model_dump_json():
            raise ha.HAError("error", "Home Assistant 响应包含敏感信息，已停止同步。")
        return snapshot, result
