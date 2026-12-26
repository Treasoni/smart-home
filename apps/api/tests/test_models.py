"""Local model library and placement lifecycle, using only synthetic GLB bytes."""

import json
import secrets
import struct
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from uuid import UUID, uuid4

from app import models
from app.database import connect

MODELS = "/api/models"
PLAN = "/api/floor-plan"
DETAILS = {"name": "阅读椅 A", "category": "座椅", "width": 85, "depth": 82, "height": 90}
META = {**DETAILS, "format": "glb"}


def triangle(scale=1):
    data = struct.pack("<9f", 0, 0, 0, scale, 0, 1, 0, 1, 0)
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}], "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "buffers": [{"byteLength": len(data)}], "bufferViews": [{"buffer": 0, "byteLength": len(data)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                       "min": [0, 0, 0], "max": [scale, 1, 1]}],
    }
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(body) + len(data), len(body), b"JSON")
            + body + struct.pack("<I4s", len(data), b"BIN\x00") + data)


def upload(client, content, meta=META, **headers):
    encoded = quote(json.dumps(meta, ensure_ascii=False), safe="")
    return client.post(MODELS, content=content, headers={
        "content-type": "application/octet-stream", "x-model-meta": encoded, **headers,
    })


def test_import_list_edit_file_and_delete_after_restart(browser, owner):
    data = triangle()
    with browser() as client:
        client.post("/api/auth/setup", json=owner).raise_for_status()
        assert client.get(MODELS).json() == []
        result = upload(client, data, {**META, "name": " 阅读椅 A ", "format": "gltf"})
        assert result.status_code == 201
        model = result.json()
        assert UUID(model["id"]).version == 4
        assert model == {**DETAILS, "format": "gltf", "id": model["id"], "size": len(data), "uses": 0}
        url = MODELS + "/" + model["id"]
        assert client.get(MODELS).json() == [model]
        assert upload(client, data, {**META, "name": "不同文件名"}).status_code == 409
        assert upload(client, triangle(2), {**META, "name": "阅读椅 a"}).status_code == 409
        second = upload(client, triangle(2), {**META, "name": "木桌"}).json()
        assert client.patch(url, json={**DETAILS, "name": "木桌"}).status_code == 409
        assert client.patch(url, json=META).status_code == 422
        assert client.patch(url, json={**DETAILS, "height": 451}).status_code == 422
        update = {**DETAILS, "name": "灯具 50%", "width": 10, "height": 450, "category": "灯具"}
        updated = client.patch(url, json=update)
        assert updated.json() == {**model, **update}
    with browser() as restarted:
        restarted.post("/api/auth/login", json=owner).raise_for_status()
        assert restarted.get(MODELS).json() == [second, updated.json()]
        file = restarted.get(url + "/file")
        assert file.content == data
        assert file.headers["content-type"] == "model/gltf-binary"
        assert file.headers["cache-control"] == "no-store"
        assert file.headers["x-content-type-options"] == "nosniff"
        assert restarted.delete(url).status_code == 204
        assert restarted.get(url + "/file").status_code == 404
        assert restarted.patch(url, json=DETAILS).status_code == 404
        assert restarted.delete(url).status_code == 404
        assert restarted.get(MODELS).json() == [second]


def test_admin_only_and_revocation_during_upload(client, browser, database, monkeypatch):
    account = {"username": "家人", "password": secrets.token_urlsafe(16)}
    client.post("/api/users", json=account).raise_for_status()
    url = MODELS + "/" + upload(client, triangle()).json()["id"]
    guest = browser()
    for status in (401, 403):
        if status == 403:
            guest.post("/api/auth/login", json=account).raise_for_status()
        # Authorization precedes metadata and file checks.
        for response in (guest.get(MODELS), guest.get(url + "/file"), guest.post(MODELS, content=b"bad"),
                         guest.patch(url, json=DETAILS), guest.delete(url)):
            assert response.status_code == status
            assert DETAILS["name"] not in response.text

    validate = models.validate_glb

    def revoke_before_store(data):
        validate(data)
        with connect(database) as db:
            db.execute("DELETE FROM sessions")

    monkeypatch.setattr(models, "validate_glb", revoke_before_store)
    result = upload(client, triangle(2), {**META, "name": "撤销期间的导入"})
    assert result.status_code == 401
    with connect(database) as db:
        assert db.execute("SELECT count(*) FROM furniture_models").fetchone()[0] == 1


def test_invalid_metadata_and_invalid_model_are_not_persisted(client):
    data = triangle()
    assert client.post(MODELS, content=data).status_code == 422
    for meta in ("not-json", "%FF", "[]"):
        assert upload(client, data, **{"x-model-meta": meta}).status_code == 422
    for invalid in (
        {"name": "  "}, {"name": "椅" * 41}, {"name": "a\x00b"}, {"category": "外部"},
        {"width": 9}, {"depth": 2001}, {"height": 451}, {"width": True}, {"depth": 35.4},
        {"format": "obj"}, {"file": "other.glb"}, {"uses": 0},
    ):
        assert upload(client, data, {**META, **invalid}).status_code == 422
    assert upload(client, data, **{"content-type": "application/json"}).status_code == 415
    for invalid in (b"", b"not a GLB", data[:-1]):
        assert upload(client, invalid).status_code == 422
    assert client.get(MODELS).json() == []


