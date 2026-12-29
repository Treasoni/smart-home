"""Inside the disposable controller, never on a LAN or a real family instance."""

from contextlib import closing
from http.client import HTTPConnection, RemoteDisconnected
import json
from pathlib import Path
import sys
import time

import hub
import onboard


STATE = Path("/data/cn-lab")


def request(path, payload=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with closing(HTTPConnection("ha", 8123, timeout=30)) as conn:
        body = None if payload is None else json.dumps(payload)
        conn.request("GET" if body is None else "POST", "/api/" + path, body, headers)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"{path} returned HTTP {response.status}")
        return json.load(response)


def ready(token, expected):
    deadline = time.monotonic() + 100
    while True:
        try:
            if not token:
                request("onboarding")
                return
            config = request("config", token=token)
            if config["state"] == "RUNNING":
                if expected:
                    state = request("states/light.cn_probe", token=token)
                    if state["attributes"].get("probe_version") != expected:
                        raise RuntimeError("waiting for the expected integration version")
                return
            raise RuntimeError("waiting for Home Assistant startup")
        except (OSError, RuntimeError):
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def run(action, version):
    if Path("/var/run/docker.sock").exists():
        raise RuntimeError("Docker management must be disabled")
    STATE.mkdir(mode=0o700, exist_ok=True)
    state = STATE / "ha.json"
    if not state.exists():
        ready(None, None)
    if action == "interrupt":
        # Stop the client immediately after HA creates its owner, before saving
        # the authorization code. The next process must log in without re-creating it.
        request_ha = onboard._request

        def lose_reply(path, *args, **kwargs):
            response = request_ha(path, *args, **kwargs)
            if path == "/api/onboarding/users":
                raise InterruptedSetup()
            return response

        class InterruptedSetup(Exception):
            pass

        onboard._request = lose_reply
        try:
            onboard.bootstrap(hub.HA, state, claimed=True)
        except InterruptedSetup:
            return
        raise RuntimeError("owner creation interruption did not run")

    token = onboard.bootstrap(hub.HA, state, claimed=True)
    if action == "restart":
        try:
            request("services/homeassistant/restart", {}, token)
        except RemoteDisconnected:
            pass  # Only a successful check on the next version can confirm a restart.
        return
    if action == "connect":
        ready(token, None)
        flow = request("config/config_entries/flow", {"handler": "cn_probe"}, token)
        if flow["type"] != "create_entry":
            raise RuntimeError(f"cn_probe config flow returned {flow['type']}")
    if action == "bootstrap":
        ready(token, None)
        return
    ready(token, version)
    result = hub.check(token, STATE / "family.json", initial=action == "connect")
    if result["probe_version"] != version:
        raise RuntimeError("wrong integration version after switch")
    print(json.dumps(result))


if __name__ == "__main__":
    run(*sys.argv[1:])
