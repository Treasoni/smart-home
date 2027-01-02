"""Read the signed, public Docker Hub channel. No Docker or registry credentials."""

import base64
import hashlib
from http.client import HTTPException
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

STABLE = "updates-stable"
TEST_REPOSITORY = "docker.io/zhqnboutlook/smart-home-test"
ARTIFACT = "application/vnd.smart-home.release.v1+json"
ANNOTATION = "io.smart-home.release"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
INDEXES = ("application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json")
IMAGES = (MANIFEST, "application/vnd.docker.distribution.manifest.v2+json")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
RELEASE_LIMIT = 8192
LIBRETV_REFERENCE = re.compile(r"ghcr[.]io/librespark/libretv@sha256:[0-9a-f]{64}")
_OFFLINE_DOMAIN = b"smart-home/offline-images/v1\x00"
_DOMAIN = b"smart-home/updates-stable/v1\x00"
_NUMBER = r"(?:0|[1-9][0-9]{0,8})"


def version_tuple(value: str) -> tuple[int, ...]:
    if not isinstance(value, str) or not re.fullmatch(rf"v{_NUMBER}\.{_NUMBER}\.{_NUMBER}", value):
        raise ValueError("版本号必须为 vX.Y.Z")
    return tuple(map(int, value[1:].split(".")))


def _repository(value: str) -> str:
    if value == TEST_REPOSITORY:
        return value.removeprefix("docker.io/")
    if (not isinstance(value, str) or len(value) > 255
            or not re.fullmatch(r"docker\.io/[a-z0-9]+(?:[_-][a-z0-9]+)*/smart-home", value)):
        raise ValueError("仅支持 Docker Hub 的 smart-home 仓库")
    return value.removeprefix("docker.io/")


def allows(release: dict, current: str) -> bool:
    """The running release must be within the signed range. Equal versions cannot reinstall."""
    return version_tuple(release["min_version"]) <= version_tuple(current) < version_tuple(release["version"])


def _json_object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("JSON 字段重复")
    return values


def parse(data: bytes) -> dict:
    try:
        result = json.loads(data.decode("utf-8"), object_pairs_hook=_json_object)
    except (ValueError, RecursionError) as error:
        raise ValueError("无效的 JSON") from error
    if not isinstance(result, dict):
        raise ValueError("需要 JSON 对象")
    return result


