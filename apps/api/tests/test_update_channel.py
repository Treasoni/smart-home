"""Exercise signed distribution without a registry, credentials, ORAS or Docker."""

import base64
import io
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from deploy import publish_update as publisher
from deploy.updater import channel

REPO = "docker.io/test-team/smart-home"
VERSION = "v1.10.0"


def encode(value):
    return json.dumps(value).encode()


def indexes():
    files = {}
    for product in ("", "cinema-"):
        descriptors = []
        for arch in ("amd64", "arm64"):
            child = encode({"schemaVersion": 2, "mediaType": channel.MANIFEST, "test": product + arch})
            digest = channel.digest(child)
            descriptors.append({
                "platform": {"os": "linux", "architecture": arch},
                "mediaType": channel.MANIFEST, "digest": digest, "size": len(child),
            })
            files[digest] = child
        descriptors.append({"platform": {"os": "unknown", "architecture": "unknown"}})
        files[product + VERSION] = encode({
            "schemaVersion": 2, "mediaType": channel.INDEXES[0], "manifests": descriptors,
        })
    return files


def artifact(data):
    empty = {"mediaType": "application/vnd.oci.empty.v1+json", "size": 2,
             "digest": channel.digest(b"{}"), "data": "e30="}
    return encode({
        "schemaVersion": 2, "mediaType": channel.MANIFEST, "artifactType": channel.ARTIFACT,
        "config": empty, "layers": [empty],
        "annotations": {channel.ANNOTATION: base64.b64encode(data).decode()},
    })


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


@pytest.fixture
def payload():
    files = indexes()
    return dict(
        schema=channel.ARTIFACT, repository=REPO, version=VERSION, min_version="v1.8.0",
        images={"hub": channel.digest(files[VERSION]), "cinema": channel.digest(files["cinema-" + VERSION])},
        notes="修复播放\n优化首页",
    )


