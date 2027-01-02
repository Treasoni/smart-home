"""Disposable HA Core + Xiaomi Home callback smoke. No real login or LAN target."""

import argparse
import asyncio
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/api")]

from app import ha_client, ha_onboarding
from deploy.updater import bundled_ha, engine

XIAOMI_SHA256 = "ec28afff5c6a2c3705ec4efc5a75f758b71bb5721726a2cc2fed1a6230fba9ad"
CALLBACK = "http://homeassistant.local:8123"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def local_docker():
    endpoint = os.getenv("DOCKER_HOST") or engine.docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    check(endpoint.startswith(("unix://", "npipe://")), "Only a local test engine is supported")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Household:
    def __init__(self, container):
        address = engine.docker("port", container, "8123/tcp")
        check(re.fullmatch(r"127\.0\.0\.1:[0-9]+", address), "Expected a private loopback port")
        self.url = "http://" + address
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.token = None
        self.password = secrets.token_urlsafe(32)

    def request(self, path, data=None, *, method=None, anonymous=False, form=False):
        headers = {}
        if self.token and not anonymous:
            headers["Authorization"] = "Bearer " + self.token
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
            data = (urlencode(data) if form else json.dumps(data)).encode()
        request = Request(self.url + path, data=data, method=method, headers=headers)
        with self.opener.open(request, timeout=45) as response:
            body = response.read()
            return json.loads(body) if body and "json" in response.headers.get("Content-Type", "") else body

    def setup(self, *, mainland=False):
        self.mainland = mainland
        deadline = time.monotonic() + 150
        while True:
            try:
                steps = self.request("/api/onboarding")
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Test HA did not start") from None
                time.sleep(1)
        check(steps[0] == dict(step="user", done=False), "Refusing to use a preconfigured household")
        client = self.url + "/"
        user = self.request("/api/onboarding/users", dict(
            name="Lab", username="testowner", language="zh-Hans" if mainland else "en",
            password=self.password, client_id=client,
        ))
        auth = self.request("/auth/token", dict(grant_type="authorization_code", code=user["auth_code"],
                                               client_id=client), form=True)
        self.token = auth["access_token"]
        self.request("/api/onboarding/core_config", {})
        self.request("/api/onboarding/analytics", {})
        self.request("/api/onboarding/integration", dict(client_id=client, redirect_uri=client + "?auth_callback=1"))

    async def wait_for(self, *components):
        for _ in range(90):
            config = await self.command("get_config")
            if set(components) <= set(config["components"]) and config["state"] == "RUNNING":
                return config
            await asyncio.sleep(1)
        raise RuntimeError("Timed out waiting for HA components")

    async def command(self, command, **kwargs):
        async with ha_client._connection(self.url, self.token) as (ws, _, _):
            return await ha_client._command(ws, 1, command, **kwargs)


def fixture(archive, *, marketplace=False):
    # Use only the reviewed release archive. The product neither includes
    # Xiaomi's code nor processes a Xiaomi OAuth response.
    with archive.open("rb") as source:
        check(hashlib.file_digest(source, "sha256").hexdigest() == XIAOMI_SHA256, "Unexpected release archive")
        source.seek(0)
        with tempfile.TemporaryDirectory() as directory, tarfile.open(fileobj=source) as package:
            base = Path(directory).resolve()
            prefix = "ha_xiaomi_home-0.5.0/custom_components/xiaomi_home/"
            # A Marketplace test must start without the integration. Keep its
            # expected files outside custom_components for the comparison below.
            parent = "reference" if marketplace else "custom_components"
            for item in package:
                if item.isfile() and item.name.startswith(prefix):
                    dest = base / parent / "xiaomi_home" / item.name.removeprefix(prefix)
                    check(dest.resolve().is_relative_to(base), "Unexpected package path")
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    dest.write_bytes(package.extractfile(item).read())
            (base / "configuration.yaml").write_text(
                "homeassistant:\n  name: Lab\n  latitude: 0\n  longitude: 0\n  time_zone: UTC\n"
                "  unit_system: metric\n  country: US\n  language: en\napi:\nhttp:\nfrontend:\nconfig:\n"
                "websocket_api:\nwebhook:\nonboarding:\ndemo:\nlab_mock:\n"
                "logger:\n  default: warning\n  logs:\n    custom_components.xiaomi_home: critical\n")
            mock = base / "custom_components/lab_mock"
            mock.mkdir(parents=True)
            (mock / "manifest.json").write_text(json.dumps(dict(domain="lab_mock", name="Lab", version="1.0.0",
                                                              config_flow=True, dependencies=["http"])))
            (mock / "__init__.py").write_text(MOCK)
            (mock / "config_flow.py").write_text(DISCOVERY)
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as files:
                for child in base.iterdir():
                    files.add(child, arcname=child.name)
            return stream.getvalue()


