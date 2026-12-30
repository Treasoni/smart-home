FROM python:3.12-slim AS api-base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && mkdir -p /data /run/dlna && chown 10001:10001 /data /run/dlna \
    && chmod 700 /run/dlna
COPY app/ ./app/
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]

# Optional fnOS target. Digests cover the compressed GitHub release assets.
# https://github.com/fnnas-labs/fnos-cli-skill/blob/v0.9.0/release.json
FROM scratch AS cli-archive
FROM python:3.12-slim AS cli-fetch
ARG TARGETARCH
RUN --mount=type=bind,from=cli-archive,target=/offline --mount=type=bind,source=fetch_cli.py,target=/fetch_cli.py python /fetch_cli.py

FROM api-base AS fnos-cli
COPY --from=cli-fetch --chmod=0555 /fnos-cli /usr/local/bin/fnos-cli
COPY --from=cli-fetch /fnos/package/skill/ /usr/local/share/skills/fnos-cli/

# Home, the wall's initializer and DLNA discovery need no CLI.
FROM api-base AS standard
