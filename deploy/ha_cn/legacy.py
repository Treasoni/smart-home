"""Read an existing schema 1/2 deployment without executing its bundled code."""

from hashlib import sha256
from pathlib import Path
from typing import get_args

from ..release import manage
from .fields import Platform, ReleaseRef, read_json


_KEYS = {"schema", "version", "package_version", "platforms", "database_compatibility", "images", "files"}


def read_legacy(folder: Path, product: str, platform: str) -> ReleaseRef:
    """Identify a legacy rollback target. This does not authorize a managed HA release."""
    path = folder / "manifest.json"
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular legacy manifest")
    for marker in (folder / "release.json", folder / "release.sig"):
        if marker.is_symlink() or marker.exists():
            raise ValueError("mixed legacy and managed release files")
    raw = path.read_bytes()
    data = read_json(raw)
    if set(data) != _KEYS or type(data["schema"]) is not int or data["schema"] not in (1, 2):
        raise ValueError("unsupported legacy manifest")
    if data["version"] != data["package_version"] or data["database_compatibility"] != "snapshot-required":
        raise ValueError("invalid legacy release metadata")
    platforms = data["platforms"]
    if (not isinstance(platforms, list) or platform not in platforms
            or any(item not in get_args(Platform) for item in platforms)
            or len(platforms) != len(set(platforms))):
        raise ValueError("invalid or unsupported legacy platform")
    for entries in (data["images"], data["files"]):
        if not isinstance(entries, dict) or not all(isinstance(v, str) for v in entries.values()):
            raise ValueError("invalid legacy manifest entries")

    ref = ReleaseRef(manifest_format="split/1" if data["schema"] == 1 else "product/2",
                     product=product, version=data["version"], platform=platform,
                     manifest_sha256="sha256:" + sha256(raw).hexdigest())
    # Reuse the installed manager's file and image checks, preserving the
    # exact bytes bound to the old deployment and its recovery journal.
    if manage.manifest(folder.resolve()) != data or path.read_bytes() != raw:
        raise ValueError("legacy manifest changed during verification")
    return ref
