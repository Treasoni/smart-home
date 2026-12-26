"""Validate the static, self-contained GLB subset accepted by the local furniture library."""

import json
import math
import struct
import zlib
from collections import Counter

from fastapi import HTTPException

MAX_MODEL_BYTES = 20 * 1024 * 1024
MAX_VERTICES = 300_000
MAX_TRIANGLES = 200_000
MAX_PRIMITIVES = 1024
EXTENSIONS = {"KHR_materials_unlit", "KHR_texture_transform"}
COMPONENTS = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
DIMENSIONS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _check(condition: object, message: str = "请检查 GLB 模型文件的格式和数据") -> None:
    if not condition:
        raise HTTPException(422, message)


def _integer(value, limit: int) -> int:
    _check(type(value) is int and 0 <= value <= limit)
    return value


def _ref(entries: list, index):
    return entries[_integer(index, len(entries) - 1)]


def _objects(parent: dict, key: str, maximum: int) -> list[dict]:
    items = parent.get(key, [])
    _check(isinstance(items, list) and len(items) <= maximum and all(isinstance(x, dict) for x in items))
    return items


def _vector(value, size: int) -> None:
    _check(isinstance(value, list) and len(value) == size
           and all(type(n) in (int, float) and abs(n) <= 3.4028235e38 for n in value))


def _unique_object(pairs: list) -> dict:
    result = dict(pairs)
    _check(len(result) == len(pairs))
    return result


def _metadata(value, depth: int = 0) -> None:
    _check(depth <= 64)
    if isinstance(value, dict):
        for key, child in value.items():
            _check(key.lower() not in {"uri", "url", "script", "scripts", "__proto__", "prototype", "constructor"},
                   "仅支持不含外部资源、数据链接或脚本的自包含模型")
            if key == "extensions":
                _check(isinstance(child, dict) and child.keys() <= EXTENSIONS
                       and all(isinstance(x, dict) for x in child.values()), "模型包含不支持的扩展")
            if key == "name":
                _check(isinstance(child, str))
            _metadata(child, depth + 1)
    elif isinstance(value, list):
        for entry in value:
            _metadata(entry, depth + 1)
    elif isinstance(value, float):
        _check(math.isfinite(value))


