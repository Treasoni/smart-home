"""Guard the product packages on GHCR before and after a workflow push."""

import argparse
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import quote

from deploy.build_release import IMAGE_NAMES, NUMBER, check_platforms, validate_target


def get_json(path):
    connection = HTTPSConnection("api.github.com", timeout=20)
    try:
        connection.request("GET", path, headers={
            "Authorization": "Bearer " + os.environ["GH_TOKEN"],
            "Accept": "application/vnd.github+json",
            "User-Agent": "smart-home-publish",
        })
        response = connection.getresponse()
        if response.status == 404:
            return None
        if response.status != 200:
            raise RuntimeError(f"GHCR package check failed: HTTP {response.status} for {path}")
        return json.load(response)
    finally:
        connection.close()


def visibility(path):
    package = get_json(path)
    if package is None:
        return None
    if not isinstance(package["visibility"], str):
        raise RuntimeError(f"Missing package visibility for {path}")
    return package["visibility"]


def tags(path):
    result = {}
    page = 1
    while True:
        versions = get_json(f"{path}/versions?per_page=100&page={page}")
        if not isinstance(versions, list):
            raise RuntimeError(f"Cannot check all GHCR versions for {path}")
        for item in versions:
            for tag in item["metadata"]["container"]["tags"]:
                if tag in result or not re.fullmatch("sha256:[a-f0-9]{64}", item["name"]):
                    raise RuntimeError(f"Ambiguous GHCR tag {tag}")
                result[tag] = item["name"]
        if len(versions) < 100:
            return result
        page += 1


def ensure_new(version, existing):
    target = tuple(map(int, version[1:].split(".")))
    for tag in existing:
        if re.fullmatch(rf"v{NUMBER}\.{NUMBER}\.{NUMBER}", tag):
            if tuple(map(int, tag[1:].split("."))) >= target:
                raise RuntimeError(f"Release {tag} already exists. Refusing to publish {version}")


def packages(source, owner_type):
    account = {"User": "users", "Organization": "orgs"}[owner_type]
    owner, repo = source.lower().split("/")
    for name in IMAGE_NAMES:
        package = f"{repo}/{name}"
        path = f"/{account}/{owner}/packages/container/{quote(package, safe='')}"
        yield name, path


def check(source, owner_type, *, before, version=None):
    for name, path in packages(source, owner_type):
        package = f"{source}/{name}"
        status = visibility(path)
        if status is None and before:
            # GHCR creates new packages as private. Never accept a missing package after the push.
            print(f"{package}: not found, checking again after publication")
            continue
        if not before:
            for delay in (2, 4, 8, 16):
                if status is not None:
                    break
                time.sleep(delay)
                status = visibility(path)
        if status != "private":
            raise RuntimeError(f"Expected private package {package}, got {status!r}")
        print(f"{package}: private")
        if before and version:
            ensure_new(version, tags(path))
            print(f"{package}: {version} available")


def inspect_digest(ref):
    result = subprocess.check_output(
        ["docker", "buildx", "imagetools", "inspect", ref], text=True, timeout=90,
    )
    match = re.search(r"^Digest:\s+(sha256:[0-9a-f]{64})\s*$", result, re.MULTILINE)
    if not match:
        raise RuntimeError(f"Missing top-level digest for {ref}")
    return match.group(1)


def retag(image, target):
    subprocess.run(["docker", "buildx", "imagetools", "create", "--tag", target, image],
                   check=True, timeout=120)


def promote(source, owner_type, version, images):
    """Validate both indexes first. Never rebuild, move a release tag or delete a manifest."""
    repo = "ghcr.io/" + source.lower()
    validate_target(version, repo)
    if set(images) != set(IMAGE_NAMES) or any(
        not re.fullmatch(re.escape(f"{repo}/{name}@") + "sha256:[0-9a-f]{64}", images[name])
        for name in IMAGE_NAMES
    ):
        raise ValueError("Expected the two verified GHCR image references for this repository")

    previous = {}
    for name, path in packages(source, owner_type):
        base, digest = images[name].split("@")
        current = tags(path)
        if current.pop(version, None) != digest or inspect_digest(f"{base}:{version}") != digest:
            raise RuntimeError(f"Published digest changed for {base}:{version}")
        ensure_new(version, current)
        check_platforms(images[name])
        previous[base] = current.get("latest")
        print(f"{base} previous latest: {previous[base] or 'absent'}")

    attempted = []
    try:
        for name in IMAGE_NAMES:
            base, digest = images[name].split("@")
            attempted.append((base, digest))
            retag(images[name], f"{base}:latest")
        for base, digest in attempted:
            for tag in (version, "latest"):
                if inspect_digest(f"{base}:{tag}") != digest:
                    raise RuntimeError(f"Unexpected digest for {base}:{tag}")
            print(f"{base} {version} = latest = {digest} (linux/amd64, linux/arm64)")
    except Exception:
        # GHCR has no cross-package transaction. Only undo a change we can identify.
        for base, digest in reversed(attempted):
            target = f"{base}:latest"
            old = previous[base]
            if not old:
                print(f"::warning::No previous {target}. Check manually before delivery.")
                continue
            try:
                if inspect_digest(target) == digest and old != digest:
                    retag(f"{base}@{old}", target)
                    if inspect_digest(target) != old:
                        raise RuntimeError(f"Rollback mismatch for {target}")
            except Exception as exc:
                print(f"::error::Check {target} rollback to {old}: {exc}")
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--before", action="store_true")
    mode.add_argument("--after", action="store_true")
    mode.add_argument("--promote", action="store_true")
    parser.add_argument("--version")
    args = parser.parse_args()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if event["repository"]["private"] is not True:
        raise RuntimeError("Publish GHCR images only from a private source repository")
    source = os.environ["GITHUB_REPOSITORY"]
    owner_type = event["repository"]["owner"]["type"]
    if args.preflight:
        args.version = os.environ["GITHUB_REF"].removeprefix("refs/heads/release/ghcr-")
        validate_target(args.version, "ghcr.io/" + source.lower())
    elif args.version or args.promote:
        if not args.version or os.environ["GITHUB_REF"] != f"refs/tags/{args.version}":
            raise RuntimeError("Expected the current release tag")
        validate_target(args.version, "ghcr.io/" + source.lower())
    check(source, owner_type, before=args.before or args.preflight, version=args.version)
    if args.promote:
        promote(source, owner_type, args.version, json.loads(os.environ["IMAGES"]))
        check(source, owner_type, before=False)
