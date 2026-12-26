"""Synthetic images and per-test SQLite databases only."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from urllib.parse import quote
from uuid import UUID, uuid4

from PIL import Image, PngImagePlugin

from app import textures
from app.database import connect

TEXTURES = "/api/textures"
PLAN = "/api/floor-plan"


def image(fmt="PNG", size=(64, 32), color="red", **options):
    output = BytesIO()
    mode = "RGB" if fmt == "JPEG" else "RGBA"
    Image.new(mode, size, color).save(output, fmt, **options)
    return output.getvalue()


def upload(client, data, name="浅色 A", mime="image/png", **headers):
    return client.post(TEXTURES, content=data, headers={
        "x-texture-name": quote(name, safe=""), "content-type": mime, **headers,
    })


def room(client, name="客厅", x=0):
    room_id = client.post("/api/rooms", json={"name": name}).json()["id"]
    return {"room_id": room_id, "x": x, "y": 0, "width": 400, "depth": 300, "height": 280,
            "openings": [], "items": []}


def test_import_normalizes_dimensions_alpha_and_metadata_and_persists(browser, owner):
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Comment", "synthetic-marker")
    picture = image(size=(3072, 768), color=(66, 77, 88, 120), pnginfo=metadata)
    assert b"synthetic-marker" in picture
    with browser() as client:
        client.post("/api/auth/setup", json=owner).raise_for_status()
        assert client.get(TEXTURES).json() == []
        result = upload(client, picture, " 浅色 A ")
        assert result.status_code == 201
        row = result.json()
        assert UUID(row["id"]).version == 4
        path = TEXTURES + "/" + row["id"]
        for fragment, size in (("/thumbnail", (256, 64)), ("/file", (2048, 512))):
            response = client.get(path + fragment)
            assert response.headers["content-type"] == "image/webp"
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert b"synthetic-marker" not in response.content
            with Image.open(BytesIO(response.content)) as decoded:
                assert decoded.size == size and decoded.getpixel((0, 0))[3] == 120
        assert row == {"id": row["id"], "name": "浅色 A", "width": 2048, "height": 512,
                       "size": len(response.content), "uses": 0}
        assert upload(client, picture, "其他").status_code == 409
        assert upload(client, image(size=(3072, 768), color=(66, 77, 88, 120)), "去掉元数据").status_code == 409
        assert upload(client, response.content, "重新上传", "image/webp").status_code == 409
        assert upload(client, image(), "浅色 ａ").status_code == 409
        second = upload(client, image("WEBP"), "木纹 50%", "image/webp").json()
        assert second["name"] == "木纹 50%"
        assert client.patch(path, json={"name": second["name"]}).status_code == 409
        updated = client.patch(path, json={"name": "灰色"}).json()
        assert updated == {**row, "name": "灰色"}
    with browser() as client:
        client.post("/api/auth/login", json=owner).raise_for_status()
        assert client.get(TEXTURES).json() == [second, updated]
        assert client.get(path + "/file").content == response.content
        assert client.delete(path).status_code == 204
        for part in ("file", "thumbnail"):
            assert client.get(path + "/" + part).status_code == 404
        assert client.delete(path).status_code == 404
        assert client.patch(path, json={"name": "新名称"}).status_code == 404
        assert client.get(TEXTURES).json() == [second]


def test_orientation_is_applied_before_removing_exif(client):
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = "synthetic-marker"
    data = image("JPEG", exif=exif)
    result = upload(client, data, "样图", "image/jpeg").json()
    assert (result["width"], result["height"]) == (32, 64)
    for part in ("file", "thumbnail"):
        normalized = client.get(f"{TEXTURES}/{result['id']}/{part}").content
        assert b"synthetic-marker" not in normalized
        with Image.open(BytesIO(normalized)) as decoded:
            assert decoded.size == (32, 64) and not decoded.getexif()


def test_invalid_files_metadata_and_formats_do_not_persist(client):
    data = image()
    assert client.post(TEXTURES, content=data).status_code == 422
    for raw in ("%FF", "%GG", "bad%00name", "%20", "a" * 41):
        assert upload(client, data, **{"x-texture-name": raw}).status_code == 422
    assert upload(client, data, mime="image/gif").status_code == 415
    assert upload(client, data, mime="image/jpeg").status_code == 422
    assert upload(client, image("WEBP", size=(4097, 1), lossless=True), mime="image/webp").status_code == 422
    assert upload(client, image("WEBP", size=(4097, 1), color=(0, 1, 2, 3)), mime="image/webp").status_code == 422
    for fmt in ("PNG", "WEBP", "JPEG"):
        mime = "image/" + fmt.lower()
        for body in (b"", b"invalid", image(fmt)[:28], image(fmt, size=(1, 4097))):
            assert upload(client, body, mime=mime).status_code == 422
        if fmt != "JPEG":
            animated = image(fmt, save_all=True, append_images=[Image.new("RGBA", (64, 32), "blue")], duration=100)
            assert upload(client, animated, mime=mime).status_code == 422
    assert client.get(TEXTURES).json() == []
    row = upload(client, image(size=(4096, 1))).json()
    assert row["width"] == 2048 and row["height"] == 1
    for fields in ({}, {"name": " "}, {"name": None}, {"name": "x", "width": 2}):
        assert client.patch(TEXTURES + "/" + row["id"], json=fields).status_code == 422
    assert client.get(TEXTURES).json() == [row]


def test_upload_stream_and_count_and_storage_quotas(client, monkeypatch):
    assert (textures.MAX_TEXTURE_BYTES, textures.MAX_TEXTURES, textures.MAX_LIBRARY_BYTES) == (8 << 20, 64, 100 << 20)
    data = image()
    monkeypatch.setattr(textures, "MAX_TEXTURE_BYTES", len(data))
    assert upload(client, data + b"x").status_code == 413
    assert upload(client, iter((data, b"x"))).status_code == 413
    row = upload(client, iter((data[:10], data[10:]))).json()
    monkeypatch.setattr(textures, "MAX_TEXTURE_BYTES", 8 << 20)
    monkeypatch.setattr(textures, "MAX_LIBRARY_BYTES", row["size"])
    second = image(color="blue")
    assert upload(client, second, "蓝").status_code == 409
    monkeypatch.setattr(textures, "MAX_LIBRARY_BYTES", 100 << 20)
    monkeypatch.setattr(textures, "MAX_TEXTURES", 1)
    assert upload(client, second, "蓝").status_code == 409
    assert client.delete(TEXTURES + "/" + row["id"]).status_code == 204
    assert upload(client, second, "蓝").status_code == 201


def test_only_admin_and_recheck_after_decoding(client, browser, database, monkeypatch):
    account = {"username": "成员", "password": secrets.token_urlsafe(16)}
    client.post("/api/users", json=account).raise_for_status()
    row = upload(client, image()).json()
    path = TEXTURES + "/" + row["id"]
    guest = browser()
    for status in (401, 403):
        if status == 403:
            guest.post("/api/auth/login", json=account).raise_for_status()
        for response in (guest.get(TEXTURES), guest.get(path + "/file"), guest.get(path + "/thumbnail"),
                         guest.post(TEXTURES, content=b"invalid"), guest.patch(path, json={"name": "新"}),
                         guest.delete(path)):
            assert response.status_code == status and row["name"] not in response.text
    normalize = textures._normalize

    def revoke(*args):
        result = normalize(*args)
        with connect(database) as db:
            db.execute("DELETE FROM sessions")
        return result

    monkeypatch.setattr(textures, "_normalize", revoke)
    assert upload(client, image(color="blue"), "蓝").status_code == 401
    with connect(database) as db:
        assert db.execute("SELECT count(*) FROM surface_textures").fetchone()[0] == 1


def test_legacy_layout_round_trip_and_texture_lifecycle_across_rooms(browser, owner, database):
    with browser() as client:
        client.post("/api/auth/setup", json=owner).raise_for_status()
        living = room(client)
        study = {**room(client, "书房", 400),
                 "vertices": [{"x": 0, "y": 0}, {"x": 400, "y": 0}, {"x": 300, "y": 300}, {"x": 0, "y": 300}]}
        old = client.put(PLAN, json={"revision": 0, "rooms": [living, study]}).json()
        assert old == {"revision": 1, "rooms": [living, study]}
    # Reproduce a pre-texture schema in this test's temporary database.
    with connect(database) as db:
        db.execute("DROP TABLE floor_texture_refs")
        db.execute("DROP TABLE surface_textures")
    with browser() as client:
        client.post("/api/auth/login", json=owner).raise_for_status()
        assert client.get(PLAN).json() == old
        row = upload(client, image()).json()
        path = TEXTURES + "/" + row["id"]
        finish = {"material": "texture", "texture_id": row["id"], "color": "#eEfF80", "rotation": 270, "scale": 600}
        first = {**living, "surfaces": {
            "walls": {"material": "paint", "color": "#ffffef"}, "floor": finish, "ceiling": {"material": "concrete"},
            "overrides": [{"wall": "west", "finish": finish}, {"wall": "north", "finish": {"material": "brick"}}],
        }}
        other = {**study, "surfaces": {
            "walls": finish, "ceiling": {"material": "marble", "rotation": 0},
            "floor": {"material": "oak", "scale": 10, "rotation": 90},
            "overrides": [{"wall": 1, "finish": {"material": "tile", "rotation": 180}},
                          {"wall": 0, "finish": finish}],
        }}
        saved = client.put(PLAN, json={"revision": 1, "rooms": [first, other]}).json()
        assert saved == {"revision": 2, "rooms": [first, other]}
        assert client.get(TEXTURES).json() == [{**row, "uses": 4}]
        assert client.put(PLAN, json=old).status_code == 409
    with browser() as client:
        client.post("/api/auth/login", json=owner).raise_for_status()
        assert client.get(PLAN).json() == saved
        row = {**row, "name": "改名"}
        assert client.patch(path, json={"name": row["name"]}).json() == {**row, "uses": 4}
        assert client.get(PLAN).json() == saved
        assert client.delete(path).status_code == 409
        client.delete("/api/rooms/" + study["room_id"]).raise_for_status()
        assert client.get(TEXTURES).json() == [{**row, "uses": 2}]
        assert client.delete(path).status_code == 409
        assert client.put(PLAN, json={"revision": 3, "rooms": [living]}).json() == {"revision": 4, "rooms": [living]}
        assert client.get(TEXTURES).json() == [{**row, "uses": 0}]
        assert client.delete(path).status_code == 204
        assert client.put(PLAN, json={"revision": 4, "rooms": [first]}).status_code == 409


def test_texture_placement_is_independent_per_surface_and_resets_without_changing_asset(client):
    row = upload(client, image()).json()
    texture = {"material": "texture", "texture_id": row["id"], "color": "#ccbbaa"}
    layout = room(client)
    surfaces = {
        "floor": {**texture, "scale": 600, "tile_height": 10, "rotation": 359, "tiling": "mirror",
                  "offset_x": -1000, "offset_y": 1000},
        "walls": {"material": "brick", "tiling": "mirror-x", "offset_x": 0},
        "overrides": [{"wall": "east", "finish": {**texture, "tiling": "mirror-y", "rotation": 45,
                                                  "offset_x": 1000, "offset_y": -1000}}],
        "ceiling": {"material": "oak", "tiling": "repeat", "scale": 10, "tile_height": 600, "rotation": 1},
    }
    for revision, floor in enumerate([surfaces["floor"], texture]):
        rooms = [{**layout, "surfaces": {**surfaces, "floor": floor}}]
        saved = client.put(PLAN, json={"revision": revision, "rooms": rooms})
        assert saved.json() == {"revision": revision + 1, "rooms": rooms}
        assert client.get(PLAN).json() == saved.json()
        assert client.get(TEXTURES).json() == [{**row, "uses": 2}]


def test_invalid_surfaces_and_nonexistent_texture_do_not_change_saved_plan(client):
    row = upload(client, image()).json()
    finish = {"material": "texture", "texture_id": row["id"]}
    layout = room(client)
    saved = client.put(PLAN, json={"revision": 0, "rooms": [{**layout, "surfaces": {"ceiling": finish}}]}).json()

    def save(surfaces, **changes):
        candidate = {**layout, **changes, "surfaces": surfaces}
        return client.put(PLAN, json={"revision": 1, "rooms": [candidate]}).status_code

    for bad in (None, {}, {"overrides": []}, {"floor": None}, {"walls": None}, {"skirting": finish},
                {"overrides": None}, {"ceiling": {"material": "texture"}}, {"floor": {"material": "glass"}},
                {"walls": {**finish, "material": "tile"}}, {"floor": {"material": "paint", "texture_id": None}}):
        assert save(bad) == 422
    for bad in ({"color": "#abc"}, {"color": "#00000000"}, {"color": None}, {"texture_id": None},
                {"texture_id": "not-a-uuid"}, {"url": "external"}, {"scale": 9}, {"scale": 601}, {"scale": 10.5},
                {"tile_height": 9}, {"tile_height": 601}, {"tile_height": "24"}, {"tile_height": None},
                {"rotation": 360}, {"rotation": -1}, {"rotation": 45.5}, {"rotation": False}, {"rotation": 0.0},
                {"rotation": None}, {"scale": None}, {"tiling": "stretch"}, {"tiling": 1}, {"tiling": None}):
        assert save({"floor": {**finish, **bad}}) == 422
    for key in ("offset_x", "offset_y"):
        for value in (-1001, 1001, 0.5, False, "10", None):
            assert save({"overrides": [{"wall": "west", "finish": {**finish, key: value}}]}) == 422
    for walls in (["west", "west"], [0], ["east", "other"], ["north"] * 33):
        assert save({"overrides": [{"wall": w, "finish": finish} for w in walls]}) == 422
    vertices = [{"x": 0, "y": 0}, {"x": 400, "y": 0}, {"x": 400, "y": 300}]
    for walls in ([0, 0], [3], [-1], ["west"], [0.0], [False]):
        assert save({"overrides": [{"wall": w, "finish": finish} for w in walls]}, vertices=vertices) == 422
    assert save({"walls": {**finish, "texture_id": str(uuid4())}}) == 409
    assert client.get(PLAN).json() == saved
    assert client.get(TEXTURES).json() == [{**row, "uses": 1}]


def test_duplicate_import_and_concurrent_delete_vs_save_are_atomic(client, browser, owner):
    other = browser()
    other.post("/api/auth/login", json=owner).raise_for_status()
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(upload, client, image())
        second = pool.submit(upload, other, image(), "不同名字")
        assert sorted([first.result().status_code, second.result().status_code]) == [201, 409]
        row, = client.get(TEXTURES).json()
        finish = {"material": "texture", "texture_id": row["id"]}
        layout = {**room(client), "surfaces": {"walls": finish}}
        save = pool.submit(client.put, PLAN, json={"revision": 0, "rooms": [layout]})
        delete = pool.submit(other.delete, TEXTURES + "/" + row["id"])
        outcome = save.result().status_code, delete.result().status_code
    if outcome == (200, 409):
        assert client.get(TEXTURES).json() == [{**row, "uses": 1}]
        assert client.get(PLAN).json() == {"revision": 1, "rooms": [layout]}
    else:
        assert outcome == (409, 204)
        assert client.get(TEXTURES).json() == [] and client.get(PLAN).json() == {"revision": 0, "rooms": []}
