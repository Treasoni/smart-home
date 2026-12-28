from base64 import b64encode
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import lan
from app.fnos_main import app
from test_fnos_main import home

PATH = "/internal/cinema-access"
PASSWORD = "sample:A&9!? "


def basic(value):
    return "Basic " + b64encode(value.encode()).decode()


@pytest.fixture
def client(home):
    with TestClient(app) as client:
        app.state.setup.values["FNOS_PASSWORD"] = PASSWORD
        yield client


@pytest.mark.parametrize("password", [None, "", "a" * 11, " " * 12, "非ASCII-test-password", "12345678901\n"])
def test_missing_or_invalid_password_denies_access_without_challenge(client, monkeypatch, password):
    if password is None:
        monkeypatch.delitem(app.state.setup.values, "FNOS_PASSWORD")
    else:
        monkeypatch.setitem(app.state.setup.values, "FNOS_PASSWORD", password)
    for value in ("", "Basic invalid", basic("cinema:" + (password or ""))):
        response = client.get(PATH, headers={"Authorization": value})
        assert response.status_code == 403 and not response.content
        assert "www-authenticate" not in response.headers
        assert "no-store" in response.headers["cache-control"]


@pytest.mark.parametrize("value", [
    None, "Bearer token", "Basic !", basic("invalid"), basic("cinema:短密码"),
    basic("cinema:wrong"), basic("Cinema:" + PASSWORD), basic("cinema:" + PASSWORD.strip()),
])
def test_basic_challenge_never_echoes_credentials(client, value):
    response = client.get(PATH, headers={"Authorization": value} if value else {})
    assert response.status_code == 401 and not response.content
    assert response.headers["www-authenticate"] == 'Basic realm="Smart Home Cinema"'
    assert "no-store" in response.headers["cache-control"]
    assert PASSWORD not in str(response.headers)


def test_authentication_uses_both_digest_checks_and_exact_minimum_length(client, monkeypatch):
    compare = Mock(wraps=lan.secrets.compare_digest)
    monkeypatch.setattr(lan.secrets, "compare_digest", compare)
    monkeypatch.setitem(app.state.setup.values, "FNOS_PASSWORD", "123456789012")
    for user, status in [("someone", 401), ("cinema", 204)]:
        compare.reset_mock()
        response = client.get(PATH, headers={"Authorization": basic(user + ":123456789012")})
        assert response.status_code == status and not response.content
        assert compare.call_count == 2
    assert "no-store" in response.headers["cache-control"]
    assert "www-authenticate" not in response.headers
    assert client.get("/openapi.json").status_code == 404


def test_credentials_only_accepted_once_and_only_from_authorization(client):
    valid = basic("cinema:" + PASSWORD)
    assert client.get(PATH, headers={"Authorization": valid}).status_code == 204
    assert client.get(PATH, headers=[("Authorization", valid), ("Authorization", valid)]).status_code == 401
    assert client.get(PATH, headers={"Proxy-Authorization": valid}).status_code == 401
    assert client.post(PATH, headers={"Authorization": valid}).status_code == 405