MOCK = """
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock
from homeassistant.config_entries import SOURCE_ZEROCONF

def contents(root):
    return {str(p.relative_to(root)): sha256(p.read_bytes()).digest()
            for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts}

def verify_package():
    expected = contents(Path('/config/reference/xiaomi_home'))
    if not expected or expected != contents(Path('/config/custom_components/xiaomi_home')):
        raise RuntimeError("Installed files differ from the reviewed Xiaomi Home release")

def mock_provider():
    import custom_components.xiaomi_home as xiaomi
    from custom_components.xiaomi_home.miot.miot_cloud import MIoTOauthClient, MIoTHttpClient
    from custom_components.xiaomi_home.miot.miot_storage import MIoTStorage
    from homeassistant.helpers import device_registry, entity_registry
    MIoTOauthClient.get_access_token_async = AsyncMock(return_value={'access_token': 'synthetic'})
    MIoTHttpClient.get_user_info_async = AsyncMock(return_value={'miliaoNick': 'Lab'})
    # The mainland flow also requests a central gateway certificate. Never
    # contact the issuer. This opaque fixture is stored only in the lab tmpfs.
    MIoTHttpClient.get_central_cert_async = AsyncMock(return_value='synthetic-test-placeholder')
    MIoTHttpClient.get_devices_async = AsyncMock(return_value={
        'uid': '012345678', 'homes': {'home_list': {'01': {'home_name': 'Test home'},
                                                  '02': {'home_name': 'Other home'}}},
        'devices': {str(n): {'did': str(n), 'home_id': '01' if n < 3 else '02'} for n in range(4)}
    })

    # Replace hardware setup only. The real configuration flow selects the
    # household and writes its device list. HA assigns all registry IDs.
    async def synthetic_hardware(hass, entry):
        if entry.data['cloud_server'] == 'cn':
            MIoTHttpClient.get_central_cert_async.assert_awaited_once()
        else:
            MIoTHttpClient.get_central_cert_async.assert_not_awaited()
        saved = await MIoTStorage(entry.data['storage_path']).load_async(
            'miot_devices', entry.data['uid'] + '_' + entry.data['cloud_server'], dict)
        for key in saved:
            unique = 'synthetic-' + key
            device = device_registry.async_get(hass).async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={('xiaomi_home', unique)},
                manufacturer='Lab', name=unique, suggested_area='Lab')
            entity = entity_registry.async_get(hass).async_get_or_create(
                'sensor', 'xiaomi_home', unique, config_entry=entry, device_id=device.id)
            hass.states.async_set(entity.entity_id, '1')
        return True
    xiaomi.async_setup_entry = synthetic_hardware

async def async_setup(hass, config):
    if await hass.async_add_executor_job(Path('/config/reference').is_dir):
        async def after_install(call):
            await hass.async_add_executor_job(verify_package)
            mock_provider()
        hass.services.async_register("lab_mock", "after_install", after_install)
    else:
        mock_provider()

    async def discover(call):
        await hass.config_entries.flow.async_init(
            'lab_mock', context={'source': SOURCE_ZEROCONF}, data={})
    hass.services.async_register("lab_mock", "discover", discover)
    return True
"""
DISCOVERY = """
from homeassistant.config_entries import ConfigFlow

class LabFlow(ConfigFlow, domain='lab_mock'):
    async def async_step_zeroconf(self, discovery_info):
        await self.async_set_unique_id('fake-bridge')
        self.context['title_placeholders'] = {'name': 'Test hub'}
        return self.async_show_form(step_id='confirm')
    async def async_step_confirm(self, user_input=None):
        return self.async_abort(reason='configured')
"""


