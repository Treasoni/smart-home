#!/bin/sh
# First start of a separate, offline test hub on an empty Linux test host.
set -eu
umask 077
cd "$(dirname "$0")"
fail() { printf '%s\n' "$1" >&2; exit 1; }
lab() { docker compose -p home-phone-lab -f compose.phone-test.yaml "$@"; }
hub() { lab exec -T --user 10001:10001 hub python -m "$@"; }

[ "$(uname -s)" = Linux ] || fail '请在 Linux 盒子或 NAS 上启动。'
case "$(uname -m)" in
    aarch64|arm64) arch=arm64 ;;
    x86_64|amd64) arch=amd64 ;;
    *) fail '需要 64 位 ARM 或 x86 Linux 主机。' ;;
esac
engine=${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}
case "$engine" in unix://*) ;; *) fail '请切换到本机 Docker。' ;; esac
lab version >/dev/null
[ ! -e home-cards ] || fail '已存在 home-cards，未覆盖。已安装的测试中枢请按说明重新启动。'
containers=$(docker ps -aq --filter label=com.docker.compose.project=home-phone-lab)
volumes=$(docker volume ls -q --filter name='^home-phone-lab_')
[ -z "$containers$volumes" ] || fail '已有同名测试环境，未更改。请使用说明中的重新启动命令。'

if [ -e SHA256SUMS ] || [ -e home-hub.tar.gz ]; then
    sha256sum -c SHA256SUMS
    [ "$(cat architecture)" = "$arch" ] || fail "请改用 Linux $arch 内测包。"
fi
image=$(lab config --images | sort -u)
case "$image" in smart-home:*) ;; *) fail '请使用原配的内测配置。' ;; esac
if ! docker image inspect "$image" >/dev/null 2>&1; then
    [ -f home-hub.tar.gz ] || fail '请先按说明构建本地中枢镜像。'
    docker image load -i home-hub.tar.gz
fi
[ "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image")" = "linux/$arch" ] ||
    fail '本地镜像架构与主机不符。'
if [ -f home-hub.tar.gz ]; then
    # Classic Docker and containerd may report different identifiers for the
    # same export. Only accept the config, manifest or index in this archive.
    local_id=$(docker image inspect --format '{{.Id}}' "$image")
    grep -Fqx "$local_id" image.id ||
        fail '本机已有不同的同名镜像，未覆盖。请换用空闲测试主机。'
fi

lab up -d --wait --wait-timeout 120
mkdir -m 700 home-cards
set -C
hub app.connect --png >home-cards/connect.png
hub app.claim issue --html >home-cards/owner.html
printf '%s\n' '请用 Home 扫描 home-cards/connect.png。' \
    '首次建号还需 home-cards/owner.html，仅交给首位管理员。切勿分享整个目录。'
