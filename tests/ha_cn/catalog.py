"""Signed, dependency-free HA light fixture. For an isolated, single-writer test volume only."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


DOMAIN = "cn_probe"
VERSIONS = ("1.0.0", "1.1.0")
FILES = ("manifest.json", "__init__.py", "config_flow.py", "light.py")
SIGNATURE = "catalog.sig"

INIT = '''from homeassistant.const import Platform


async def async_setup_entry(hass, entry):
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.LIGHT])
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, [Platform.LIGHT])
'''

FLOW = '''from homeassistant.config_entries import ConfigFlow


class ProbeFlow(ConfigFlow, domain="cn_probe"):
    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id("cn_probe")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="CN Probe", data={})
'''

LIGHT = '''from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.helpers.device_registry import DeviceInfo


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ProbeLight()])


class ProbeLight(LightEntity):
    _attr_unique_id = "cn_probe_light"
    _attr_has_entity_name = True
    _attr_name = None
    _attr_device_info = DeviceInfo(identifiers={("cn_probe", "fixture")}, name="CN Probe")
    _attr_should_poll = False
    _attr_is_on = False
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}
    _attr_extra_state_attributes = {"probe_version": "VERSION"}

    async def async_turn_on(self, **kwargs):
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        self._attr_is_on = False
        self.async_write_ha_state()
'''


def _files(version: str) -> dict[str, bytes]:
    if version not in VERSIONS:
        raise ValueError("Unsupported cn_probe version")
    manifest = dict(domain=DOMAIN, name="CN Probe", version=version, config_flow=True,
                    iot_class="local_push", requirements=[], single_config_entry=True)
    return {
        "manifest.json": json.dumps(manifest, sort_keys=True).encode(),
        "__init__.py": INIT.encode(),
        "config_flow.py": FLOW.encode(),
        "light.py": LIGHT.replace("VERSION", version).encode(),
    }


def _message(files: dict[str, bytes]) -> bytes:
    return json.dumps({name: sha256(data).hexdigest() for name, data in files.items()},
                      sort_keys=True).encode()


def build(folder: Path, version: str, signing_key: Ed25519PrivateKey) -> None:
    """Build in an empty directory on the publisher side. Never export the key."""
    files = _files(version)
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink() or any(folder.iterdir()):
        raise ValueError("Expected an empty package directory")
    files[SIGNATURE] = signing_key.sign(_message(files))
    for name, data in files.items():
        (folder / name).write_bytes(data)


def _verified(folder: Path, key: Ed25519PublicKey, *, installed=False):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Invalid package directory")
    names = {p.name for p in folder.iterdir()}
    if installed and "__pycache__" in names:
        cache = folder / "__pycache__"
        if cache.is_symlink() or not cache.is_dir() or any(
            f.is_symlink() or not f.is_file() or f.suffix != ".pyc" for f in cache.iterdir()
        ):
            raise ValueError("Unexpected cached files")
        names.remove("__pycache__")
    if names != {*FILES, SIGNATURE}:
        raise ValueError("Unexpected package contents")

    # All names are constants. Stage these same bytes, never reopen the source after verification.
    files = {}
    for name in (*FILES, SIGNATURE):
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            raise ValueError("Invalid package file")
        files[name] = path.read_bytes()
    signature = files.pop(SIGNATURE)
    try:
        key.verify(signature, _message(files))
    except InvalidSignature:
        raise ValueError("Invalid cn_probe signature") from None

    # This experiment deliberately supports only the two built-in fixtures.
    for version in VERSIONS:
        if files == _files(version):
            return version, {**files, SIGNATURE: signature}
    raise ValueError("Unknown cn_probe payload")


def verify(folder: Path, public_key: Ed25519PublicKey) -> str:
    return _verified(folder, public_key)[0]


def install(folder: Path, components: Path, public_key: Ed25519PublicKey, *, consent: bool) -> str:
    """Install, update or restore this fixture under a trusted custom_components mount."""
    if consent is not True:
        raise PermissionError("Administrator consent required")
    version, package = _verified(folder, public_key)
    if components.is_symlink():
        raise ValueError("Unexpected components symlink")
    components.mkdir(exist_ok=True)
    target = components / DOMAIN
    previous = components / ".cn_probe-previous"
    pending = components / ".cn_probe-next"
    if target.is_symlink() or previous.is_symlink() or pending.is_symlink():
        raise ValueError("Unexpected integration symlink")
    if previous.exists():
        # A prior interruption may have left either one or both fully written versions.
        _verified(previous, public_key, installed=True)
        if not target.exists():
            previous.rename(target)
        else:
            _verified(target, public_key, installed=True)
            shutil.rmtree(previous)
    current = _verified(target, public_key, installed=True)[0] if target.exists() else None
    if pending.exists():
        # Reuse only a complete, signed stage. Never sweep directories by prefix.
        staged_version = verify(pending, public_key)
        if current == version or staged_version != version:
            shutil.rmtree(pending)
    if current == version:
        return version

    if not pending.exists():
        # Move the temporary directory itself so an interrupted rename leaves no empty wrapper.
        with TemporaryDirectory(dir=components, prefix=".cn-probe-") as tmp:
            staged = Path(tmp)
            for name, data in package.items():
                (staged / name).write_bytes(data)
            verify(staged, public_key)
            staged.chmod(0o755)  # HA can read the finished fixture as another user.
            staged.rename(pending)
    if target.exists():
        target.rename(previous)
    try:
        pending.rename(target)
    except OSError:
        if previous.exists():
            previous.rename(target)
        raise
    if previous.exists():
        shutil.rmtree(previous)
    return version
