import secrets

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "data" / "test.sqlite3"
    monkeypatch.setenv("SMART_HOME_DB", str(path))
    return path


@pytest.fixture
def browser(database):
    def open_browser(base_url="http://127.0.0.1"):
        return TestClient(app, base_url=base_url, headers={"X-Smart-Home": "1"})

    return open_browser


@pytest.fixture
def owner():
    return {"username": "管理员", "password": secrets.token_urlsafe(16)}


@pytest.fixture
def client(browser, owner):
    with browser() as connection:
        assert connection.post("/api/auth/setup", json=owner).status_code == 201
        yield connection
