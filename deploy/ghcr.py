"""Guard the product packages on GHCR before and after a workflow push."""

import argparse
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import time
from urllib.parse import quote

from deploy.build_release import IMAGE_NAMES


def visibility(path):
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
        value = json.load(response)["visibility"]
        if not isinstance(value, str):
            raise RuntimeError(f"Missing package visibility for {path}")
        return value
    finally:
        connection.close()


def check(source, owner_type, *, before):
    account = {"User": "users", "Organization": "orgs"}[owner_type]
    owner, repo = source.lower().split("/")
    for name in IMAGE_NAMES:
        package = f"{repo}/{name}"
        path = f"/{account}/{owner}/packages/container/{quote(package, safe='')}"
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--before", action="store_true")
    mode.add_argument("--after", action="store_true")
    args = parser.parse_args()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if event["repository"]["private"] is not True:
        raise RuntimeError("Publish GHCR images only from a private source repository")
    check(os.environ["GITHUB_REPOSITORY"], event["repository"]["owner"]["type"], before=args.before)