@pytest.fixture
def hub(monkeypatch, key, payload):
    """All channel reads and writes go to an in-memory Registry v2 stub."""
    files = indexes()
    files[channel.STABLE] = artifact(channel.sign(payload, key))

    def get(request, timeout):
        url = urlsplit(request.full_url)
        assert timeout == 12 and request.get_method() == "GET" and url.scheme == "https"
        if url.netloc == "auth.docker.io":
            assert url.path == "/token" and not request.has_header("Authorization")
            assert parse_qs(url.query) == {
                "service": ["registry.docker.io"], "scope": ["repository:test-team/smart-home:pull"]
            }
            data = b'{"token":"fake.bearer"}'
        else:
            assert url.netloc == "registry-1.docker.io" and not url.query
            assert url.path.startswith("/v2/test-team/smart-home/manifests/")
            assert request.get_header("Authorization") == "Bearer fake.bearer"
            ref = url.path.rsplit("/", 1)[-1]
            if ref not in files:
                error = io.BytesIO(encode({"errors": [{"code": "MANIFEST_UNKNOWN"}]}))
                raise HTTPError(request.full_url, 404, "", {}, error)
            data = files[ref]
        response = io.BytesIO(data)
        response.status = 200
        response.headers = {"Docker-Content-Digest": channel.digest(data)}
        return response

    def opener(redirect):
        assert redirect.redirect_request(None, None, 302, "", {}, "https://example.org") is None
        return type("Stub", (), {"open": staticmethod(get)})

    monkeypatch.setattr(channel, "build_opener", opener)
    monkeypatch.setattr(publisher.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected registry write"))
    return files


def test_fetch_and_numeric_upgrade_range(hub, key, payload):
    release = channel.fetch(REPO, channel.public_key(key))
    assert release == channel.parse(channel.sign(payload, key))
    assert channel.allows(release, "v1.8.0")
    assert channel.allows(release, "v1.9.99")
    for current in ("v1.7.99", VERSION, "v2.0.0"):
        assert not channel.allows(release, current)


def test_staging_is_pinned_and_cannot_publish_to_production(monkeypatch, key, payload):
    staging = "docker.io/zhqnboutlook/smart-home-test"
    production = "docker.io/zhqnboutlook/smart-home"
    assert channel._repository(staging) == "zhqnboutlook/smart-home-test"
    for invalid in (staging + "2", staging + "/other", staging + ":latest",
                    "docker.io/other/smart-home-test", "docker.io/zhqnboutlook/smart-home-test.invalid"):
        with pytest.raises(ValueError):
            channel.sign({**payload, "repository": invalid}, key)
    monkeypatch.setattr(channel, "Registry", lambda *a: pytest.fail("cross-repository network request"))
    monkeypatch.setattr(publisher.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected push"))
    for source, target in ((staging, production), (production, staging)):
        data = channel.sign({**payload, "repository": source}, key)
        with pytest.raises(ValueError):
            publisher.publish(data, target, channel.public_key(key), bootstrap=True)


def test_full_payload_is_bound_to_key_and_repository(hub, key, payload):
    signed = channel.sign(payload, key)
    public = channel.public_key(key)
    for invalid in (signed.replace(b"v1.10.0", b"v1.10.1"), signed[:-1] + b',"version":"v1.10.0"}',
                    b"{}" * 8192, b"null", b'{"signature":""}'):
        with pytest.raises(ValueError):
            channel.verify(invalid, public, REPO)
    with pytest.raises(ValueError):
        channel.verify(signed, public, "docker.io/another/smart-home")
    with pytest.raises(ValueError):
        channel.fetch(REPO, channel.public_key(Ed25519PrivateKey.generate()))
    for bad in ({"version": "v1.01.2"}, {"min_version": "v1.11.0"}, {"url": "https://example.org"},
                {"notes": " "}, {"images": {"hub": "latest"}}, {"images": {**payload["images"], "hub": "latest"}}):
        with pytest.raises(ValueError):
            channel.sign({**payload, **bad}, key)


@pytest.mark.parametrize("fault", ["missing", "missing_child", "replaced", "wrong_child_digest",
                                   "bad_size", "one_arch", "duplicate_arch", "wrong_artifact", "wrong_signature"])
def test_incomplete_or_tampered_releases_never_reach_clients_or_stable(hub, key, payload, fault):
    index = json.loads(hub[VERSION])
    slots = index["manifests"]
    child = slots[0]["digest"]
    if fault == "missing":
        del hub["cinema-" + VERSION]
    elif fault == "missing_child":
        del hub[child]
    elif fault == "replaced":
        hub["cinema-" + VERSION] += b" "
    elif fault == "wrong_child_digest":
        hub[child] += b" "
    elif fault == "bad_size":
        slots[0]["size"] += 1
    elif fault == "one_arch":
        slots.pop(1)
    elif fault == "duplicate_arch":
        slots.append(slots[0])
    elif fault == "wrong_artifact":
        hub[channel.STABLE] = hub[channel.STABLE].replace(channel.ARTIFACT.encode(), b"application/json")
    elif fault == "wrong_signature":
        hub[channel.STABLE] = artifact(channel.sign(payload, Ed25519PrivateKey.generate()))
    hub[VERSION] = encode(index)
    with pytest.raises(ValueError):
        channel.fetch(REPO, channel.public_key(key))
    with pytest.raises(ValueError):
        publisher.publish(channel.sign(payload, key), REPO, channel.public_key(key), bootstrap=False)


def test_repository_and_transport_bounds(monkeypatch, key):
    public = channel.public_key(key)
    monkeypatch.setattr(channel, "build_opener", lambda *a: pytest.fail("unexpected network request"))
    for repo in ("example.org/test/smart-home", REPO + ":latest", "docker.io/../smart-home",
                 "docker.io/me@host/smart-home", "docker.io/test/smart-home?url=evil"):
        with pytest.raises(ValueError):
            channel.fetch(repo, public)

    for code in (302, 403, 429, 500, None):
        def fail(request, timeout):
            if code:
                raise HTTPError(request.full_url, code, "", {}, io.BytesIO())
            raise TimeoutError()

        monkeypatch.setattr(channel, "build_opener", lambda *_: type("Stub", (), {"open": staticmethod(fail)}))
        with pytest.raises(ValueError, match="Docker Hub"):
            channel.fetch(REPO, public)

    response = io.BytesIO(b"x" * 32769)
    response.status = 200
    monkeypatch.setattr(channel, "build_opener", lambda *_: type("Stub", (), {"open": lambda *a, **kw: response}))
    with pytest.raises(ValueError, match="过大"):
        channel.fetch(REPO, public)


def test_keygen_and_local_candidate_are_offline(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(channel, "build_opener", lambda *_: pytest.fail("offline"))
    monkeypatch.setattr(publisher.subprocess, "run", lambda *a, **kw: pytest.fail("no write"))
    key_path = tmp_path / "signer.pem"
    publisher.main(["keygen", "--private-key", str(key_path)])
    public = capsys.readouterr().out.strip()
    assert channel.public_key(publisher.load_key(key_path)) == public
    with pytest.raises(FileExistsError):
        publisher.generate_key(key_path)
    with pytest.raises(ValueError):
        publisher.generate_key(publisher.ROOT / "never-create.pem")
    files = indexes()
    for tag in (VERSION, "cinema-" + VERSION):
        (tmp_path / f"{tag}.json").write_bytes(files[tag])
    notes = tmp_path / "notes.txt"
    notes.write_text("首次合装", encoding="utf-8")
    out = tmp_path / "release.json"
    args = [
        "prepare", "--offline", str(tmp_path), "--repository", REPO, "--version", VERSION,
        "--min-version", VERSION, "--notes-file", str(notes), "--private-key", str(key_path),
        "--output", str(out), "--public-key", public,
    ]
    publisher.main(args)
    assert channel.verify(out.read_bytes(), public, REPO)["notes"] == "首次合装"
    with pytest.raises(SystemExit):
        publisher.main(args[:-1] + ["invalid"])
    assert b"PRIVATE KEY" not in out.read_bytes()


@pytest.mark.parametrize("changed", ["hub", "cinema", "both", "first"])
def test_only_final_step_writes_and_repeating_is_idempotent(hub, key, payload, monkeypatch, changed):
    if changed == "first":
        del hub[channel.STABLE]
        with pytest.raises(ValueError, match="bootstrap"):
            publisher.publish(channel.sign(payload, key), REPO, channel.public_key(key), bootstrap=False)
    else:
        previous = {k: channel.digest(k.encode()) if k == changed or changed == "both" else v
                    for k, v in payload["images"].items()}
        hub[channel.STABLE] = artifact(channel.sign({**payload, "version": "v1.9.0", "images": previous}, key))
    calls = []

    def push(command, check, timeout):
        assert check and timeout and command[:2] == ["oras", "push"]
        assert command[-1] == f"{REPO}:{channel.STABLE}" and channel.ARTIFACT in command
        annotation, value = command[command.index("--annotation") + 1].split("=", 1)
        assert annotation == channel.ANNOTATION
        calls.append(command)
        hub[channel.STABLE] = artifact(base64.b64decode(value, validate=True))

    monkeypatch.setattr(publisher.subprocess, "run", push)
    for _ in range(2):
        publisher.publish(channel.sign(payload, key), REPO, channel.public_key(key), bootstrap=changed == "first")
    assert len(calls) == 1


def test_publication_cannot_replace_reuse_or_skip_versions(hub, key, payload):
    for version in ("v1.7.0", VERSION, "v1.10.1"):
        current = {**payload, "version": version, "min_version": version, "notes": "此前版本"}
        hub[channel.STABLE] = artifact(channel.sign(current, key))
        with pytest.raises(ValueError):
            publisher.publish(channel.sign(payload, key), REPO, channel.public_key(key), bootstrap=False)


@pytest.mark.parametrize("one_step", [False, True])
def test_registry_roundtrip_from_cli_to_device(tmp_path, monkeypatch, hub, one_step):
    """Exercise the CLI, ORAS metadata format, readback and a separate device check in memory."""
    del hub[channel.STABLE]
    private = tmp_path / "maintainer.pem"
    public = publisher.generate_key(private)
    notes = tmp_path / "notes.txt"
    notes.write_text("设备端可见", encoding="utf-8")
    candidate = tmp_path / "candidate.json"
    shared = ["--repository", REPO, "--public-key", public]
    signing = [*shared, "--version", VERSION, "--min-version", "v1.9.0",
               "--private-key", str(private), "--notes-file", str(notes), "--output", str(candidate)]

    def oras(cmd, **kwargs):
        assert cmd[:7] == ["oras", "push", "--image-spec", "v1.1", "--artifact-type",
                           "application/vnd.smart-home.release.v1+json", "--annotation"]
        assert cmd[8:] == ["docker.io/test-team/smart-home:updates-stable"]
        key, contents = cmd[7].split("=", 1)
        assert key == "io.smart-home.release"
        hub[channel.STABLE] = artifact(base64.b64decode(contents, validate=True))

    monkeypatch.setattr(publisher.subprocess, "run", oras)
    if one_step:
        publisher.main(["release", *signing, "--bootstrap"])
    else:
        publisher.main(["prepare", *signing])
        assert channel.STABLE not in hub
        publisher.main(["publish", *shared, "--input", str(candidate), "--bootstrap"])
    requests = []
    get = channel._get

    def record(request, limit):
        requests.append(urlsplit(request.full_url).path.rsplit("/", 1)[-1])
        return get(request, limit)

    monkeypatch.setattr(channel, "_get", record)
    release = channel.fetch(REPO, public)
    assert release == json.loads(candidate.read_bytes()) and release["notes"] == "设备端可见"
    assert requests[:2] == ["token", "updates-stable"]
    assert len(requests) == 8 and set(requests[2:]) == set(indexes())
    corrupted = json.loads(hub[channel.STABLE])
    corrupted["layers"][0]["size"] = 200
    hub[channel.STABLE] = encode(corrupted)
    with pytest.raises(ValueError, match="稳定通道格式错误"):
        channel.fetch(REPO, public)
