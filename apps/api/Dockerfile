FROM python:3.12-slim AS api-base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && mkdir -p /data /catalog /run/dlna && chown 10001:10001 /data /catalog /run/dlna \
    && chmod 700 /run/dlna
COPY app/ ./app/
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# Optional fnOS target. Digests cover the compressed GitHub release assets.
# https://github.com/fnnas-labs/fnos-cli-skill/blob/v0.9.0/release.json
FROM scratch AS cli-archive
FROM python:3.12-slim AS cli-fetch
ARG TARGETARCH
RUN --mount=type=bind,from=cli-archive,target=/offline python - <<'PY'
import gzip
import hashlib
import os
import io
import tarfile
from pathlib import Path
from urllib.request import urlopen

assets = {
    "amd64": ("x64", 3145531, "944c005a8250efd134077a8b98633c23cebbd1308376678e1e4dfabc15ecf25e"),
    "arm64": ("arm64", 2994318, "cf140e20a5aa05d5ceb294873fd5ddf05e32e332c41c01fd09b36d10428c4f3e"),
}
arch = os.getenv("TARGETARCH")
if arch not in assets:
    raise SystemExit("fnOS CLI v0.9.0 requires Linux amd64 or arm64")
suffix, size, digest = assets[arch]
filename = f"fnos-cli-0.9.0-linux-{suffix}.gz"
url = f"https://github.com/fnnas-labs/fnos-cli-skill/releases/download/v0.9.0/{filename}"
offline = Path("/offline") / filename
with (offline.open("rb") if offline.exists() else urlopen(url, timeout=90)) as source:
    archive = source.read(size + 1)
if len(archive) != size or hashlib.sha256(archive).hexdigest() != digest:
    raise SystemExit("fnOS CLI archive size or SHA-256 mismatch")
Path("/fnos-cli").write_bytes(gzip.decompress(archive))

# Install the matching official Skill and its license as read-only references.
# Never run npm hooks, import arbitrary instructions, or install a global agent.
package = Path("/offline/fnos-skill-0.9.0.tgz")
url = "https://registry.npmjs.org/@fnnas-labs/fnos-cli/-/fnos-cli-0.9.0.tgz"
with (package.open("rb") if package.exists() else urlopen(url, timeout=60)) as source:
    payload = source.read(97889)
if len(payload) != 97888 or hashlib.sha256(payload).hexdigest() != "7811fcbdf26b403b56450507cc936f5fdacd47afb2789c10418f869b07baab10":
    raise SystemExit("fnOS Skill package size or SHA-256 mismatch")
with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as skill:
    documents = [entry for entry in skill if entry.isfile() and entry.name.startswith("package/skill/")]
    skill.extractall("/fnos", members=documents, filter="data")
if not Path("/fnos/package/skill/SKILL.md").is_file():
    raise SystemExit("Missing fnOS Skill")
PY

FROM api-base AS fnos-cli
COPY --from=cli-fetch --chmod=0555 /fnos-cli /usr/local/bin/fnos-cli
COPY --from=cli-fetch /fnos/package/skill/ /usr/local/share/skills/fnos-cli/

# Keep the default API and init images independent of the optional CLI.
FROM api-base AS standard
