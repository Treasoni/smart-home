"""All fixtures are generated in memory. No network or user model files."""

import json
import struct
import zlib

import pytest
from fastapi import HTTPException

from app.model_validation import MAX_MODEL_BYTES, validate_glb

TRIANGLE = struct.pack("<9f", 0, 0, 0, 1, 0, 1, 0, 1, 0)


def document():
    return {
        "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "bufferViews": [{"buffer": 0, "byteLength": 36}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 3,
                       "min": [0, 0, 0], "max": [1, 1, 1]}],
    }


def glb(doc, binary=TRIANGLE):
    doc = {"buffers": [{"byteLength": len(binary)}], **doc}
    blob = json.dumps(doc).encode()
    blob += b" " * (-len(blob) % 4)
    binary += b"\0" * (-len(binary) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(blob) + len(binary), len(blob), b"JSON")
            + blob + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def invalid(data):
    with pytest.raises(HTTPException) as exc:
        validate_glb(data)
    assert exc.value.status_code == 422


def test_header_chunks_json_and_padding():
    original = glb(document())
    validate_glb(original)  # scene is optional, defaults to the first one.
    for data in (
        b"", original[:16], original[:-4], original + b"\0" * 4, b"?" * (MAX_MODEL_BYTES + 4),
        b"glTF\x01" + original[5:], original[:12] + b"\xff" * 4 + original[16:],
        original.replace(b"JSON", b"BIN\0"), original.replace(b"BIN\0", b"JSON"),
        original[:20] + b"\xff" + original[21:], original.replace(b"2.0", b"1.0"),
        glb({**document(), "buffers": [{"byteLength": 32}]}),
        glb({**document(), "buffers": [{"byteLength": 36}, {"byteLength": 1}]}),
    ):
        invalid(data)


@pytest.mark.parametrize("change", [
    {"buffers": [{"byteLength": 36, "uri": "file.bin"}]},
    {"images": [{"uri": "https://example.invalid/texture.png"}]},
    {"extras": {"url": "https://example.invalid/model.glb"}},
    {"images": [{"uri": "data:image/png;base64,invalid"}]},
    {"extras": {"script": "invalid"}}, {"animations": [{}]}, {"skins": [{}]}, {"cameras": [{}]},
    {"nodes": [{"mesh": 0, "skin": 0}]}, {"nodes": [{"mesh": 0, "weights": [1]}]},
    {"extensionsUsed": ["KHR_draco_mesh_compression"]}, {"extensionsRequired": ["EXT_meshopt_compression"]},
    {"extensions": {"KHR_lights_punctual": {}}}, {"nodes": [{"mesh": 0, "scale": [1, 1, float("nan")]}]},
    {"scene": False}, {"nodes": [{"mesh": 2}]}, {"scenes": [{"nodes": [0, 0]}]},
    {"nodes": [{"mesh": 0}, {"children": [2]}, {"children": [1]}]},  # Unreachable cycle
    {"nodes": [{"mesh": 0, "children": [1, 2]}, {"children": [2]}, {}]},
    {"nodes": [{"mesh": 0}] * 513}, {"nodes": [{"children": [i + 1]} for i in range(64)] + [{"mesh": 0}]},
])
def test_unsupported_or_unbounded_scenes(change):
    invalid(glb({**document(), **change}))


def test_interleaved_positions_and_unsigned_indices():
    doc = document()
    data = b"".join(struct.pack("<4f", 0, *xyz) for xyz in struct.iter_unpack("<3f", TRIANGLE))
    doc["bufferViews"] = [{"buffer": 0, "byteLength": 48, "byteStride": 16},
                          {"buffer": 0, "byteOffset": 48, "byteLength": 3}]
    doc["accessors"][0]["byteOffset"] = 4
    doc["accessors"].append({"bufferView": 1, "componentType": 5121, "type": "SCALAR", "count": 3})
    face = doc["meshes"][0]["primitives"][0]
    face["indices"] = 1
    for mode in (4, 5, 6):
        face["mode"] = mode
        validate_glb(glb(doc, data + bytes([0, 1, 2])))
        invalid(glb(doc, data + bytes([0, 1, 3])))