def _encode(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def _message(payload: dict, repository: str) -> bytes:
    _repository(repository)
    fields = {"schema", "repository", "version", "min_version", "images", "notes"}
    if set(payload) != fields or payload["schema"] != ARTIFACT or payload["repository"] != repository:
        raise ValueError("升级清单格式或仓库不匹配")
    if version_tuple(payload["min_version"]) > version_tuple(payload["version"]):
        raise ValueError("最低版本高于目标版本")
    notes = payload["notes"]
    if not isinstance(notes, str) or not notes.strip() or len(notes.encode()) > 4096:
        raise ValueError("请提供 1 至 4096 字节的更新说明")
    images = payload["images"]
    if not isinstance(images, dict) or set(images) != {"hub", "cinema"}:
        raise ValueError("缺少双产品镜像")
    if not all(isinstance(item, str) and DIGEST.fullmatch(item) for item in images.values()):
        raise ValueError("无效的镜像索引摘要")
    if images["hub"] == images["cinema"]:
        raise ValueError("两个产品不能使用同一镜像")
    return _DOMAIN + _encode(payload)


def _base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _decode(value: str, length: int) -> bytes:
    if not isinstance(value, str) or len(value) > 2 * length:
        raise ValueError("无效的 Base64 数据")
    data = base64.b64decode(value, validate=True)
    if len(data) != length or _base64(data) != value:
        raise ValueError("无效的 Base64 数据")
    return data


def public_key(private_key: Ed25519PrivateKey) -> str:
    return _base64(private_key.public_key().public_bytes_raw())


def sign(payload: dict, private_key: Ed25519PrivateKey) -> bytes:
    signature = private_key.sign(_message(payload, payload.get("repository")))
    data = _encode({**payload, "signature": _base64(signature)})
    if len(data) > RELEASE_LIMIT:
        raise ValueError("升级清单过长")
    return data


def verify(data: bytes, public_key: str, repository: str) -> dict:
    if len(data) > RELEASE_LIMIT:
        raise ValueError("升级清单过长")
    payload = parse(data)
    signature = payload.pop("signature", None)
    try:
        key = Ed25519PublicKey.from_public_bytes(_decode(public_key, 32))
        key.verify(_decode(signature, 64), _message(payload, repository))
    except InvalidSignature as error:
        raise ValueError("升级清单签名不匹配") from error
    return {**payload, "signature": signature}


def _offline_message(payload: dict, release: dict) -> bytes:
    # Docker save/load does not always preserve repository references. Authenticate
    # the exact local IDs independently, bound to one verified release.
    ids = payload.get("ids")
    if (set(payload) != {"release", "ids", "libretv"} or payload["release"] != release["signature"]
            or not isinstance(ids, dict)
            or set(ids) not in ({"hub", "cinema", "libretv", "updater"},
                                {"hub", "cinema", "libretv", "updater", "ha"})
            or not all(isinstance(v, str) and DIGEST.fullmatch(v) for v in ids.values())
            or len(set(ids.values())) != len(ids) or not isinstance(payload["libretv"], str)
            or not LIBRETV_REFERENCE.fullmatch(payload["libretv"])):
        raise ValueError("离线镜像清单与初始版本不匹配")
    return _OFFLINE_DOMAIN + _encode(payload)


def sign_offline(release: dict, ids: dict, libretv: str, key: Ed25519PrivateKey) -> str:
    verify(_encode(release), public_key(key), release["repository"])
    payload = {"release": release["signature"], "ids": ids, "libretv": libretv}
    signature = key.sign(_offline_message(payload, release))
    return _base64(_encode({**payload, "signature": _base64(signature)}))


def verify_offline(encoded: str, release: dict, public_key: str) -> dict:
    if not isinstance(encoded, str) or len(encoded) > 4096:
        raise ValueError("无效的离线镜像清单")
    payload = parse(base64.b64decode(encoded, validate=True))
    signature = _decode(payload.pop("signature", None), 64)
    try:
        key = Ed25519PublicKey.from_public_bytes(_decode(public_key, 32))
        key.verify(signature, _offline_message(payload, release))
    except InvalidSignature as error:
        raise ValueError("离线镜像签名不匹配") from error
    return {**payload, "sources": release["images"]}


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class MissingManifest(ValueError):
    """Only a verified Registry MANIFEST_UNKNOWN response permits channel bootstrap."""


def _empty_blob(descriptor) -> bool:
    # ORAS uses the OCI 1.1 empty JSON descriptor for an annotation-only artifact.
    return (isinstance(descriptor, dict)
            and descriptor.get("mediaType") == "application/vnd.oci.empty.v1+json"
            and descriptor.get("digest") == digest(b"{}") and descriptor.get("size") == 2)


def _get(request: Request, limit: int) -> tuple[bytes, str | None]:
    # Never follow redirects, including redirects that would forward a Bearer token.
    try:
        with build_opener(_NoRedirect()).open(request, timeout=12) as response:
            if response.status != 200:
                raise ValueError("Docker Hub 返回异常状态")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError("Docker Hub 响应过大")
            return data, response.headers.get("Docker-Content-Digest")
    except HTTPError as error:
        with error:
            if error.code == 404:
                errors = parse(error.read(4096)).get("errors")
                if (isinstance(errors, list) and len(errors) == 1 and isinstance(errors[0], dict)
                        and errors[0].get("code") == "MANIFEST_UNKNOWN"):
                    raise MissingManifest("Docker Hub 尚未发布此清单") from None
        raise ValueError(f"Docker Hub 请求失败（HTTP {error.code}）") from None
    except (URLError, OSError, HTTPException):
        raise ValueError("无法连接 Docker Hub") from None


class Registry:
    """Anonymous pull-only requests to fixed endpoints. No registry-supplied auth URLs."""

    def __init__(self, repository: str):
        self.repository = repository
        name = _repository(repository)
        self._base = f"https://registry-1.docker.io/v2/{name}/manifests/"
        query = urlencode({"service": "registry.docker.io", "scope": f"repository:{name}:pull"})
        data, _ = _get(Request("https://auth.docker.io/token?" + query), 32768)
        token = parse(data).get("token")
        if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9._~+/=-]{1,16384}", token):
            raise ValueError("Docker Hub 匿名认证失败")
        self._auth = "Bearer " + token

    def manifest(self, ref: str, types: tuple[str, ...]) -> bytes:
        if ref != STABLE and not DIGEST.fullmatch(ref):
            version_tuple(ref.removeprefix("cinema-"))
        headers = {"Accept": ", ".join(types), "Authorization": self._auth}
        data, expected = _get(Request(self._base + ref, headers=headers), 262144)
        if digest(data) != expected or (DIGEST.fullmatch(ref) and ref != expected):
            raise ValueError("Docker Hub 清单摘要不匹配")
        manifest = parse(data)
        if manifest.get("schemaVersion") != 2 or manifest.get("mediaType") not in types:
            raise ValueError("Docker Hub 清单格式错误")
        return data

    def stable(self, public_key: str) -> dict:
        manifest = parse(self.manifest(STABLE, (MANIFEST,)))
        annotations = manifest.get("annotations")
        layers = manifest.get("layers")
        if (manifest.get("artifactType") != ARTIFACT or not isinstance(annotations, dict)
                or not _empty_blob(manifest.get("config")) or not isinstance(layers, list)
                or len(layers) != 1 or not _empty_blob(layers[0])):
            raise ValueError("稳定通道格式错误")
        # Keep the small signed release inline. No blobs, CDN redirects or arbitrary URLs.
        value = annotations.get(ANNOTATION)
        if not isinstance(value, str) or len(value) > RELEASE_LIMIT * 2:
            raise ValueError("稳定通道缺失签名清单")
        return verify(base64.b64decode(value, validate=True), public_key, self.repository)


