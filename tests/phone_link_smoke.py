"""Use a private Docker network, two real hubs, multicast DNS and one disposable login.

No host ports, LAN multicast, public gateway, account or existing volume is used.
Run from the repository root, with an already built image (--home).
"""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import re
import secrets
import subprocess
import time


def docker(*args, check=True, body=None):
    result = subprocess.run(["docker", *args], input=body, capture_output=True, timeout=35)
    if result.returncode and check:
        # Do not echo CLI arguments or connection/auth material on failure.
        raise RuntimeError(result.stderr.decode("utf8", "replace")[-650:])
    return result.stdout


CLIENT = Path(__file__).with_name("phone_link_probe.py").read_text(encoding="utf8")


def wait(name):
    for _ in range(35):
        try:
            docker("exec", name, "python", "/opt/product/start.py", "health")
            if docker("exec", name, "python", "-m", "app.connect", "--png").startswith(b"\x89PNG"):
                return
        except RuntimeError:
            pass
        time.sleep(0.2)
    raise RuntimeError("phone card unavailable")


def run(image):
    import base64

    token = "home-link-test-" + secrets.token_hex(5)
    with ExitStack() as done:
        # Use a private test subnet so Docker can deterministically reassign
        # each IP, independently of DHCP order and the host's current routes.
        for _ in range(12):
            block = f"10.{secrets.randbelow(254) + 1}.{secrets.randbelow(254) + 1}.0/28"
            if docker("network", "create", "--internal", "--subnet", block, token, check=False).strip():
                break
        else:
            raise RuntimeError("No free private Docker test subnet")
        done.callback(docker, "network", "rm", token, check=False)
        docker("network", "create", "--internal", token + "-second")
        done.callback(docker, "network", "rm", token + "-second", check=False)
        services = []
        for suffix in ("home", "other"):
            name = token + "-" + suffix
            cid = (
                docker(
                    "run",
                    "-d",
                    "--rm",
                    "--pull=never",
                    "--no-healthcheck",
                    "--name",
                    name,
                    "--network",
                    token,
                    "-e",
                    "SMART_HOME_BOX=1",
                    "-e",
                    "SMART_HOME_COMBINED=1",
                    "-e",
                    "SMART_HOME_AUTO_LAN=1",
                    "-e",
                    "SMART_HOME_UPDATES=1",
                    "--tmpfs",
                    "/run/bridge:rw,mode=755",
                    "--tmpfs",
                    "/tls:rw,mode=700",
                    "--tmpfs",
                    "/data:rw,mode=700,uid=10001,gid=10001",
                    image,
                    "sh",
                    "-c",
                    "mkdir /run/upgrade-gate && touch /run/upgrade-gate/initializing && "
                    "exec python /opt/product/start.py",
                )
                .strip()
                .decode()
            )
            done.callback(docker, "rm", "-f", cid, check=False)
            wait(name)
            # Act as the updater only in this disposable, hub-only fixture.
            docker("exec", name, "mv", "/run/upgrade-gate/initializing", "/run/upgrade-gate/ready")
            services.append(name)
        home, other = services
        client = (
            docker(
                "run",
                "-d",
                "--rm",
                "--pull=never",
                "--no-healthcheck",
                "--network",
                token,
                "--cap-drop=ALL",
                "--read-only",
                "--user",
                "10001:10001",
                image,
                "python",
                "-c",
                "import time;time.sleep(180)",
            )
            .strip()
            .decode()
        )
        done.callback(docker, "rm", "-f", client, check=False)

        def address(name):
            data = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", name))
            return data[token]["IPAddress"]

        def probe(values):
            return json.loads(
                docker("exec", "-i", client, "python", "-c", CLIENT, body=json.dumps(values).encode())
            )

        link = (
            docker("exec", "--user", "10001:10001", home, "python", "-m", "app.connect").decode().splitlines()[1]
        )
        assert re.fullmatch(r"smarthome-lan://pair/v1/smart-home-[0-9a-f]{8}\.local/[0-9a-f]{64}", link)
        public = base64.b64encode(docker("exec", home, "cat", "/run/home-lan.der")).decode()
        claim = (
            docker(
                "exec",
                "--user",
                "10001:10001",
                home,
                "python",
                "-c",
                "from app.claim import issue;from pathlib import Path;"
                "print(issue(Path('/data/smart-home.sqlite3'))[1])",
            )
            .strip()
            .decode()
        )
        docker("exec", "-d", "--user", "10001:10001", home, "python", "/opt/product/mdns.py")
        old, new = address(home), address(other)
        session = probe({"link": link, "leaf": public, "address": old, "claim": claim})
        print("DNS-SD, trusted certificate, separate claim and signed-in session passed")
        # Keep both namespaces alive while swapping the original interface IPs.
        for name in services:
            docker("network", "connect", token + "-second", name)
            docker("network", "disconnect", token, name)
        docker("network", "connect", "--ip", old, token, other)
        docker("network", "connect", "--ip", new, token, home)
        assert address(other) == old and address(home) != old, (
            "Docker did not reassign the released IPv4 addresses"
        )
        again = probe({"link": link, "leaf": public, "address": address(home), "stale": old, **session})
        assert again == session
        print("DHCP change, rejection of old IP and original authenticated local Home passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, help="Local smart-home image tag or digest")
    run(parser.parse_args().home)
