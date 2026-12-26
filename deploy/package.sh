#!/bin/sh
# Run on a builder with Docker Compose v2. Only whitelisted files leave the tree.
set -eu
deploy=$(CDPATH= cd "$(dirname "$0")" && pwd)
origin=${CINEMA_BAIDU_PUBLIC_ORIGIN:-}
app115=${CINEMA_115_APP_ID:-}
if [ -n "$app115" ]; then
    case "$app115" in
        *[!0-9]*) echo "115 应用 ID 只能包含数字。" >&2; exit 2 ;;
    esac
    if [ "${#app115}" -gt 32 ] || ! printf '%s' "$app115" | grep -q '[1-9]'; then
        echo "请核对 115 应用 ID。" >&2
        exit 2
    fi
fi
if [ -n "$origin" ]; then
    # Only a plain HTTPS DNS origin may be substituted into the distribution YAML.
    label='[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    if [ "${#origin}" -gt 261 ] || [ "$(printf '%s' "$origin" | LC_ALL=C tr -cd 'A-Za-z0-9:/.-')" != "$origin" ] ||
       ! printf '%s\n' "$origin" | LC_ALL=C grep -Eq "^https://$label(\\.$label)+$"; then
        echo "统一授权需要独立 HTTPS 域名，请去掉端口、路径、参数和末尾斜线。" >&2
        exit 2
    fi
fi
case "$#:${1:-}" in
    1:--build)
        platform=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')
        out=
        ;;
    2:linux/amd64|2:linux/arm64)
        platform=$1
        out=$2
        if [ -z "$out" ] || [ -e "$out" ]; then
            echo "请指定尚不存在的新目录，避免覆盖旧安装或打包本机数据。" >&2
            exit 2
        fi
        ;;
    *) echo "用法：sh deploy/package.sh linux/arm64 或 linux/amd64 新目录" >&2; exit 2 ;;
esac
case "$platform" in
    linux/amd64|linux/arm64) ;;
    *) echo "仅支持 Linux amd64 和 arm64 容器。" >&2; exit 2 ;;
esac
images=$(docker compose -f "$deploy/compose.yaml" config --images)
image() {
    printf '%s\n' "$images" | grep "^$1:" | sort -u
}
api=$(image smart-home-setup-api)
web=$(image smart-home-setup-web)
jellyfin=$(image jellyfin/jellyfin)
openlist=$(image openlistteam/openlist)
docker build --platform "$platform" -t "$api" "$deploy/../apps/api"
docker build --platform "$platform" -t "$web" "$deploy/../apps/web"
for tag in "$jellyfin" "$openlist"; do
    if [ "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$tag" 2>/dev/null || true)" != "$platform" ]; then
        docker pull --platform "$platform" "$tag"
    fi
done
[ -n "$out" ] || exit 0

mkdir "$out"
cd "$out"
for file in compose.yaml nginx.setup.conf init.py install.sh README.md; do
    cp "$deploy/$file" .
done
if [ -n "$origin$app115" ]; then
    sed -e "s|CINEMA_BAIDU_BROKER:-}|CINEMA_BAIDU_BROKER:-$origin}|" \
        -e "s|CINEMA_115_APP_ID:-}|CINEMA_115_APP_ID:-$app115}|" "$deploy/compose.yaml" > compose.yaml
    grep -Fq "CINEMA_BAIDU_BROKER:-$origin}" compose.yaml
    grep -Fq "CINEMA_115_APP_ID:-$app115}" compose.yaml
fi
printf '%s\n' "$platform" > platform
for name in api web jellyfin openlist; do
    case "$name" in
        api) tag=$api ;;
        web) tag=$web ;;
        jellyfin) tag=$jellyfin ;;
        openlist) tag=$openlist ;;
    esac
    docker image save --platform "$platform" --output "$name.tar" "$tag"
done
if command -v sha256sum >/dev/null; then
    sha256sum compose.yaml nginx.setup.conf init.py install.sh README.md platform ./*.tar > SHA256SUMS
else
    shasum -a 256 compose.yaml nginx.setup.conf init.py install.sh README.md platform ./*.tar > SHA256SUMS
fi
echo "已生成 $platform 离线目录。复制整个目录，在目标机运行 sh install.sh 或从 NAS 界面导入。"
