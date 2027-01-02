# Build from the repository root. Only the selected application's compiled UI
# and Python modules enter the runtime image, including its lower layers.
FROM --platform=$BUILDPLATFORM node:24-alpine AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY apps/web/index.html apps/web/tsconfig.json apps/web/vite.config.ts ./
COPY apps/web/src/ src/
COPY apps/web/public/favicon.svg public/

FROM web AS home-ui
COPY apps/web/public/interior.webp public/
COPY apps/web/public/home.webmanifest apps/web/public/home-sw.js apps/web/public/home-180.png \
     apps/web/public/home-192.png apps/web/public/home-512.png public/
COPY apps/web/public/spaces/ public/spaces/
RUN npm run build -- --mode home

FROM web AS cinema-ui
COPY apps/web/public/films.webp apps/web/public/living-room.webp apps/web/public/orbit.webp \
     apps/web/public/autumn.webp apps/web/public/tide.webp apps/web/public/tmdb.svg public/
RUN npm run build -- --mode cinema

# PanSou 221665fb. Only the embedded API's bind address differs from upstream.
FROM --platform=$BUILDPLATFORM golang:1.25-alpine AS search-build
WORKDIR /src
ADD --checksum=sha256:f1476c92c7dc9a5bc04836ef36d48993bdea93e37a2032823f1fc08ee533d3fa https://codeload.github.com/fish2018/pansou/tar.gz/221665fb2c9279f22af4684ea2d8c0c331eac1cc /tmp/search.tar.gz
RUN tar -xzf /tmp/search.tar.gz --strip-components=1 && \
    test "$(grep -c 'Addr: *":" + port,' main.go)" = "1" && \
    sed -i 's/Addr: *":" + port,/Addr: "127.0.0.1:" + port,/' main.go && \
    mkdir /out && sed -n 's/^ *CHANNELS=\([^ ]*\) .*$/\1/p;s/^ *ENABLED_PLUGINS=\([^ ]*\) .*$/\1/p' Dockerfile > /out/defaults && \
    test "$(wc -l < /out/defaults)" = 2 && cp LICENSE /out/LICENSE.pansou
RUN go mod download && go mod verify
ARG TARGETARCH
RUN --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 GOOS=linux GOARCH=$TARGETARCH go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/pansou .

FROM scratch AS cli-archive
FROM scratch AS frp-archive
FROM --platform=$BUILDPLATFORM python:3.12-slim AS frp-fetch
ARG TARGETARCH
RUN --mount=type=bind,from=frp-archive,target=/offline \
    --mount=type=bind,source=deploy/product/fetch_frpc.py,target=/fetch_frpc.py python /fetch_frpc.py

FROM --platform=$BUILDPLATFORM python:3.12-slim AS cli-fetch
ARG TARGETARCH
RUN --mount=type=bind,from=cli-archive,target=/offline \
    --mount=type=bind,source=apps/api/fetch_cli.py,target=/fetch_cli.py python /fetch_cli.py

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY apps/api/requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends nginx tini \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 -m 0700 /data
COPY deploy/product/nginx.conf deploy/product/start.py THIRD_PARTY_NOTICES.md /opt/product/
COPY apps/api/app/__init__.py apps/api/app/database.py apps/api/app/lan_authority.py apps/api/app/maintenance.py app/
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "/opt/product/start.py"]
HEALTHCHECK --interval=5s --timeout=4s --start-period=15s --retries=8 \
    CMD ["python", "/opt/product/start.py", "health"]

FROM runtime AS smart-home
LABEL io.smart-home.managed="hub-v1"
LABEL io.smart-home.claim="v1"
LABEL io.smart-home.wall-bridge="1"
ENV SMART_HOME_DB=/data/smart-home.sqlite3
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 smart-home \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent smart-home
COPY apps/api/app/auth.py apps/api/app/claim.py apps/api/app/connect.py apps/api/app/device_events.py apps/api/app/devices.py \
     apps/api/app/floor_plan.py apps/api/app/partitions.py apps/api/app/geometry.py apps/api/app/ha*.py \
     apps/api/app/main.py apps/api/app/mobile_access.py apps/api/app/model_validation.py apps/api/app/models.py \
     apps/api/app/permissions.py apps/api/app/remote_access.py apps/api/app/remote_activation.py apps/api/app/remote_config.py apps/api/app/rooms.py apps/api/app/security.py \
     apps/api/app/structures.py apps/api/app/textures.py apps/api/app/updates.py apps/api/app/users.py app/