def _parse(data: bytes) -> tuple[dict, memoryview]:
    _check(28 < len(data) <= MAX_MODEL_BYTES and len(data) % 4 == 0, "GLB 文件为空、长度异常或超过 20 MiB")
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    _check((magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON"), "请导入 glTF 2.0 格式的 GLB")
    start = 28 + size
    _check(size % 4 == 0 and start < length and size <= 4 * 1024 * 1024)
    _check(struct.unpack_from("<I4s", data, start - 8) == (length - start, b"BIN\0"))
    try:
        root = json.loads(data[20:start - 8].decode("utf-8"), object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        raise HTTPException(422, "模型的 JSON 描述无效") from None
    _check(isinstance(root, dict))
    _metadata(root)
    _check(isinstance(root.get("asset"), dict) and root["asset"].get("version") == "2.0")
    _check(root["asset"].get("minVersion", "2.0") == "2.0")
    for field in ("extensionsUsed", "extensionsRequired"):
        names = root.get(field, [])
        _check(isinstance(names, list) and all(isinstance(n, str) and n in EXTENSIONS for n in names),
               "仅支持静态家具模型及不受光照、纹理变换扩展")
    _check(all(root.get(k, []) == [] for k in ("animations", "skins", "cameras", "lights")),
           "请移除动画、蒙皮、相机和灯光")
    buffers = _objects(root, "buffers", 1)
    _check(len(buffers) == 1)
    count = _integer(buffers[0].get("byteLength"), length - start)
    _check(0 < count and length - start - count <= 3 and not any(data[start + count:]))
    return root, memoryview(data)[start:start + count]


def _views(root: dict, binary: memoryview) -> list[memoryview]:
    result = []
    allocated = 0
    for view in _objects(root, "bufferViews", 4096):
        _integer(view.get("buffer"), 0)
        offset = _integer(view.get("byteOffset", 0), len(binary))
        size = _integer(view.get("byteLength"), len(binary) - offset)
        allocated += size
        _check(size > 0 and allocated <= 3 * MAX_MODEL_BYTES, "模型缓冲区切片总量超限")
        if "byteStride" in view:
            _check(4 <= _integer(view["byteStride"], 252) and view["byteStride"] % 4 == 0)
        result.append(binary[offset:offset + size])
    return result


def _scene_instances(root: dict, meshes: list) -> Counter:
    nodes = _objects(root, "nodes", 512)
    scenes = _objects(root, "scenes", 64)
    active = _ref(scenes, root.get("scene", 0))
    children = set()
    for node in nodes:
        _check(not {"skin", "weights", "camera", "light"} & node.keys(), "仅支持静态家具节点")
        if "mesh" in node:
            _ref(meshes, node["mesh"])
        if "matrix" in node:
            _check(not {"translation", "rotation", "scale"} & node.keys())
        for name, length in (("matrix", 16), ("translation", 3), ("rotation", 4), ("scale", 3)):
            if name in node:
                _vector(node[name], length)
        _check(isinstance(node.get("children", []), list))
        for child in node.get("children", []):
            _ref(nodes, child)
            _check(child not in children, "节点不能重复引用或拥有多个父节点")
            children.add(child)

    # Verify the whole forest, including disconnected cycles, then account for
    # every mesh instance created by the loader, even in non-default scenes.
    roots = set(range(len(nodes))) - children
    visited = set()

    def visit(index: int, depth: int) -> None:
        _check(depth <= 64 and index not in visited, "模型节点层级过深或含有循环引用")
        visited.add(index)
        for child in nodes[index].get("children", []):
            visit(child, depth + 1)

    for index in roots:
        visit(index, 1)
    _check(len(visited) == len(nodes), "模型节点存在循环引用")
    instances = Counter()
    for scene in scenes:
        pending = scene.get("nodes", [])
        _check(isinstance(pending, list) and len(pending) <= len(nodes))
        for index in pending:
            _ref(nodes, index)
            _check(index in roots)
        _check(len(set(pending)) == len(pending))
        pending = pending.copy()
        found_mesh = False
        while pending:
            node = nodes[pending.pop()]
            if "mesh" in node:
                found_mesh = True
                instances[node["mesh"]] += 1
            pending.extend(node.get("children", []))
        if scene is active:
            _check(found_mesh, "默认场景中没有可用的家具网格")
    references = Counter(node["mesh"] for node in nodes if "mesh" in node)
    return instances | references


def _accessors(root: dict, views: list[memoryview]) -> list[dict]:
    accessors = _objects(root, "accessors", 4096)
    for accessor in accessors:
        _check("sparse" not in accessor, "暂不支持稀疏访问器")
        data = _ref(views, accessor.get("bufferView"))
        view = root["bufferViews"][accessor["bufferView"]]
        component = _integer(accessor.get("componentType"), 5126)
        kind = accessor.get("type")
        _check(component in COMPONENTS and isinstance(kind, str) and kind in DIMENSIONS)
        size = struct.calcsize("<" + COMPONENTS[component])
        width = size * DIMENSIONS[kind]
        count = _integer(accessor.get("count"), MAX_TRIANGLES * 3)
        offset = _integer(accessor.get("byteOffset", 0), len(data))
        stride = view.get("byteStride", width)
        _check(count and stride >= width and offset % size == 0 and view.get("byteOffset", 0) % size == 0)
        _check(offset + (count - 1) * stride + width <= len(data), "模型网格超出缓冲区范围")
        _check(type(accessor.get("normalized", False)) is bool)
        _check(not accessor.get("normalized") or component in (5120, 5121, 5122, 5123))
        for name in ("min", "max"):
            if name in accessor:
                _vector(accessor[name], DIMENSIONS[kind])
    return accessors


def _attribute(key: str, stream: dict, root: dict, views: list[memoryview]) -> None:
    component = stream["componentType"]
    kind = stream["type"]
    if key in ("POSITION", "NORMAL", "TANGENT"):
        _check(component == 5126 and kind == ("VEC4" if key == "TANGENT" else "VEC3"))
    elif key.startswith(("TEXCOORD_", "COLOR_")):
        _check(kind == "VEC2" if key.startswith("TEXCOORD_") else kind in ("VEC3", "VEC4"))
        _check(component == 5126 or (component in (5121, 5123) and stream.get("normalized")))
    else:
        _check(key.startswith("_"), "请移除蒙皮及不支持的顶点属性")
    if component == 5126:
        # Check the actual coordinates, not just the optional min/max metadata.
        view = stream["bufferView"]
        record = struct.Struct("<" + "f" * DIMENSIONS[kind])
        stride = root["bufferViews"][view].get("byteStride", record.size)
        offset = stream.get("byteOffset", 0)
        data = views[view]
        for index in range(stream["count"]):
            _check(all(map(math.isfinite, record.unpack_from(data, offset + index * stride))),
                   "模型坐标或顶点属性不是有限数值")


def _meshes(root: dict, views: list[memoryview]) -> None:
    accessors = _accessors(root, views)
    meshes = _objects(root, "meshes", 512)
    instances = _scene_instances(root, meshes)
    materials = _objects(root, "materials", 512)
    vertices = triangles = primitives = 0
    for index, mesh in enumerate(meshes):
        faces = _objects(mesh, "primitives", MAX_PRIMITIVES)
        _check(faces and "weights" not in mesh)
        copies = max(1, instances[index])
        primitives += len(faces) * copies
        _check(primitives <= MAX_PRIMITIVES, "模型图元过多")
        for face in faces:
            mode = _integer(face.get("mode", 4), 6)
            _check(mode >= 4 and "targets" not in face, "仅支持静态三角网格")
            if "material" in face:
                _ref(materials, face["material"])
            attributes = face.get("attributes")
            _check(isinstance(attributes, dict) and "POSITION" in attributes and len(attributes) <= 16)
            position = _ref(accessors, attributes["POSITION"])
            count = position["count"]
            vertices += copies * count
            _check(vertices <= MAX_VERTICES, "模型顶点超过 30 万")
            for key, ref in attributes.items():
                stream = _ref(accessors, ref)
                _check(stream["count"] == count)
                _attribute(key, stream, root, views)
            if "indices" in face:
                indices = _ref(accessors, face["indices"])
                _check(indices["type"] == "SCALAR" and not indices.get("normalized"))
                _check(indices["componentType"] in (5121, 5123, 5125))
                _check("byteStride" not in root["bufferViews"][indices["bufferView"]])
                count = indices["count"]
            _check(count >= 3 and (mode != 4 or count % 3 == 0))
            triangles += copies * (count // 3 if mode == 4 else count - 2)
            _check(triangles <= MAX_TRIANGLES, "模型三角面超过 20 万")
            if "indices" in face:
                data = views[indices["bufferView"]]
                offset = indices.get("byteOffset", 0)
                fmt = "<" + COMPONENTS[indices["componentType"]]
                span = data[offset:offset + count * struct.calcsize(fmt)]
                _check(all(i < position["count"] for i, in struct.iter_unpack(fmt, span)), "三角网格索引越界")


def _png(data: memoryview) -> tuple[int, int]:
    _check(data[:8] == b"\x89PNG\r\n\x1a\n")
    cursor = 8
    payload = 0
    for part in range(4096):
        _check(cursor + 12 <= len(data))
        size, tag = struct.unpack_from(">I4s", data, cursor)
        end = cursor + 8 + size
        _check(end + 4 <= len(data))
        _check(zlib.crc32(data[cursor + 4:end]) == struct.unpack_from(">I", data, end)[0])
        if not part:
            _check(tag == b"IHDR" and size == 13)
            width, height, bits, color, compression, filtering, interlace = struct.unpack_from(">IIBBBBB", data, cursor + 8)
            _check(bits in {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}.get(color, ()))
            _check(compression == filtering == 0 and interlace <= 1)
        elif tag == b"IEND":
            _check(size == 0 and end + 4 == len(data) and payload)
            return width, height
        elif tag == b"IDAT":
            payload += size
        else:
            _check(tag not in (b"IHDR", b"acTL", b"fcTL", b"fdAT"), "不支持动态 PNG 贴图")
        cursor = end + 4
    raise HTTPException(422, "PNG 贴图数据段过多")


def _jpeg(data: memoryview) -> tuple[int, int]:
    _check(data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9")
    cursor = 2
    width = height = 0
    for _ in range(4096):
        _check(cursor + 4 < len(data) and data[cursor] == 255)
        if data[cursor + 1] == 255:
            cursor += 1
            continue
        tag, size = struct.unpack_from(">BH", data, cursor + 1)
        _check(size >= 2 and cursor + 2 + size <= len(data) - 2)
        if tag in (0xc0, 0xc1, 0xc2):
            _check(size >= 11 and not width)
            height, width, channels = struct.unpack_from(">HHB", data, cursor + 5)
            _check(size == 8 + 3 * channels and channels in (1, 3, 4))
        if tag == 0xda:
            _check(size >= 8 and cursor + 2 + size < len(data) - 2)
            return width, height
        cursor += 2 + size
    raise HTTPException(422, "JPEG 贴图数据段过多")


def _texture_info(info, textures: list) -> None:
    _check(isinstance(info, dict))
    _ref(textures, info.get("index"))
    _integer(info.get("texCoord", 0), 3)
    transform = info.get("extensions", {}).get("KHR_texture_transform", {})
    _integer(transform.get("texCoord", 0), 3)
    for name in ("offset", "scale"):
        if name in transform:
            _vector(transform[name], 2)
    _vector([transform.get("rotation", 0)], 1)


def _materials(root: dict, views: list[memoryview]) -> None:
    images = _objects(root, "images", 64)
    pixels = encoded = 0
    for image in images:
        view = _ref(views, image.get("bufferView"))
        _check("byteStride" not in root["bufferViews"][image["bufferView"]])
        encoded += len(view)
        _check(encoded <= MAX_MODEL_BYTES)
        mime = image.get("mimeType")
        _check(mime in ("image/png", "image/jpeg"), "贴图仅支持内嵌 PNG 或 JPEG")
        width, height = _png(view) if mime == "image/png" else _jpeg(view)
        pixels += width * height
        _check(0 < width <= 4096 and 0 < height <= 4096 and pixels <= 4096 ** 2,
               "贴图单边不可超过 4096 像素，总像素不可超过 4096 × 4096")

    textures = _objects(root, "textures", 64)
    samplers = _objects(root, "samplers", 64)
    for texture in textures:
        _ref(images, texture.get("source"))
        if "sampler" in texture:
            _ref(samplers, texture["sampler"])
    for material in _objects(root, "materials", 512):
        pbr = material.get("pbrMetallicRoughness", {})
        _check(isinstance(pbr, dict))
        if "baseColorFactor" in pbr:
            _vector(pbr["baseColorFactor"], 4)
        if "emissiveFactor" in material:
            _vector(material["emissiveFactor"], 3)
        for key in ("baseColorTexture", "metallicRoughnessTexture"):
            if key in pbr:
                _texture_info(pbr[key], textures)
        for key in ("normalTexture", "occlusionTexture", "emissiveTexture"):
            if key in material:
                _texture_info(material[key], textures)


def validate_glb(data: bytes) -> None:
    root, binary = _parse(data)
    views = _views(root, binary)
    _meshes(root, views)
    _materials(root, views)
