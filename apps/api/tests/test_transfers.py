"""Exercise the real API lifecycle without credentials, shares or network access."""
import asyncio
import sqlite3
import time
from unittest.mock import AsyncMock

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import providers, transfers
from app.database import connect
from app.main import app
from app.media_types import Choice, Source
from app.transfer_types import Account, Outcome, Share

START = "/api/cinema/transfers/start"
STATUS = "/api/cinema/transfers/status"
HEADERS = {"X-Cinema-Action": "transfer", "Origin": "http://testserver"}
FILM = {"title": "本地测试", "kind": "movie", "tmdb_id": 42, "external_only": True}
LINK = "https://115.com/s/fixture115?password=q1x3"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    db = tmp_path / "qa.sqlite3"
    monkeypatch.setenv("SMART_HOME_DB", str(db))
    monkeypatch.delenv("CINEMA_DAV_URL", raising=False)
    for name, dest in [("PAN115", "14"), ("QUARK", "0"), ("BAIDU", "/影视/")]:
        monkeypatch.setenv(name + "_PROFILE", "qa")
        monkeypatch.setenv(name + "_COOKIE", "BDUSS=test-only-" + name)
        monkeypatch.setenv(name + ("_FOLDER_PATH" if name == "BAIDU" else "_FOLDER_ID"), dest)
    choices = [
        (LINK, "115 网盘", ""),
        ("https://pan.quark.cn/s/fixturequark?pwd=Ab12", "夸克网盘", ""),
        ("https://pan.baidu.com/s/1baidu-test?pwd=old1", "百度网盘", "bD12"),
        ("https://alipan.com/s/manual", "阿里云盘", ""),
    ]

    async def search(_film):
        return Source(status="found", items=[
            Choice(label="本地测试", url=url, provider=name, code=code) for url, name, code in choices
        ])

    monkeypatch.setattr(providers, "search_drives", search)
    monkeypatch.setattr(providers, "search_online", AsyncMock(return_value=Source(status="empty")))
    drivers = {}
    for drive, driver in transfers.DRIVERS.items():
        drivers[drive] = AsyncMock(return_value=Outcome("saved"))
        monkeypatch.setattr(driver, "transfer", drivers[drive])
    return db, choices, drivers


def results(client):
    result = client.post("/api/cinema/resolve", json=FILM)
    assert result.status_code == 200
    assert "test-only" not in result.text
    return result.json()["drives"]["items"]


def select(client, index=0):
    return {"ticket": results(client)[index]["transfer"]["ticket"]}


def wait_for_receipt(client, ticket):
    for _ in range(100):
        response = client.post(STATUS, headers=HEADERS, json=ticket)
        assert response.status_code == 200
        if response.json()["status"] != "running":
            return response.json()
        time.sleep(0.02)
    pytest.fail("no receipt")


def test_accounts_and_tickets_are_isolated(setup):
    db, _, drivers = setup
    with TestClient(app) as client:
        choices = results(client)
        assert [choice["code"] for choice in choices] == ["q1x3", "Ab12", "bD12", ""]
        assert "transfer" not in choices[3]
        assert {i["transfer"]["destination"] for i in choices[:3]} == {"文件夹 ID 14", "根目录", "/影视"}
        assert not any(fn.called for fn in drivers.values())
        expected = [
            ("115", Share("fixture115", "q1x3"), Account("BDUSS=test-only-PAN115", "14")),
            ("quark", Share("fixturequark", "Ab12"), Account("BDUSS=test-only-QUARK", "0")),
            ("baidu", Share("1baidu-test", "bD12"), Account("BDUSS=test-only-BAIDU", "/影视")),
        ]
        for i, (drive, share, account) in enumerate(expected):
            ticket = {"ticket": choices[i]["transfer"]["ticket"]}
            start = client.post(START, json=ticket, headers=HEADERS)
            assert start.json()["status"] == "running"
            assert "no-store" in start.headers["cache-control"]
            assert wait_for_receipt(client, ticket)["status"] == "saved"
            drivers[drive].assert_awaited_once()
            http, selected, used = drivers[drive].await_args.args
            assert (share, account) == (selected, used)
            assert http.is_closed and not http.follow_redirects and not http.trust_env
        assert len({id(fn.await_args.args[0]) for fn in drivers.values()}) == 3
    content = db.read_bytes()
    for secret in (b"test-only", b"fixture115", b"q1x3", b"pan.baidu.com", b"fixturequark"):
        assert secret not in content


def test_manual_fallback_for_incomplete_config_or_invalid_share(setup, monkeypatch):
    _, choices, drivers = setup
    choices.extend([("https://fake.test/s/abc", "115 网盘", ""),
                    ("https://115.com/s/test", "夸克网盘", ""),
                    ("https://115.com/s/test?password=red%0Aapple", "115 网盘", "")])
    monkeypatch.delenv("QUARK_COOKIE")
    monkeypatch.setenv("BAIDU_FOLDER_PATH", "/abc/../")
    with TestClient(app) as client:
        rows = results(client)
        assert all("transfer" not in row for row in rows[1:])
        assert rows[1]["url"] == choices[1][0]
    monkeypatch.delenv("PAN115_FOLDER_ID")
    with TestClient(app) as client:
        assert all("transfer" not in row for row in results(client))
        assert not any(fn.called for fn in drivers.values())


