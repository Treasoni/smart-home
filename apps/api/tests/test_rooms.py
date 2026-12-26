from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.main import app

ROOMS = "/api/rooms"
LIVING = {"name": "客厅", "kind": "living", "area": 28.5}


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "data" / "test.sqlite3"
    monkeypatch.setenv("SMART_HOME_DB", str(path))
    return path


@pytest.fixture
def client(database):
    with TestClient(app) as connection:
        yield connection


def test_crud_and_persistence(database):
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        assert client.get(ROOMS).json() == []
        response = client.post(ROOMS, json={**LIVING, "name": "  客厅  "})
        assert response.status_code == 201
        living = response.json()
        room_id = living["id"]
        assert UUID(room_id).version == 4
        assert living == {**LIVING, "id": room_id}
        study = client.post(ROOMS, json={"name": "书房"}).json()
        assert study["kind"] == "other"
        assert study["area"] is None
        assert client.get(ROOMS).json() == [living, study]
        assert client.get(f"{ROOMS}/{room_id}").json() == living

        updated = {"name": "起居室", "kind": "living", "area": 30}
        saved = client.put(f"{ROOMS}/{room_id}", json=updated).json()
        assert saved == {**updated, "id": room_id}
        assert client.get(ROOMS).json() == [saved, study]
        deleted = client.delete(f"{ROOMS}/{study['id']}")
        assert deleted.status_code == 204
        assert deleted.content == b""

    with TestClient(app) as restarted:
        assert restarted.get(ROOMS).json() == [saved]
        assert restarted.get(f"{ROOMS}/{study['id']}").status_code == 404


@pytest.mark.parametrize("invalid", [
    {}, {"name": " \t "}, {"name": "a" * 41}, {"name": 5},
    {"name": "卧室", "kind": "invalid"}, {"name": "卧室", "id": "specified"},
    *({"name": "卧室", "area": area} for area in (0, -1, 9999.1, 10.02, "20", True)),
])
def test_invalid_room_does_not_mutate_data(client, invalid):
    saved = client.post(ROOMS, json=LIVING).json()
    for response in (
        client.post(ROOMS, json=invalid),
        client.put(f"{ROOMS}/{saved['id']}", json=invalid),
    ):
        assert response.status_code == 422
        assert isinstance(response.json()["detail"], str)
    assert client.get(ROOMS).json() == [saved]


def test_conflict_rolls_back_and_missing_rooms_return_404(client):
    living = client.post(ROOMS, json=LIVING).json()
    study = client.post(ROOMS, json={"name": "书房"}).json()
    duplicate = client.post(ROOMS, json={"name": " 客厅 "})
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "房间名称已存在"}
    assert client.put(f"{ROOMS}/{study['id']}", json=LIVING).status_code == 409
    missing = f"{ROOMS}/unknown"
    assert client.get(missing).status_code == 404
    assert client.put(missing, json=LIVING).status_code == 404
    assert client.delete(missing).status_code == 404
    assert client.get(ROOMS).json() == [living, study]


def test_storage_failure_reports_unavailable_without_exposing_paths(client, database):
    database.rename(database.with_suffix(".backup"))
    database.mkdir()
    for response in (client.get("/api/health"), client.post(ROOMS, json=LIVING)):
        assert response.status_code == 503
        assert response.json() == {"detail": "数据库暂时不可用，请稍后重试"}
