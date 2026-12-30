"""Validate Hub release files and preflight without credentials or a registry."""

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]
REPOSITORY = "docker.io/release-fixture"
VERSION = "v1.2.3"


def script(name):
    spec = spec_from_file_location(name, ROOT / "deploy" / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


box = script("box")
release = script("build_release")


def test_single_repo_release_matches_public_installer_and_rejects_mixed_tags(tmp_path, monkeypatch):
    repo = "docker.io/zhqnboutlook/smart-home"
    source = (ROOT / "compose.yaml").read_bytes().replace(b"\r\n", b"\n")
    current = next(line.strip().split(b":")[-1].decode() for line in source.splitlines()
                   if line.strip().startswith(b"image: ") and b":cinema-" not in line)
    assert box.hub_compose(current, repo, check_root=True) == source
    generated = box.hub_compose(VERSION, repo)
    assert generated == source.replace(current.encode(), VERSION.encode())
    monkeypatch.setattr(box, "ROOT", tmp_path)
    path = tmp_path / "compose.yaml"
    for invalid in (generated.replace(b":cinema-", b":"),
                    generated.replace(b":cinema-v1.2.3", b":cinema-v1.2.4"),
                    generated.replace(b"zhqnboutlook", b"other", 1)):
        path.write_bytes(invalid)
        with pytest.raises(ValueError):
            box.hub_compose(VERSION, repo)


def test_hub_installer_keeps_the_root_settings_and_pins_both_products(tmp_path):
    box.render(VERSION, tmp_path, REPOSITORY)
    path = tmp_path / "compose.yaml"
    assert list(tmp_path.iterdir()) == [path]
    text = path.read_text(encoding="utf-8")
    assert text.count("pull_policy: missing") == 2
    assert all(needle not in text for needle in (":smoke", "never", "ghcr.io", "$", "build:"))
    for product in ("smart-home", "smart-cinema"):
        assert text.count(f"image: {REPOSITORY}/{product}:{VERSION}\n") == 1
    source = (ROOT / "compose.yaml").read_text(encoding="utf-8")

    def settings(contents):
        return [line for line in contents.splitlines() if not line.strip().startswith(("pull_policy:", "image:"))]

    assert settings(source) == settings(text)
    with pytest.raises(FileExistsError):
        box.render("v2.0.0", tmp_path, REPOSITORY)
    assert path.read_text(encoding="utf-8") == text


@pytest.mark.skipif(not shutil.which("docker"), reason="Docker CLI is not installed")
def test_generated_installer_resolves_without_extra_files(tmp_path):
    box.render(VERSION, tmp_path, REPOSITORY)
    resolved = json.loads(subprocess.check_output(
        ["docker", "compose", "-f", "compose.yaml", "config", "--format", "json"], cwd=tmp_path, timeout=20,
    ))
    assert {name: service["image"] for name, service in resolved["services"].items()} == {
        "hub": f"{REPOSITORY}/smart-home:{VERSION}",
        "cinema": f"{REPOSITORY}/smart-cinema:{VERSION}",
    }
    assert all(s["pull_policy"] == "missing" and "build" not in s for s in resolved["services"].values())


def test_cli_checks_source_checkout_and_accepts_repinning(tmp_path):
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    cli = shutil.copyfile(box.__file__, deploy / "box.py")
    source = tmp_path / "compose.yaml"
    source.write_bytes(box.hub_compose("v1.0.0", "docker.io/previous"))
    cmd = [sys.executable, str(cli), "--repository", REPOSITORY, "--tag", VERSION]
    assert subprocess.run([*cmd, "--check-root"], capture_output=True).returncode != 0
    subprocess.run([*cmd, "--output", "out"], cwd=tmp_path, check=True)
    data = (tmp_path / "out" / "compose.yaml").read_bytes()
    source.write_bytes(data)
    subprocess.run([*cmd, "--check-root"], check=True)
    assert source.read_bytes() == data
    assert data == box.hub_compose(VERSION, REPOSITORY)


@pytest.mark.parametrize("repo", [
    "docker.io", "docker.io/Demo", "docker.io/<namespace>", "docker.io/org/nested", "docker.io:443/team",
    "index.docker.io/team", "registry-1.docker.io/team", "docker.io/org\n", "docker.io/" + "a" * 256,
])
def test_explicit_hub_namespace_is_required(repo):
    with pytest.raises(ValueError):
        release.workflow_target(VERSION, "0" * 40, "org/project", repo)
    with pytest.raises(ValueError):
        box.hub_compose(VERSION, repo)


@pytest.mark.parametrize("tag", ["latest", "smoke", "ghcr-test-0123456789ab", "v01.2.3", "v1.2.3\n"])
def test_hub_requires_a_release_tag(tag):
    with pytest.raises(ValueError):
        box.hub_compose(tag, REPOSITORY)


def test_mixed_tags_local_files_and_wrong_products_cannot_ship(tmp_path, monkeypatch):
    text = box.hub_compose(VERSION, REPOSITORY).decode()
    monkeypatch.setattr(box, "ROOT", tmp_path)
    path = tmp_path / "compose.yaml"
    for bad in [
        text.replace(VERSION, "v1.2.4", 1),
        text.replace(REPOSITORY, "docker.io/other", 1),
        text.replace("smart-cinema:", "smart-home:"),
        text.replace("missing", "never"),
        text.replace(VERSION, "$TAG"),
        text + "    image: unexpected\n",
    ]:
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError):
            box.hub_compose(VERSION, REPOSITORY)
    local = text.replace(REPOSITORY + "/", "").replace(VERSION, "smoke").replace("missing", "never")
    path.write_text(local, encoding="utf-8")
    assert box.hub_compose(VERSION, REPOSITORY).decode() == text
    with pytest.raises(ValueError):
        box.hub_compose(VERSION, REPOSITORY, check_root=True)
    with pytest.raises(ValueError):
        box.render(VERSION, tmp_path / "out", REPOSITORY, bundle=True)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("status, error, allowed", [
    (0, "", False), (1, "ERROR: manifest unknown", True), (1, "ERROR: name: not found\n", True),
    (1, "unauthorized", False), (1, "registry unavailable", False),
])
def test_check_both_hub_tags_before_publication(monkeypatch, status, error, allowed):
    assert release.workflow_target(VERSION, "0" * 40, "org/project", REPOSITORY) == ("docker.io", REPOSITORY)
    seen = []

    def inspect(cmd, **kwargs):
        assert cmd[:-1] == ["docker", "buildx", "imagetools", "inspect", "--raw"]
        seen.append(cmd[-1])
        if len(seen) == 1:
            return subprocess.CompletedProcess(cmd, 1, stderr="ERROR: name: not found\n")
        return subprocess.CompletedProcess(cmd, status, stderr=error)

    monkeypatch.setattr(release.subprocess, "run", inspect)
    if allowed:
        release.check_hub_tags(VERSION, REPOSITORY)
    else:
        with pytest.raises(ValueError):
            release.check_hub_tags(VERSION, REPOSITORY)
    assert seen == [f"{REPOSITORY}/{name}:{VERSION}" for name in release.IMAGE_NAMES]
