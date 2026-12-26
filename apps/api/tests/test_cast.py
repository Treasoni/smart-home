from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cast
from app.media_types import Choice

BASE = "/api/cinema/cast/"
HEADERS = {"X-Cinema-Action": "cast", "Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}
IDLE = {"phase": "idle", "label": "", "title": "", "duration": 0, "position": 0}
MEDIA = "https://stream.test/movie.m3u8?fixture=private"
LOCAL = "/api/cinema/play/fake-source"
LOAD = {"action": "load", "title": "测试片", "label": "正片", "url": MEDIA, "position": 2.5}


@pytest.fixture
def clock(monkeypatch):
    now = Mock(return_value=1000.0)
    monkeypatch.setattr(cast, "monotonic", now)
    return now


@pytest.fixture
def client(clock):
    app = FastAPI()
    app.include_router(cast.router)
    app.state.casting = cast.Casting()
    app.state.jellyfin = Mock()
    app.state.jellyfin.can_cast.side_effect = lambda url: url == LOCAL
    with TestClient(app) as client:
        yield client


def post(client, route, data, status=200):
    response = client.post(BASE + route, json=data, headers=HEADERS)
    assert response.status_code == status, response.text
    assert "no-store" in response.headers["cache-control"]
    if status != 200:
        assert all(secret not in response.text for secret in [MEDIA, LOCAL, data.get("token", "private")])
    return response.json()


def pair(client):
    opened = post(client, "open", {})
    phone = post(client, "join", {"code": opened["code"]})
    assert phone.keys() == {"token"} and phone["token"] != opened["token"]
    return {"token": opened["token"]}, phone


def poll(client, tv, ack=0, state=IDLE, status=200):
    return post(client, "sync", {**tv, "ack": ack, "state": state}, status)


def test_fresh_code_allows_one_controller_and_cannot_be_recycled(client, monkeypatch):
    monkeypatch.setattr(cast.secrets, "randbelow", Mock(side_effect=[7, 7, 100]))
    opened = post(client, "open", {})
    assert opened.keys() == {"token", "code", "expires_in"}
    tv = {"token": opened["token"]}
    assert opened["code"] == "000007" and opened["expires_in"] == 300
    assert poll(client, tv) == {"paired": False, "commands": [], "expires_in": 300}
    phone = post(client, "join", {"code": "000007"})
    post(client, "join", {"code": "000007"}, 404)
    assert poll(client, tv) == {"paired": True, "commands": [], "expires_in": cast.SESSION_SECONDS}
    assert post(client, "state", phone) == {**IDLE, "online": True}
    assert post(client, "close", phone) == {"ok": True}
    assert post(client, "open", {})["code"] == "000100"


def test_simultaneous_join_is_atomic(client):
    code = post(client, "open", {})["code"]

    def join(_):
        return client.post(BASE + "join", json={"code": code}, headers=HEADERS).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(join, range(4))) == [200, 404, 404, 404]


@pytest.mark.parametrize("actor", ["phone", "tv"])
def test_roles_closure_and_session_isolation(client, actor):
    tv, phone = pair(client)
    second_tv, second_phone = pair(client)
    poll(client, phone, status=410)
    post(client, "state", tv, 410)
    post(client, "command", {**tv, "action": "stop"}, 410)
    post(client, "command", {**phone, "action": "pause"})
    assert not poll(client, second_tv)["commands"]
    assert post(client, "close", phone if actor == "phone" else tv) == {"ok": True}
    poll(client, tv, status=410)
    post(client, "state", phone, 410)
    post(client, "close", phone, 410)
    post(client, "command", {**phone, "action": "play"}, 410)
    assert post(client, "state", second_phone)["online"]
    assert not poll(client, second_tv)["commands"]


