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
COPY apps/web/public/spaces/ public/spaces/
RUN npm run build -- --mode home

FROM web AS cinema-ui
COPY apps/web/public/films.webp apps/web/public/living-room.webp apps/web/public/orbit.webp \
     apps/web/public/autumn.webp apps/web/public/tide.webp apps/web/public/tmdb.svg public/
RUN npm run build -- --mode cinema

FROM scratch AS cli-archive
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
COPY apps/api/app/__init__.py apps/api/app/database.py apps/api/app/lan_authority.py app/
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "/opt/product/start.py"]
HEALTHCHECK --interval=5s --timeout=4s --start-period=15s --retries=8 \
    CMD ["python", "/opt/product/start.py", "health"]

FROM runtime AS smart-home
ENV SMART_HOME_DB=/data/smart-home.sqlite3
COPY apps/api/app/auth.py apps/api/app/device_events.py apps/api/app/devices.py \
     apps/api/app/floor_plan.py apps/api/app/partitions.py apps/api/app/geometry.py apps/api/app/ha*.py \
     apps/api/app/main.py apps/api/app/model_validation.py apps/api/app/models.py \
     apps/api/app/permissions.py apps/api/app/rooms.py apps/api/app/security.py \
     apps/api/app/structures.py apps/api/app/textures.py apps/api/app/users.py app/
COPY apps/web/nginx.conf /opt/product/site.conf
COPY apps/web/smart-home.inc /etc/nginx/smart-home.inc
COPY apps/web/lan.conf.template /etc/nginx/lan/lan.conf.template
COPY deploy/init.py deploy/product/bridge.conf deploy/product/auto-lan.conf /opt/product/
RUN echo home > /opt/product/product \
    && install -d -m 0700 /tls /certs \
    && sed -i 's/api:8000/127.0.0.1:8000/g' /etc/nginx/smart-home.inc
COPY --from=home-ui /web/dist/ /usr/share/nginx/html/
EXPOSE 8080 8443

FROM runtime AS smart-cinema
ENV SMART_HOME_DB=/data/fnos.sqlite3 CINEMA_SETUP=1 CINEMA_SETUP_DIR=/setup-data
COPY apps/api/app/catalog.py apps/api/app/cinema.py apps/api/app/cloud_oauth.py \
     apps/api/app/discovery.py apps/api/app/dlna.py apps/api/app/fnos*.py \
     apps/api/app/lan.py apps/api/app/media_types.py apps/api/app/native.py \
     apps/api/app/providers.py apps/api/app/quark_local.py apps/api/app/settings.py \
     apps/api/app/setup*.py apps/api/app/transfer_*.py apps/api/app/webdav.py app/
COPY apps/api/app/skills/ app/skills/
COPY deploy/init.py deploy/init_fnos.py /opt/product/
COPY deploy/nginx.fnos.conf /opt/product/site.conf
RUN echo wall > /opt/product/product \
    && sed -i 's/api:8000/127.0.0.1:8000/g' /opt/product/site.conf \
    && mkdir -p /certs /tls /setup-data \
    && install -d -o 10001 -g 10001 -m 0700 /run/dlna
COPY --from=cli-fetch --chmod=0555 /fnos-cli /usr/local/bin/fnos-cli
COPY --from=cli-fetch /fnos/package/skill/ /usr/local/share/skills/fnos-cli/
COPY --from=cinema-ui /web/dist/ /usr/share/nginx/html/
EXPOSE 8443 8444
