"""Install only the authenticated upstream frpc binary and license in the build stage."""

import hashlib
import io
import os
from pathlib import Path
import tarfile
from urllib.request import urlopen


ASSETS = {
    "amd64": (14784011, "9fdf16309634dcee8ef9158de71384a923b7d0ddaa9a20bce86bcbab4d79a32e"),
    "arm64": (13129054, "c90ec4f6d315ec016f238b30057bf1040346b3d6105ac1e09e4ac350a9cd2efa"),
}
arch = os.getenv("TARGETARCH")
if arch not in ASSETS:
    raise SystemExit("frpc requires Linux amd64 or arm64")
size, digest = ASSETS[arch]
folder = f"frp_0.73.0_linux_{arch}"
filename = folder + ".tar.gz"
local = Path("/offline") / filename
url = f"https://github.com/fatedier/frp/releases/download/v0.73.0/{filename}"
with local.open("rb") if local.is_file() else urlopen(url, timeout=90) as stream:
    archive = stream.read(size + 1)
if len(archive) != size or hashlib.sha256(archive).hexdigest() != digest:
    raise SystemExit("frpc archive size or SHA-256 mismatch")
with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
    for name, target in (("frpc", "/frpc"), ("LICENSE", "/LICENSE.frp")):
        member = package.getmember(f"{folder}/{name}")
        if not member.isfile():
            raise SystemExit("Unexpected frp archive layout")
        Path(target).write_bytes(package.extractfile(member).read())