def test_command_delivery_partial_ack_retries_and_no_state_rollback(client):
    tv, phone = pair(client)
    client.app.state.casting.allow_online([Choice(label="测试片", url=MEDIA)])
    commands = [LOAD, {"action": "pause"}, {"action": "seek", "position": 6}, {"action": "play"},
                {"action": "stop"}]
    for payload in commands:
        assert post(client, "command", {**phone, **payload}) == {"ok": True}
    expected = [{**cmd, "seq": i} for i, cmd in enumerate(commands, 1)]
    poll(client, tv, ack=1, status=422)  # A receiver cannot acknowledge unseen commands.
    assert poll(client, tv)["commands"] == expected
    assert poll(client, tv)["commands"] == expected
    playing = {**IDLE, "phase": "playing", "title": "测试片", "label": "正片", "duration": 90, "position": 2}
    assert poll(client, tv, 2, playing)["commands"] == expected[2:]
    assert poll(client, tv, 1, IDLE)["commands"] == expected[2:]
    assert post(client, "state", phone) == {**playing, "online": True}
    assert not poll(client, tv, 5)["commands"]
    assert not poll(client, tv, 0)["commands"]
    assert post(client, "state", phone) == {**IDLE, "online": True}


@pytest.mark.parametrize("phase", ["idle", "playing", "paused", "loading", "blocked", "ended", "error"])
def test_all_player_phases_are_forwarded_without_urls_or_credentials(client, phase):
    tv, phone = pair(client)
    state = {**IDLE, "phase": phase, "position": 0.25}
    poll(client, tv, state=state)
    assert post(client, "state", phone) == {**state, "online": True}


def test_only_exact_resolver_sources_or_live_library_tickets_can_be_sent(client, caplog):
    tv, phone = pair(client)
    post(client, "command", {**phone, **LOAD}, 422)
    bad = ["file:///etc/test", "//foreign.test", "javascript:foo", "https://u:p@files.test/x.mp4",
           "/internal/cinema/sample", "/api/cinema/play/invalid", "https://files.test:bad/x"]
    client.app.state.casting.allow_online([Choice(label="test", url=url) for url in [MEDIA, *bad]])
    for url in [*bad, MEDIA + "x", MEDIA.split("?")[0], LOCAL + "?other=1"]:
        post(client, "command", {**phone, **LOAD, "url": url}, 422)
    for url in (LOCAL, MEDIA):
        post(client, "command", {**phone, **LOAD, "url": url})
    assert [entry["url"] for entry in poll(client, tv)["commands"]] == [LOCAL, MEDIA]
    assert all(value not in caplog.text for value in [tv["token"], phone["token"], MEDIA, LOCAL])


def test_online_sources_expire_refresh_and_evict_oldest(client, clock, monkeypatch):
    monkeypatch.setattr(cast, "MAX_URLS", 2)
    service = client.app.state.casting
    service.allow_online([Choice(label="", url=url) for url in (MEDIA, MEDIA + "b")])
    clock.return_value += 5
    service.allow_online([Choice(label="", url=url) for url in (MEDIA, MEDIA + "c")])
    _, phone = pair(client)
    post(client, "command", {**phone, **LOAD, "url": MEDIA + "b"}, 422)
    post(client, "command", {**phone, **LOAD})
    clock.return_value += cast.ONLINE_URL_SECONDS
    _, new_phone = pair(client)
    post(client, "command", {**new_phone, **LOAD}, 422)


def test_disconnected_receiver_discards_unconfirmed_actions_before_rejoining(client, clock):
    tv, phone = pair(client)
    post(client, "command", {**phone, "action": "play"})
    assert poll(client, tv)["commands"] == [{"action": "play", "seq": 1}]
    post(client, "command", {**phone, "action": "pause"})
    clock.return_value += cast.OFFLINE_SECONDS
    assert not post(client, "state", phone)["online"]
    post(client, "command", {**phone, "action": "stop"}, 409)
    assert not poll(client, tv, ack=1)["commands"]
    post(client, "command", {**phone, "action": "seek", "position": 2})
    assert poll(client, tv, ack=1)["commands"] == [{"action": "seek", "position": 2, "seq": 3}]
    clock.return_value += cast.PAIR_SECONDS
    poll(client, tv, status=410)
    post(client, "state", phone, 410)


