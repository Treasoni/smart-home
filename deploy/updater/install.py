"""Generate the single-file bootstrap. Only this service has Docker access."""
import argparse
import base64
from pathlib import Path
import re

from . import channel

REPOSITORY = "docker.io/zhqnboutlook/smart-home"
PROJECT = "smart-home-managed"
HA_MODES = ("bundled", "existing", "skip")


def validate_project(project: str):
    if not re.fullmatch(r"[a-z][a-z0-9-]{2,39}", project):
        raise ValueError("安装项目名无效")


def render(data: bytes, public_key: str, updater_digest: str, *, project=PROJECT, repository=REPOSITORY,
           offline: str | None = None, ha_mode: str | None = None) -> str:
    validate_project(project)
    initial = channel.verify(data, public_key, repository)
    if not channel.DIGEST.fullmatch(updater_digest) or updater_digest in initial["images"].values():
        raise ValueError("请指定独立的升级服务镜像摘要")
    image = repository + "@" + updater_digest
    settings = ""
    if offline is not None:
        mapping = channel.verify_offline(offline, initial, public_key)
        if mapping["ids"]["updater"] != updater_digest:
            raise ValueError("离线升级服务镜像不匹配")
        image = updater_digest + "\n    pull_policy: never"
        settings = f'\n      OFFLINE_BUNDLE: "{offline}"'
    if ha_mode is not None:
        if not offline or ha_mode not in HA_MODES or (ha_mode == "bundled" and "ha" not in mapping["ids"]):
            raise ValueError("请核对随装 HA 镜像和安装方式")
        settings += f'\n      HOME_HA_MODE: "${{HOME_HA_MODE:-{ha_mode}}}"'
    encoded = base64.b64encode(data).decode("ascii")
    return f"""# 全新安装 {initial['version']}。仅导入可信来源的文件。升级服务需要本机 Docker 管理权限。
name: {project}
services:
  updater:
    image: {image}
    restart: unless-stopped
    read_only: true
    security_opt: ["no-new-privileges:true"]
    cap_drop: ["ALL"]
    cap_add: ["CHOWN", "FOWNER", "DAC_OVERRIDE"]
    tmpfs:
      - /tmp:rw,nosuid,nodev,noexec,mode=0700
    environment:
      PROJECT: "{project}"
      REPOSITORY: "{repository}"
      PUBLIC_KEY: "{public_key}"
      INITIAL_RELEASE: "{encoded}"{settings}
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - state:/state
      - gate:/gate
      - socket:/socket
volumes:
  state:
    name: {project}_state
  gate:
    name: {project}_gate
  socket:
    name: {project}_socket
"""


def main():
    parser = argparse.ArgumentParser(description="生成预装与客户自装共用的全新合装文件")
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--public-key", required=True)
    parser.add_argument("--updater-digest", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--repository", default=REPOSITORY)
    args = parser.parse_args()
    contents = render(args.release.read_bytes(), args.public_key, args.updater_digest, repository=args.repository)
    with args.output.open("x", encoding="utf-8") as out:
        out.write(contents)


if __name__ == "__main__":
    main()