def test_buffers_and_attribute_bounds():
    for key, changes in (
        ("accessors", [{"count": 4}, {"componentType": 5121}, {"type": "VEC2"}, {"byteOffset": -1},
                       {"sparse": {}}, {"bufferView": False}, {"normalized": True}, {"min": [0]}]),
        ("bufferViews", [{"byteStride": 8}, {"byteStride": 13}, {"byteOffset": 1}, {"buffer": -1}]),
    ):
        for change in changes:
            doc = document()
            doc[key][0].update(change)
            invalid(glb(doc))
    for change in ({"targets": []}, {"mode": 1}, {"indices": 0}, {"material": 0},
                   {"attributes": {"POSITION": 0, "JOINTS_0": 0}}):
        doc = document()
        doc["meshes"][0]["primitives"][0].update(change)
        invalid(glb(doc))
    invalid(glb(document(), struct.pack("<f", float("inf")) + TRIANGLE[4:]))


def test_count_instantiated_vertices_triangles_and_draw_calls():
    doc = document()
    doc["nodes"] = [{"mesh": 0}] * 100
    doc["scenes"][0]["nodes"] = list(range(100))
    face = doc["meshes"][0]["primitives"][0]
    doc["meshes"][0]["primitives"] = [face] * 11
    invalid(glb(doc))
    doc["meshes"][0]["primitives"] = [face]
    data = TRIANGLE * 1000
    doc["bufferViews"][0]["byteLength"] = len(data)
    doc["accessors"][0]["count"] = 3000
    validate_glb(glb(doc, data))
    doc["nodes"].append({"mesh": 0})
    doc["scenes"][0]["nodes"].append(100)
    invalid(glb(doc, data))
    face["mode"] = 5
    doc["nodes"].pop()
    doc["scenes"][0]["nodes"].pop()
    invalid(glb(doc, data))


def png(width=1, height=1):
    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0\0")) + chunk(b"IEND", b""))


def jpeg(width=1):
    # Single greyscale 8x8 block with a zero DC coefficient and end of block.
    def segment(marker, payload):
        return struct.pack(">BBH", 255, marker, 2 + len(payload)) + payload

    codes = b"\x01" + bytes(16)
    return (b"\xff\xd8" + segment(219, b"\0" + b"\1" * 64)
            + segment(192, struct.pack(">BHHBBBB", 8, 1, width, 1, 1, 17, 0))
            + segment(196, b"\0" + codes + b"\x10" + codes)
            + segment(218, b"\1\1\0\0\x3f\0") + b"\x3f\xff\xd9")


def textured(blob, mime, copies=1):
    doc = document()
    doc["extensionsUsed"] = ["KHR_materials_unlit", "KHR_texture_transform"]
    doc["bufferViews"].append({"buffer": 0, "byteOffset": 36, "byteLength": len(blob)})
    doc["images"] = [{"bufferView": 1, "mimeType": mime}] * copies
    doc["textures"] = [{"source": 0}]
    info = {"index": 0, "extensions": {"KHR_texture_transform": {"offset": [0, 0], "scale": [1, 1]}}}
    doc["materials"] = [{"extensions": {"KHR_materials_unlit": {}}, "pbrMetallicRoughness": {"baseColorTexture": info}}]
    doc["meshes"][0]["primitives"][0]["material"] = 0
    return glb(doc, TRIANGLE + blob)


def test_embedded_static_texture_structure_and_limits():
    validate_glb(textured(png(), "image/png"))
    validate_glb(textured(jpeg(), "image/jpeg"))
    invalid(textured(png(), "image/jpeg"))
    invalid(textured(b"<svg/>", "image/svg+xml"))
    invalid(textured(jpeg()[:-4], "image/jpeg"))
    invalid(textured(png()[:-1] + b"x", "image/png"))
    invalid(textured(jpeg(4097), "image/jpeg"))
    invalid(textured(png(4097), "image/png"))
    invalid(textured(png(3000, 3000), "image/png", copies=2))