def test_pairing_and_session_deadlines_are_not_extended_by_polls(client, clock, monkeypatch):
    opened = post(client, "open", {})
    tv = {"token": opened["token"]}
    clock.return_value += cast.OFFLINE_SECONDS
    post(client, "join", {"code": opened["code"]}, 409)
    clock.return_value += 300 - cast.OFFLINE_SECONDS - 1
    assert poll(client, tv)["expires_in"] == 1
    clock.return_value += 1
    post(client, "join", {"code": opened["code"]}, 404)
    poll(client, tv, status=410)
    monkeypatch.setattr(cast, "SESSION_SECONDS", 20)
    tv, phone = pair(client)
    clock.return_value += 19.9
    assert poll(client, tv)["expires_in"] == 1
    clock.return_value += 0.2
    post(client, "state", phone, 410)


def test_failed_join_budget_and_room_capacity_recover(client, clock, monkeypatch):
    monkeypatch.setattr(cast, "MAX_ROOMS", 1)
    for _ in range(12):
        post(client, "join", {"code": "111111"}, 404)
    opened = post(client, "open", {})
    post(client, "open", {}, 429)
    post(client, "join", {"code": opened["code"]}, 429)
    clock.return_value += 60
    poll(client, {"token": opened["token"]})
    post(client, "join", {"code": opened["code"]})
    clock.return_value += 300
    post(client, "open", {})


def test_limits_are_separate_for_each_tv_phone_and_command_queue(client, clock, monkeypatch):
    tv, phone = pair(client)
    other_tv, other_phone = pair(client)
    for _ in range(8):
        poll(client, tv)
        post(client, "state", phone)
    poll(client, tv, status=429)
    post(client, "state", phone, 429)
    assert poll(client, other_tv)["paired"] and post(client, "state", other_phone)["online"]
    monkeypatch.setattr(cast, "MAX_COMMANDS", 2)
    for _ in range(2):
        post(client, "command", {**phone, "action": "play"})
    post(client, "command", {**phone, "action": "pause"}, 429)
    post(client, "command", {**other_phone, "action": "play"})
    clock.return_value += 1
    assert len(poll(client, tv)["commands"]) == 2
    assert not poll(client, tv, ack=2)["commands"]
    post(client, "command", {**phone, "action": "pause"})


@pytest.mark.parametrize("change", [
    {"X-Cinema-Action": "transfer"}, {"Origin": "http://other.test"}, {"Origin": "null"},
    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
])
def test_all_routes_check_same_origin_before_parsing(client, change):
    for route in ("open", "join", "close", "sync", "command", "state"):
        response = client.post(BASE + route, headers={**HEADERS, **change}, json={})
        assert response.status_code == 403 and "no-store" in response.headers["cache-control"]


def test_protocol_is_post_only_json_and_errors_do_not_echo_inputs(client):
    assert client.get(BASE + "open").status_code == 405
    assert client.post(BASE + "open", json={}).status_code == 403
    assert client.post(BASE + "open", content="{}", headers=HEADERS).status_code == 415
    post(client, "open", {"url": MEDIA}, 422)
    post(client, "join", {"code": 123456}, 422)
    post(client, "join", {"code": "１２３４５６"}, 422)
    tv, phone = pair(client)
    for change in [{"phase": "other"}, {"position": -1}, {"position": True}, {"duration": "NaN"},
                   {"label": "a" * 513}, {"title": "a\n"}, {"url": MEDIA}]:
        poll(client, tv, state={**IDLE, **change}, status=422)
    poll(client, tv, ack=True, status=422)
    for invalid in [{"action": "delete"}, {"action": "seek"}, {"action": "seek", "position": -1},
                    {"action": "play", "position": 2}, {"action": "pause", "url": MEDIA},
                    {"action": "load", "url": MEDIA}, {**LOAD, "url": "a" * 4097}]:
        post(client, "command", {**invalid, **phone}, 422)
    assert not poll(client, tv)["commands"]
