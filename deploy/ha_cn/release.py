"""Publisher and offline reader for detached, signed per-product delivery manifests."""

from graphlib import TopologicalSorter, CycleError
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field, TypeAdapter, model_validator

from .fields import Digest, Platform, Record, ReleaseRef, Version


MAX_MANIFEST = 1024 * 1024
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")]
PackageVersion = Annotated[str, Field(pattern=r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$")]
License = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.+-]{0,95}$")]


class Component(Record):
    name: Name
    kind: Literal["image", "integration", "dependency", "installer"]
    version: PackageVersion
    license_id: License
    size: int = Field(gt=0)
    archive_sha256: Digest
    image_id: Digest | None = None
    requires: tuple[Name, ...]

    @model_validator(mode="after")
    def valid(self):
        if (self.kind == "image") != (self.image_id is not None):
            raise ValueError("only container images must declare a platform image ID")
        if len(set(self.requires)) != len(self.requires):
            raise ValueError("duplicate dependency")
        return self


def _version(value: str) -> tuple[int, ...]:
    return tuple(map(int, TypeAdapter(Version).validate_python(value, strict=True)[1:].split(".")))


class Manifest(Record):
    format: Literal["smart-home.release/3"]
    product: Literal["home", "wall"]
    version: Version
    platform: Platform
    minimum_installer: Version
    components: tuple[Component, ...] = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def complete(self):
        names = {c.name for c in self.components}
        images = {c.name for c in self.components if c.kind == "image"}
        expected = {"smart-home", "home-assistant"} if self.product == "home" else {"smart-cinema"}
        if len(names) != len(self.components) or images != expected:
            raise ValueError("incomplete or conflicting components")
        if self.product == "wall" and any(c.kind == "integration" for c in self.components):
            raise ValueError("the wall cannot install HA integrations")
        if any(dep not in names for c in self.components for dep in c.requires):
            raise ValueError("missing dependency")
        try:
            TopologicalSorter({c.name: c.requires for c in self.components}).prepare()
        except CycleError:
            raise ValueError("dependency cycle") from None
        return self

    def payload(self) -> bytes:
        # The publisher emits one representation. The reader checks the exact received bytes.
        return json.dumps(self.model_dump(mode="json", exclude_none=True),
                          separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")

    def reference(self) -> ReleaseRef:
        return ReleaseRef(manifest_format=self.format, product=self.product, version=self.version, platform=self.platform,
                          manifest_sha256="sha256:" + hashlib.sha256(self.payload()).hexdigest())


def _check_components(folder: Path, manifest: Manifest) -> None:
    blobs = folder / "components"
    if blobs.is_symlink() or not blobs.is_dir():
        raise ValueError("expected a local components directory")
    if {item.name for item in blobs.iterdir()} != {c.name + ".tar" for c in manifest.components}:
        raise ValueError("unexpected component inventory")
    for component in manifest.components:
        path = blobs / (component.name + ".tar")
        if path.is_symlink() or not path.is_file() or path.stat().st_size != component.size:
            raise ValueError("invalid archive type or size")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if "sha256:" + digest.hexdigest() != component.archive_sha256:
            raise ValueError("archive digest mismatch")


def sign(folder: Path, manifest: Manifest, key: Ed25519PrivateKey) -> tuple[bytes, bytes]:
    """Sign only a complete set. No secret or verification key is exported into the package."""
    manifest = Manifest.model_validate(manifest)
    _check_components(folder, manifest)
    data = manifest.payload()
    if len(data) > MAX_MANIFEST:
        raise ValueError("manifest too large")
    return data, key.sign(data)


def _pin(directory: Path, ref: ReleaseRef) -> None:
    """One immutable digest per product, platform and version, even across processes."""
    if directory.is_symlink():
        raise ValueError("invalid release history directory")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = directory / f"{ref.product}-{ref.platform.split('/')[1]}-{ref.version}.sha256"
    temp = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    staged = Path(temp.name)
    expected = ref.manifest_sha256.encode("ascii")
    try:
        with temp:
            temp.write(expected)
            temp.flush()
            os.fsync(temp.fileno())
        try:
            os.link(staged, record)
        except FileExistsError:
            if (record.is_symlink() or not record.is_file() or record.stat().st_size != len(expected)
                    or record.read_bytes() != expected):
                raise ValueError("same version has a different or unknown release identity") from None
    finally:
        staged.unlink(missing_ok=True)
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def verify(folder: Path, key: Ed25519PublicKey, *, product: str, platform: str,
           installer_version: str, history: Path) -> Manifest:
    """Verify before remembering the identity. No imports, extraction or Docker operations."""
    if folder.is_symlink() or {p.name for p in folder.iterdir()} != {"release.json", "release.sig", "components"}:
        raise ValueError("unexpected release layout")
    for filename, limit in (("release.json", MAX_MANIFEST), ("release.sig", 64)):
        path = folder / filename
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise ValueError("invalid manifest or signature file")
    data = (folder / "release.json").read_bytes()
    try:
        key.verify((folder / "release.sig").read_bytes(), data)
    except InvalidSignature:
        raise ValueError("invalid release signature") from None
    manifest = Manifest.decode(data)
    if data != manifest.payload():
        raise ValueError("noncanonical release manifest")
    if (manifest.product, manifest.platform) != (product, platform):
        raise ValueError("wrong product or platform")
    if _version(installer_version) < _version(manifest.minimum_installer):
        raise ValueError("installer is too old")
    if history.resolve().is_relative_to(folder.resolve()):
        raise ValueError("release history must be outside the package")
    _check_components(folder, manifest)
    _pin(history, manifest.reference())
    return manifest