def test_streamed_and_declared_file_limits_and_library_quotas(client, monkeypatch):
    data = triangle()
    assert (models.MAX_MODEL_BYTES, models.MAX_LIBRARY_BYTES, models.MAX_MODELS) == (20 << 20, 200 << 20, 100)
    # Exercise the exact boundaries with small valid models, including a streamed unknown-length body.
    monkeypatch.setattr(models, "MAX_MODEL_BYTES", len(data))
    assert upload(client, data + b"!").status_code == 413
    assert upload(client, iter([data, b"!"])).status_code == 413
    assert upload(client, iter([data[:30], data[30:]])).status_code == 201
    monkeypatch.setattr(models, "MAX_LIBRARY_BYTES", len(data) * 2)
    assert upload(client, triangle(2), {**META, "name": "第二件"}).status_code == 201
    third = {**META, "name": "第三件"}
    assert upload(client, triangle(3), third).status_code == 409
    monkeypatch.setattr(models, "MAX_LIBRARY_BYTES", len(data) * 3)
    monkeypatch.setattr(models, "MAX_MODELS", 2)
    assert upload(client, triangle(3), third).status_code == 409
    models_now = client.get(MODELS).json()
    assert len(models_now) == 2
    assert client.delete(MODELS + "/" + models_now[0]["id"]).status_code == 204
    assert upload(client, triangle(3), third).status_code == 201


def placement(room_id, model_id):
    item = {"kind": "custom", "model_id": model_id, "width": 60, "depth": 40, "height": 120,
            "x": 65, "y": 60, "rotation": 35, "binding_id": None}
    return {"room_id": room_id, "x": 0, "y": 0, "width": 400, "depth": 300, "height": 280,
            "items": [item], "openings": []}


def test_saved_placements_count_prevent_delete_and_do_not_resize_on_edit(client):
    model = upload(client, triangle()).json()
    url = MODELS + "/" + model["id"]
    room_id = client.post("/api/rooms", json={"name": "房间"}).json()["id"]
    room = placement(room_id, model["id"])
    room["items"].append({**room["items"][0], "x": 200, "material": "leather", "color": "#C8b452"})
    saved = client.put(PLAN, json={"revision": 0, "rooms": [room]}).json()
    assert saved == {"revision": 1, "rooms": [room]}
    assert client.get(MODELS).json() == [{**model, "uses": 2}]
    updated = client.patch(url, json={**DETAILS, "width": 2000, "height": 450}).json()
    assert updated["uses"] == 2 and updated["width"] == 2000
    assert client.delete(url).status_code == 409
    assert client.get(PLAN).json() == saved
    assert client.put(PLAN, json=saved).json() == {**saved, "revision": 2}
    client.delete("/api/rooms/" + room_id).raise_for_status()
    assert client.get(MODELS).json() == [{**updated, "uses": 0}]
    assert client.delete(url).status_code == 204


def test_custom_model_requires_valid_reference_explicit_dimensions_and_no_binding(client, database):
    model = upload(client, triangle(), {**META, "category": "灯具"}).json()
    room_id = client.post("/api/rooms", json={"name": "客厅"}).json()["id"]
    with connect(database) as db:
        db.execute("""INSERT INTO room_bindings (id, kind, target_id, name, room_id)
                      VALUES ('lamp', 'entity', 'lamp', '灯', ?)""", (room_id,))
    room = placement(room_id, model["id"])
    item = room["items"][0]
    for invalid in (
        *({key: value for key, value in item.items() if key != missing}
          for missing in ("model_id", "width", "depth", "height")),
        {**item, "model_id": None}, {**item, "model_id": "invalid"}, {**item, "binding_id": "lamp"},
        {**item, "kind": "chair"}, {**item, "kind": "lamp", "model_id": None}, {**item, "height": 281},
        {**item, "x": 33}, {**item, "material": "unknown"}, {**item, "color": "#fff"},
    ):
        candidate = {**room, "items": [invalid]}
        assert client.put(PLAN, json={"revision": 0, "rooms": [candidate]}).status_code == 422, invalid
    missing = {**room, "items": [{**item, "model_id": str(uuid4())}]}
    assert client.put(PLAN, json={"revision": 0, "rooms": [missing]}).status_code == 409
    assert client.get(PLAN).json() == {"revision": 0, "rooms": []}
    assert client.delete(MODELS + "/" + model["id"]).status_code == 204
    assert client.put(PLAN, json={"revision": 0, "rooms": [room]}).status_code == 409


def test_concurrent_duplicate_import_and_placement_vs_delete(client, browser, owner):
    other = browser()
    other.post("/api/auth/login", json=owner).raise_for_status()
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(upload, client, triangle())
        second = pool.submit(upload, other, triangle(), {**META, "name": "测试"})
        assert sorted([first.result().status_code, second.result().status_code]) == [201, 409]
        model, = client.get(MODELS).json()
        room_id = client.post("/api/rooms", json={"name": "客厅"}).json()["id"]
        plan = {"revision": 0, "rooms": [placement(room_id, model["id"])]}
        save = pool.submit(client.put, PLAN, json=plan)
        delete = pool.submit(other.delete, MODELS + "/" + model["id"])
        result = save.result().status_code, delete.result().status_code
    if result == (200, 409):
        assert client.get(MODELS).json() == [{**model, "uses": 1}]
        assert client.get(PLAN).json()["rooms"] == plan["rooms"]
    else:
        assert result == (409, 204)
        assert client.get(MODELS).json() == [] and client.get(PLAN).json()["rooms"] == []