@contextmanager
def disposable(archive, image, *, marketplace=False):
    files = fixture(archive, marketplace=marketplace)
    name = "home-compat-" + uuid4().hex
    network = engine.docker("network", "create", name)
    try:
        ident = engine.docker("run", "--pull=never", "--rm", "--detach", "--name", name, "--network", network,
                              "--tmpfs", "/config:rw,nosuid,size=256m", "--publish", "127.0.0.1::8123",
                              "--entrypoint", "sleep", image, "infinity")
        try:
            subprocess.run(["docker", "exec", "-i", ident, "tar", "-xf", "-", "-C", "/config"],
                           input=files, check=True, timeout=30)
            engine.docker("exec", "-d", ident, "python", "-m", "homeassistant", "--config", "/config", "--skip-pip")
            yield Household(ident)
        finally:
            engine.docker("stop", "--time", "3", ident)
    finally:
        engine.docker("network", "rm", network)


SERVER = """
import socket, sys, uvicorn
from fastapi.staticfiles import StaticFiles
from app.main import app
app.mount('/', StaticFiles(directory=sys.argv[2], html=True), name='home')
config = uvicorn.Config(app, proxy_headers=False, access_log=False, log_level='warning')
uvicorn.Server(config).run(sockets=[socket.socket(fileno=int(sys.argv[1]))])
"""


def browser(house, *, marketplace=False):
    with tempfile.TemporaryDirectory() as directory, socket.socket() as listener:
        ui = Path(directory) / "ui"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SMART_HOME_", "CINEMA_", "FNOS_"))}
        env["SMART_HOME_DB"] = str(Path(directory) / "house.db")
        subprocess.run(["npm", "--prefix", "apps/web", "run", "build", "--", "--mode", "home",
                        "--outDir", ui, "--emptyOutDir"],
                       check=True, cwd=ROOT, env=env, timeout=180, stdout=subprocess.DEVNULL)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
        with subprocess.Popen(
            [sys.executable, "-B", "-c", SERVER, str(listener.fileno()), ui],
            cwd=ROOT / "apps/api", env=env, pass_fds=(listener.fileno(),),
        ) as server:
            try:
                listener.close()
                data = dict(home=origin, url=house.url, password=house.password, token=house.token,
                            marketplace=marketplace, mainland=house.mainland)
                subprocess.run(["node", ROOT / "tests/ha_browser.mjs"], input=json.dumps(data), text=True,
                               check=True, env=env, timeout=240 if marketplace else 160)
            finally:
                server.terminate()
                server.wait(timeout=15)


def callbacks(house, mobile):
    path = "/api/config/config_entries/flow"
    for outcome in (["cancel", "mismatch"] if mobile else ["cancel", "mismatch", "success"]):
        success = outcome == "success"
        flow = house.request(path, {"handler": "xiaomi_home", "show_advanced_options": False})
        check(flow["step_id"] == "eula", "Unexpected Xiaomi Home flow")
        current = path + "/" + flow["flow_id"]
        created = False
        try:
            # Synthetic test household only. No Xiaomi account or browser session.
            auth = house.request(current, {"eula": True})
            check(auth["step_id"] == "auth_config", "Expected region selection")
            result = house.request(current, dict(cloud_server="us" if success else "cn", integration_language="en",
                                                 oauth_redirect_url=CALLBACK, network_detect_config=False))
            check(result["step_id"] == "oauth", "Expected HA authorization step")
            anchor = result["description_placeholders"]["link_left"]
            login = urlsplit(re.search(r'href="([^"]+)"', anchor)[1])
            check(login.hostname == "account.xiaomi.com", "Unexpected OAuth provider")
            query = parse_qs(login.query)
            redirect = urlsplit(query["redirect_uri"][0])
            check(redirect.scheme + "://" + redirect.netloc == CALLBACK and redirect.path.startswith("/api/webhook/"),
                  "Check redirect origin or callback protocol")
            # Never follow the vendor link. Map only the path onto the temporary HA.
            response = dict(state="wrong-state" if outcome == "mismatch" else query["state"][0])
            response.update({"error": "access_denied"} if outcome == "cancel" else {"code": "lab-only"})
            html = house.request(redirect.path + "?" + urlencode(response), anonymous=True).lower()
            if not success:
                check(b"fail" in html and house.request(current)["step_id"] == "oauth", "Denial not handled")
                continue
            check(b"success" in html and b"close" in html, "Expected close page")
            for _ in range(40):
                time.sleep(0.25)
                status = house.request(current)
                if status.get("step_id") == "homes_select":
                    break
            check("Test home [ 3" in str(status), "Expected three synthetic devices before selection")
            check(not asyncio.run(house.command("config_entries/get", domain="xiaomi_home")),
                  "Callback alone must not count as an import")
            entry = house.request(current, dict(home_infos=["01"], area_name_rule="room", advanced_options=False))
            created = entry.get("type") == "create_entry"
            check(created, "HA did not save the selected household")
        finally:
            if not created:
                house.request(current, method="DELETE")
    if mobile:
        browser(house)