COPY apps/web/nginx.conf /opt/product/site.conf
COPY apps/web/smart-home.inc /etc/nginx/smart-home.inc
COPY apps/web/lan.conf.template /etc/nginx/lan/lan.conf.template
COPY deploy/init.py deploy/product/bridge.conf deploy/product/auto-lan.conf deploy/product/mdns.py /opt/product/
COPY deploy/product/public.conf deploy/product/public-wall.conf deploy/product/remote_runtime.py /opt/product/
COPY --from=frp-fetch --chmod=0555 /frpc /usr/local/bin/frpc
COPY --from=frp-fetch /LICENSE.frp /opt/product/
RUN echo home > /opt/product/product \
    && install -d -m 0700 /tls /certs \
    && sed -i 's/api:8000/127.0.0.1:8000/g' /etc/nginx/smart-home.inc
COPY --from=home-ui /web/dist/ /usr/share/nginx/html/
# The managed hub has no user-supplied Compose environment. Only the public
# enrollment URL is a build input. Activation material stays on the device.
ARG SMART_HOME_PROVISION_URL=""
ENV SMART_HOME_PROVISION_URL=$SMART_HOME_PROVISION_URL
EXPOSE 8080 8443

FROM runtime AS smart-cinema
LABEL io.smart-home.managed="cinema-v1"
LABEL io.smart-home.libretv="ghcr.io/librespark/libretv@sha256:8d2d91c6be418089c198c1ca9f719c5dd292386ecc36d1d4b90b502472ae0c43"
LABEL io.smart-home.wall-bridge="1"
# The search worker runs with a private filesystem and only this read-only program.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && install -d /opt/search/etc/ssl/certs /opt/search/usr/share/zoneinfo/Asia \
    && install -d -o 10002 -g 10002 -m 0700 /opt/search/cache \
    && cp /etc/ssl/certs/ca-certificates.crt /opt/search/etc/ssl/certs/ \
    && cp /usr/share/zoneinfo/Asia/Shanghai /opt/search/usr/share/zoneinfo/Asia/ \
    && test -x /usr/sbin/chroot
COPY --from=search-build /out/ /opt/search/
COPY deploy/companion/controller.py /opt/product/
ENV FNOS_CLI_BIN=/usr/local/bin/fnos-cli FNOS_COMPANION=1 FNOS_BUNDLED_PANSOU_URL=http://127.0.0.1:8888
ENV SMART_HOME_DB=/data/fnos.sqlite3 CINEMA_SETUP=1 CINEMA_SETUP_DIR=/setup-data
COPY apps/api/app/catalog.py apps/api/app/cinema.py apps/api/app/cloud_oauth.py \
     apps/api/app/discovery.py apps/api/app/dlna.py apps/api/app/fnos*.py \
     apps/api/app/lan.py apps/api/app/media_types.py apps/api/app/native.py \
     apps/api/app/providers.py apps/api/app/quark_local.py apps/api/app/settings.py \
     apps/api/app/setup*.py apps/api/app/transfer_*.py apps/api/app/webdav.py app/
COPY apps/api/app/skills/ app/skills/
COPY deploy/init.py deploy/init_fnos.py /opt/product/
COPY deploy/nginx.fnos.conf /opt/product/site.conf
COPY deploy/nginx.libretv.conf /opt/libretv-gateway/site.conf
COPY deploy/libretv-gateway/nginx.conf deploy/libretv-gateway/start.sh deploy/libretv-gateway/health.py /opt/libretv-gateway/
COPY deploy/libretv-gateway/maintenance.conf /opt/libretv-gateway/managed/
RUN echo wall > /opt/product/product \
    && sed -i 's/api:8000/127.0.0.1:8000/g' /opt/product/site.conf \
    && mkdir -p /certs /tls /setup-data \
    && install -d -o 10001 -g 10001 -m 0700 /run/dlna
COPY --from=cli-fetch --chmod=0555 /fnos-cli /usr/local/bin/fnos-cli
COPY --from=cli-fetch /fnos/package/skill/ /usr/local/share/skills/fnos-cli/
COPY --from=cinema-ui /web/dist/ /usr/share/nginx/html/
EXPOSE 8443 8444
