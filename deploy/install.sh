#!/bin/sh
set -eu
CDPATH= cd "$(dirname "$0")"
if [ "$#" -gt 1 ]; then echo "用法：sh install.sh [--build]" >&2; exit 2; fi
compose() { docker compose -f compose.yaml "$@"; }
case "${1:-}" in
    --build)
        sh package.sh --build
        ;;
    "")
        if [ ! -f SHA256SUMS ]; then
            echo "缺少完整离线包。若从源码安装，请使用 sh deploy/install.sh --build。" >&2
            exit 2
        fi
        if command -v sha256sum >/dev/null; then
            sha256sum -c SHA256SUMS
        else
            shasum -a 256 -c SHA256SUMS
        fi
        if [ "$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')" != "$(cat platform)" ]; then
            echo "离线包架构与 Docker 主机不符，请重新选择。" >&2
            exit 1
        fi
        for name in api web jellyfin openlist; do
            docker image load --input "$name.tar"
        done
        ;;
    *) echo "用法：sh install.sh [--build]" >&2; exit 2 ;;
esac
compose config --quiet
if [ -L setup-data ] || [ -L certs ]; then
    echo "请使用专用的 setup-data、certs 目录，不要使用软链接。" >&2
    exit 1
fi
if [ -n "${CINEMA_MOVIES_DIR:-}" ]; then
    test -d "$CINEMA_MOVIES_DIR" || { echo "找不到指定的影片目录。" >&2; exit 1; }
else
    mkdir -p movies
fi
mkdir -p certs setup-data
if ! compose up -d --no-build --pull never --wait; then
    echo "请检查镜像、剩余空间、端口冲突与目录权限。修复后可再次执行安装，无需删除数据卷。" >&2
    exit 1
fi
address=$(compose port web 8443)
host=${address%:*}
port=${address##*:}
if [ "$host" = "0.0.0.0" ]; then
    echo "在安装电脑上打开 https://localhost:$port/setup"
    echo "手机或 NAS 请用 https://主机的局域网地址:$port/setup"
elif [ -n "$host" ]; then
    echo "请打开 https://$host:$port/setup"
fi
echo "先用安装目录下的 setup-data/tls.sha256 核对证书指纹。首次登录用 setup-data/pairing.txt 里的配对码。"
