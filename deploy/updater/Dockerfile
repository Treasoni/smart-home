# Build from the repository root with this file's allowlisted context.
FROM docker:29-cli AS client
FROM python:3.12-slim
LABEL io.smart-home.offline="v1" io.smart-home.ha="v1"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DOCKER_HOST=unix:///var/run/docker.sock
COPY --from=client /usr/local/bin/docker /usr/local/bin/docker
RUN pip install --no-cache-dir --disable-pip-version-check cryptography==51.0.1
WORKDIR /srv
COPY deploy/media_guard.py deploy/
COPY deploy/libretv-password.cjs deploy/updater/
COPY deploy/updater/*.py deploy/updater/
HEALTHCHECK --interval=15s --timeout=5s --start-period=3m --retries=3 CMD ["python", "-m", "deploy.updater.service", "status"]
ENTRYPOINT ["python", "-m", "deploy.updater.service"]