def test_only_server_issued_ticket_from_same_origin_can_start(setup, monkeypatch):
    with TestClient(app) as client:
        ticket = select(client)
        for headers in [{}, {**HEADERS, "Sec-Fetch-Site": "cross-site"}, {**HEADERS, "Origin": "http://other.test"}]:
            assert client.post(START, json=ticket, headers=headers).status_code == 403
        for change in [{"url": LINK}, {"destination": "0"}, {"ticket": "x"}, {"retry": "true"}]:
            assert client.post(START, json={**ticket, **change}, headers=HEADERS).status_code == 422
        assert client.post(START, json={"ticket": "x" * 32}, headers=HEADERS).status_code == 410
        now = transfers.monotonic()
        monkeypatch.setattr(transfers, "monotonic", lambda: now + transfers.OFFER_SECONDS + 1)
        assert client.post(START, json=ticket, headers=HEADERS).status_code == 410
        assert not any(fn.called for fn in setup[2].values())


@pytest.mark.parametrize("answer", ["submitted", "saved", "unknown", "timeout"])
def test_aliases_duplicate_requests_and_restart_do_not_repeat_writes(setup, answer, monkeypatch):
    _, choices, drivers = setup
    driver = drivers["115"]

    async def slow(*_):
        await asyncio.sleep(0.12)
        if answer == "timeout":
            raise httpx2.ReadTimeout("private detail")
        return Outcome(answer)

    driver.side_effect = slow
    expected = "unknown" if answer == "timeout" else answer
    with TestClient(app) as client:
        first = select(client)
        choices[0] = ("https://115cdn.com/s/fixture115?tracking=x", "115 网盘", "q1x3")
        second = select(client)
        assert first != second
        for ticket in (first, first, second):
            assert client.post(START, headers=HEADERS, json=ticket).json()["status"] == "running"
        receipt = wait_for_receipt(client, second)
        assert receipt["status"] == expected and "private detail" not in str(receipt)
        assert client.post(START, json={**second, "retry": True}, headers=HEADERS).json() == receipt
    monkeypatch.setenv("PAN115_COOKIE", "sample=renewed")
    with TestClient(app) as client:
        assert results(client)[0]["transfer"]["status"] == expected
        assert client.post(START, headers=HEADERS, json=select(client)).json() == receipt
        driver.assert_awaited_once()
    monkeypatch.setenv("PAN115_PROFILE", "second-account")
    with TestClient(app) as client:
        assert results(client)[0]["transfer"]["status"] == "ready"


def test_only_explicit_retry_after_definite_rejection(setup):
    driver = setup[2]["115"]
    driver.side_effect = [Outcome("failed", "code"), Outcome("saved")]
    with TestClient(app) as client:
        ticket = select(client)
        client.post(START, json=ticket, headers=HEADERS)
        assert wait_for_receipt(client, ticket) == {"status": "failed", "reason": "code"}
        assert client.post(START, json=ticket, headers=HEADERS).json()["status"] == "failed"
        client.post(START, json={**ticket, "retry": True}, headers=HEADERS)
        assert wait_for_receipt(client, ticket)["status"] == "saved"
        assert driver.await_count == 2


def test_interrupted_job_does_not_restart_automatically(setup):
    db, _, drivers = setup
    with TestClient(app) as client:
        key = app.state.transfers.offers[select(client)["ticket"]].fingerprint
        with connect(db) as conn:
            conn.execute("INSERT INTO cinema_transfers VALUES (?, 'running', 'other', 1)", (key,))
    with TestClient(app) as client:
        assert results(client)[0]["transfer"]["status"] == "unknown"
        assert client.post(START, json=select(client), headers=HEADERS).json()["status"] == "unknown"
        drivers["115"].assert_not_called()


def test_receipt_write_error_never_replays_remote_save(setup, monkeypatch):
    with TestClient(app) as client:
        ticket = select(client)
        def locked(*args):
            raise sqlite3.OperationalError("db locked")
        monkeypatch.setattr(app.state.transfers, "_receipt", locked)
        client.post(START, json=ticket, headers=HEADERS)
        assert wait_for_receipt(client, ticket)["status"] == "unknown"
        assert client.post(START, json=select(client), headers=HEADERS).json()["status"] == "unknown"
        setup[2]["115"].assert_awaited_once()


def test_different_shares_on_one_drive_cannot_race_name_checks(setup):
    _, choices, drivers = setup
    async def waiting(*_):
        await asyncio.sleep(0.2)
        return Outcome("saved")
    drivers["115"].side_effect = waiting
    choices.append(("https://115.com/s/another", "115 网盘", "abc3"))
    with TestClient(app) as client:
        ticket, second = select(client), select(client, 4)
        client.post(START, headers=HEADERS, json=ticket)
        assert client.post(START, headers=HEADERS, json=second).status_code == 429
        assert wait_for_receipt(client, ticket)["status"] == "saved"
        drivers["115"].assert_awaited_once()