async def check_ha(house, mobile=False, *, marketplace=False):
    config = await house.wait_for("config", "lab_mock", "demo")
    check("lab_mock" in config["components"], "Will not proceed without the isolated cloud fixture")
    await house.command("call_service", domain="lab_mock", service="discover", service_data={})
    snapshot, guide = await ha_onboarding.inspect(house.url, house.token)
    check(guide.areas_available, "Missing HA areas")
    check(guide.installed["xiaomi_home"] is (not marketplace), "Unexpected initial Xiaomi installation state")
    check(any(item.domain == "lab_mock" and item.name == "Test hub" for item in guide.discoveries),
          "Discovery fixture not found")
    demo = {key for key, source in guide.sources.items() if source.domain == "demo"}
    check(demo and any(it.device_id in demo and it.can_control for it in snapshot.entities), "Unattributed demo")
    print(snapshot.version, "demo devices", len(demo), "marketplace", guide.marketplace, flush=True)
    if marketplace:
        check(guide.marketplace, "This HA does not provide Marketplace")
        await asyncio.to_thread(browser, house, marketplace=True)
    else:
        await asyncio.to_thread(callbacks, house, mobile)
    for _ in range(30):
        imported, found = await ha_onboarding.inspect(house.url, house.token)
        if found.configurations and found.configurations.get("xiaomi_home") == ["loaded"]:
            break
        await asyncio.sleep(0.25)
    else:
        raise RuntimeError("Configuration did not finish loading")
    chosen = {key for key, source in found.sources.items() if source.domain == "xiaomi_home"}
    check(len(chosen) == 3 and not chosen & demo, "Wrong device attribution")
    check({d.name for d in imported.devices if d.id in chosen} == {f"synthetic-{n}" for n in range(3)},
          "Unselected household leaked into this batch")
    check(sum(it.device_id in chosen for it in imported.entities) == 3, "Unexpected imported entities")
    _, again = await ha_onboarding.inspect(house.url, house.token)
    check(chosen == {key for key, source in again.sources.items() if source.domain == "xiaomi_home"},
          "Registry identities changed on a second read")
    print("Discovery,", "Marketplace install," if marketplace else "cancellation and wrong state,",
          "simulated callback, selected household and 3 attributed devices passed.")


def main():
    parser = argparse.ArgumentParser(description="Run a fresh, loopback-only HA compatibility lab")
    parser.add_argument("--browser", action="store_true", help="Also exercise the mobile UI in Chrome on a POSIX host")
    parser.add_argument("--marketplace", action="store_true",
                        help="Online: install the pinned release via Marketplace in the disposable HA UI")
    parser.add_argument("--mainland", action="store_true",
                        help="Use simplified Chinese in mobile Chrome and simulate the mainland gateway response")
    parser.add_argument("--xiaomi-archive", required=True, type=Path)
    parser.add_argument("--ha-digest", default=bundled_ha.DEFAULT_DIGEST)
    args = parser.parse_args()
    local_docker()
    with disposable(args.xiaomi_archive, bundled_ha.staged_image(args.ha_digest), marketplace=args.marketplace) as house:
        house.setup(mainland=args.mainland)
        asyncio.run(check_ha(house, args.browser or args.mainland, marketplace=args.marketplace))


if __name__ == "__main__":
    main()