def inspect_index(data: bytes, registry: Registry | None = None) -> str:
    """Verify both product platforms. BuildKit attestations do not count as platforms."""
    index = parse(data)
    if index.get("mediaType") not in INDEXES or index.get("schemaVersion") != 2:
        raise ValueError("需要双平台镜像索引")
    descriptors = index.get("manifests")
    if not isinstance(descriptors, list):
        raise ValueError("镜像索引中缺少清单")
    platforms = {}
    for item in descriptors:
        if not isinstance(item, dict) or not isinstance(item.get("platform"), dict):
            raise ValueError("无效的平台信息")
        platform = item["platform"]
        architecture = platform.get("architecture")
        if platform.get("os") != "linux" or architecture not in ("amd64", "arm64"):
            continue
        expected = item.get("digest")
        size = item.get("size")
        if (architecture in platforms or item.get("mediaType") not in IMAGES
                or not isinstance(expected, str) or not DIGEST.fullmatch(expected)
                or type(size) is not int or size <= 0):
            raise ValueError("镜像索引中的平台有重复或摘要、类型、大小异常")
        platforms[architecture] = expected
        if registry:
            manifest = registry.manifest(expected, (item["mediaType"],))
            if len(manifest) != size:
                raise ValueError("平台清单与镜像索引不匹配")
    if len(set(platforms.values())) != 2:
        raise ValueError("需要 linux/amd64 和 linux/arm64 两个平台的独立清单")
    return digest(data)


def image_digests(version: str, *, registry=None, offline=None) -> dict:
    version_tuple(version)
    result = {}
    for product, prefix in (("hub", ""), ("cinema", "cinema-")):
        tag = prefix + version
        if offline is not None:
            data = (offline / (tag + ".json")).read_bytes()
        else:
            data = registry.manifest(tag, INDEXES)
        result[product] = inspect_index(data, registry)
    return result


def fetch(repository: str, public_key: str) -> dict:
    registry = Registry(repository)
    release = registry.stable(public_key)
    if image_digests(release["version"], registry=registry) != release["images"]:
        raise ValueError("公开标签与签名清单摘要不一致")
    return release
