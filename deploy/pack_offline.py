"""Build a per-platform managed bootstrap from locally staged, digest-pinned images."""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from . import publish_update
from .updater import bundled_ha, channel, engine, install


def save_images(images, path):
    # Export by immutable ID. Importing must not overwrite existing users' tags.
    subprocess.run(["docker", "image", "save", "--output", str(path), *images],
                   check=True, stdin=subprocess.DEVNULL, timeout=1800)


def build(output, signed, key, public_key, updater_digest, *, repository=install.REPOSITORY, project=install.PROJECT,
          ha_mode=None, ha_digest=bundled_ha.DEFAULT_DIGEST):
    if output.exists():
        raise FileExistsError("请使用新的输出目录")
    release = channel.verify(signed, public_key, repository)
    if channel.public_key(key) != public_key or not channel.DIGEST.fullmatch(updater_digest):
        raise ValueError("签名密钥或升级服务摘要不匹配")
    host = engine.Engine(project, repository)
    updater = engine.inspect("image", repository + "@" + updater_digest)
    engine._check_platform(updater)
    engine.require((updater["Config"].get("Labels") or {}).get("io.smart-home.offline") == "v1")
    ids = {name: host.resolve(name, ref, pull=False) for name, ref in release["images"].items()}
    hub = engine.inspect("image", ids["hub"])
    engine.require(hub["Config"]["Labels"].get("io.smart-home.claim") == "v1")
    reference = engine._libretv_reference(ids["cinema"])
    engine.require(reference)
    ids.update(updater=updater["Id"], libretv=host.resolve_libretv(reference, pull=False))
    if ha_mode is not None:
        engine.require(updater["Config"]["Labels"].get("io.smart-home.ha") == "v1")
        if ha_mode == "bundled":
            ids["ha"] = bundled_ha.staged_image(ha_digest)
    bundle = channel.sign_offline(release, ids, reference, key)
    compose = install.render(signed, public_key, ids["updater"], project=project, repository=repository,
                             offline=bundle, ha_mode=ha_mode)
    # Publish only complete sets. Never overwrite a prior installer or include
    # a signing key, a writable volume, an activation code or a customer's card.
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        root = Path(staging)
        save_images(ids.values(), root / "images.tar")
        (root / "compose.offline.yaml").write_text(compose, encoding="utf-8", newline="\n")
        with (root / "SHA256SUMS").open("x", encoding="ascii", newline="\n") as receipt:
            for name in ("images.tar", "compose.offline.yaml"):
                with (root / name).open("rb") as artifact:
                    digest = hashlib.file_digest(artifact, "sha256").hexdigest()
                print(digest, name, sep="  ", file=receipt)
        output.mkdir(mode=0o700)
        for name in ("images.tar", "SHA256SUMS", "compose.offline.yaml"):
            (root / name).rename(output / name)


def main():
    parser = argparse.ArgumentParser(description="在可信打包机生成本机架构的离线托管安装材料")
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--private-key", required=True, type=Path)
    parser.add_argument("--public-key", required=True)
    parser.add_argument("--updater-digest", required=True)
    parser.add_argument("--repository", default=install.REPOSITORY)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ha-mode", choices=install.HA_MODES, default="bundled",
                        help="随装 HA、复用已有实例或暂时跳过")
    parser.add_argument("--ha-digest", default=bundled_ha.DEFAULT_DIGEST, help="本地已核验的官方 HA 镜像摘要")
    args = parser.parse_args()
    endpoint = os.getenv("DOCKER_HOST") or engine.docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not endpoint.startswith(("unix://", "npipe://")):
        raise SystemExit("离线打包请使用本机 Docker")
    build(args.output, args.release.read_bytes(), publish_update.load_key(args.private_key),
          args.public_key, args.updater_digest, repository=args.repository,
          ha_mode=args.ha_mode, ha_digest=args.ha_digest)
    print("已生成离线安装文件。请在目标平台验证并通过可信渠道分发。")


if __name__ == "__main__":
    main()
