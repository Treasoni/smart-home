"""Family follow rules over the real subscription queue and an isolated, synthetic index."""
import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import cinema, fnos_jobs, fnos_schedule
from app.database import connect
from app.fnos_main import app
from test_fnos_jobs import (
    ADMIN, AUTH, BASE, CONFIG, EDIT, HEADERS, MOVIE, NEXT, ROOT, SEARCH, SHOW, admin, available, claim, count,
    home, run, subscribe,
)

FOLLOW = BASE + "/follows"
CATALOG = BASE + "/episodes"
ALL = {"mode": "all"}
SEASON = {"mode": "season", "season": 2}


def selection(*numbers):
    return {"mode": "episodes", "episodes": [{"season": s, "episode": e} for s, e in numbers]}


def follow(c, rule=ALL, expected=201):
    response = c.post(FOLLOW, json={"target": SHOW, **rule})
    assert response.status_code == expected, response.text
    result = response.json()
    assert result["target"] == SHOW and result["mode"] == rule["mode"]
    return result


def command(c, rule, action):
    path = ADMIN + "/follows" if action == "release" else FOLLOW
    return c.post(f"{path}/{rule['id']}/{action}", json={})


def tick():
    asyncio.run(app.state.jobs.follows.tick())


def listing(c):
    data = c.get(BASE).json()
    return {rule["id"]: rule for rule in data["follows"]}, data["items"]


def episodes(data):
    by_number = {(row["season"], row["episode"]): row for row in data["episodes"]}
    assert len(by_number) == len(data["episodes"])
    return by_number


def numbers(items):
    return {(item["target"]["season"], item["target"]["episode"]) for item in items}


def test_preview_is_read_only_and_whole_season_only_schedules_aired_gaps(admin):
    preview = admin.post(CATALOG, json={"target": SHOW})
    assert preview.status_code == 200
    rows = episodes(preview.json())
    assert len(rows) == 27
    assert rows[1, 13]["status"] == "present"
    assert rows[2, 13]["status"] == "missing" and rows[2, 13]["aired"]
    assert rows[2, 14]["status"] == "upcoming" and not rows[2, 14]["aired"]
    assert listing(admin) == ({}, []) and not app.state.jobs.claim()
    season = follow(admin, SEASON)
    assert set(episodes(season)) == {(2, e) for e in range(1, 15)}
    assert season["season"] == 2
    item, = listing(admin)[1]
    assert item["target"] == NEXT and item["managed"]
    assert episodes(season)[2, 13]["job"] == item["id"]
    assert not episodes(season)[2, 14].get("job")
    assert count() == 0


def test_overlapping_rules_expand_new_seasons_only_for_all_and_cancel_independently(admin):
    whole = follow(admin)
    season = follow(admin, SEASON)
    chosen = follow(admin, selection((1, 13), (2, 14)))
    duplicate = follow(admin, selection((2, 14), (1, 13)), expected=200)
    assert duplicate["id"] == chosen["id"]
    assert len(listing(admin)[0]) == 3
    child, = listing(admin)[1]
    assert admin.post(f"{BASE}/{child['id']}/cancel", json={}).status_code == 409
    command(admin, whole, "release").raise_for_status()
    tick()
    plans, jobs = listing(admin)
    assert len(jobs) == 2 and numbers(jobs) == {(2, 13), (2, 14)}
    assert len({episodes(rule)[2, 14]["job"] for rule in plans.values()}) == 1
    command(admin, whole, "release").raise_for_status()
    tick()
    plans, jobs = listing(admin)
    assert len(jobs) == 3 and numbers(jobs) == {(2, 13), (2, 14), (3, 1)}
    assert (3, 1) in episodes(plans[whole["id"]]) and (3, 1) not in episodes(plans[season["id"]])
    assert set(episodes(plans[chosen["id"]])) == {(1, 13), (2, 14)}
    command(admin, whole, "cancel").raise_for_status()
    assert numbers(listing(admin)[1]) == {(2, 13), (2, 14)}
    command(admin, season, "cancel").raise_for_status()
    assert numbers(listing(admin)[1]) == {(2, 14)}
    command(admin, chosen, "cancel").raise_for_status()
    assert listing(admin) == ({}, []) and not app.state.jobs.claim()


def test_two_devices_create_one_rule_and_one_episode(admin):
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: admin.post(FOLLOW, json={"target": SHOW, **SEASON}), range(2)))
    assert sorted(r.status_code for r in replies) == [200, 201]
    assert replies[0].json()["id"] == replies[1].json()["id"]
    rules, jobs = listing(admin)
    assert len(rules) == len(jobs) == 1
    assert jobs[0]["target"] == NEXT


@pytest.mark.parametrize("direct_first", [True, False])
def test_independent_episode_survives_removing_last_follow(admin, direct_first):
    if direct_first:
        subscribe(admin, NEXT)
    plan = follow(admin, SEASON)
    job = episodes(plan)[2, 13]["job"]
    if not direct_first:
        response = admin.post(BASE, json=NEXT)
        assert response.json()["id"] == job
    command(admin, plan, "cancel").raise_for_status()
    rules, items = listing(admin)
    assert not rules and len(items) == 1
    assert items[0]["id"] == job and not items[0].get("managed")
    admin.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
    assert listing(admin) == ({}, [])


def test_single_selection_resumes_receipt_and_only_completes_after_lookup(admin):
    chosen = follow(admin, selection((2, 13)))
    episode = episodes(chosen)[2, 13]
    assert run()["status"] == "waiting"
    app.state.jobs.retry(episode["job"])
    assert run()["status"] == "submitted" and count() == 1
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_operations SET visible_at=visible_at+3600")
    app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    command(admin, chosen, "refresh").raise_for_status()
    tick()
    plans, items = listing(admin)
    assert plans[chosen["id"]]["status"] != "complete"
    assert len(items) == 1 and items[0]["id"] == episode["job"] and count() == 1
    with connect(app.state.setup.database) as db:
        db.execute("UPDATE fn_operations SET visible_at=1")
    app.state.jobs.retry(episode["job"])
    assert run()["status"] == "ready"
    command(admin, chosen, "refresh").raise_for_status()
    tick()
    restored = listing(admin)[0][chosen["id"]]
    assert restored["status"] == "complete"
    assert episodes(restored)[2, 13]["status"] == "present" and count() == 1
    command(admin, chosen, "cancel").raise_for_status()
    assert available(admin, NEXT)["status"] == "present" and count() == 1


def test_offline_library_keeps_follow_and_waits_for_verified_gap(admin):
    admin.post(CONFIG, json=dict(EDIT, revision=1, scenario="offline")).raise_for_status()
    plan = follow(admin, SEASON)
    assert plan["status"] == "checking" and not listing(admin)[1]
    assert episodes(plan)[2, 13]["status"] == "unverified" and not app.state.jobs.claim()
    admin.post(CONFIG, json=dict(EDIT, revision=2)).raise_for_status()
    command(admin, plan, "refresh").raise_for_status()
    tick()
    plans, items = listing(admin)
    assert len(items) == 1 and items[0]["target"] == NEXT
    assert episodes(plans[plan["id"]])[2, 13]["job"] == items[0]["id"]


def test_scope_change_hides_rules_actions_and_children(admin):
    plan = follow(admin, SEASON)
    admin.post(CONFIG, json=dict(EDIT, revision=1, library_id="animation")).raise_for_status()
    assert listing(admin) == ({}, [])
    for action in ("refresh", "cancel", "release"):
        assert command(admin, plan, action).status_code == 404
    assert not app.state.jobs.claim()
    admin.post(CONFIG, json=dict(EDIT, revision=2)).raise_for_status()
    tick()
    rules, jobs = listing(admin)
    assert list(rules) == [plan["id"]] and numbers(jobs) == {(2, 13)}


def test_only_demo_admin_may_simulate_airing_and_all_mutations_require_same_origin(admin):
    plan = follow(admin, SEASON)
    admin.post(SEARCH, json={"revision": 1, "mode": "manual"}).raise_for_status()
    assert command(admin, plan, "release").status_code == 409
    admin.post("/api/admin/logout", json={}).raise_for_status()
    assert admin.post(FOLLOW, json={"target": SHOW, **ALL}).status_code == 401
    assert admin.post(f"{ADMIN}/follows/{plan['id']}/release", json={}, auth=AUTH).status_code == 401
    for path, body in (
        (CATALOG, {"target": SHOW}), (FOLLOW, {"target": SHOW, **ALL}),
        (f"{FOLLOW}/{plan['id']}/refresh", {}), (f"{FOLLOW}/{plan['id']}/cancel", {}),
    ):
        assert admin.post(path, json=body, auth=AUTH, headers={"origin": "https://other.test"}).status_code == 403
    assert admin.post(FOLLOW, json={"target": SHOW, **ALL}, auth=AUTH).status_code == 201
    assert len(admin.get(BASE, auth=AUTH).json()["follows"]) == 2


def test_reject_forged_cards_and_invalid_or_unknown_ranges_without_creating_jobs(admin):
    for target in (NEXT, MOVIE, dict(SHOW, title="伪造"), dict(SHOW, year="2020"), dict(SHOW, id="tv-891")):
        assert admin.post(CATALOG, json={"target": target}).is_client_error
        assert admin.post(FOLLOW, json={"target": target, **ALL}).is_client_error
    for rule in (
        {"mode": "season"}, dict(SEASON, season=True), dict(SEASON, season=0), dict(SEASON, season=3),
        dict(ALL, season=1), dict(ALL, library_id="animation"), selection(), selection((1, 14)),
        selection((2, 0)), selection((2, True)), selection(*[(1, i) for i in range(1, 252)]),
    ):
        response = admin.post(FOLLOW, json={"target": SHOW, **rule})
        assert response.is_client_error, (rule, response.text)
    assert listing(admin) == ({}, [])


def test_late_schedule_cannot_restore_cancelled_rule_or_create_child(admin, monkeypatch):
    plan = follow(admin, selection((2, 14)))
    assert not listing(admin)[1]
    command(admin, plan, "refresh").raise_for_status()

    async def delayed(card, token, release=0):
        command(admin, plan, "cancel").raise_for_status()
        return [fnos_schedule.Episode(2, 14, "2001-01-01")]

    monkeypatch.setattr(fnos_schedule, "schedule", delayed)
    tick()
    assert listing(admin) == ({}, []) and not app.state.jobs.claim()


def test_tmdb_series_midnight_and_incomplete_schedule_do_not_create_phantom_episodes(admin, monkeypatch):
    title = dict(id="tv-1396", kind="tv", title="绝命毒师", year="2008")
    release = [date(2026, 3, 1)]
    token = "test-only-show-token"
    schedule = [
        fnos_schedule.Episode(1, 7, "2008-01-01"),
        fnos_schedule.Episode(1, 9, "2026-03-02"),
        fnos_schedule.Episode(2, 7, None),
    ]

    def trending(path, auth):
        assert auth == token
        if "/tv/" in path:
            return [dict(id=1396, name=title["title"], adult=False, first_air_date="2008-01-01")]
        return [dict(id=817, title="测试影片", adult=False, release_date="2025-01-01")]

    async def directory(card, credential, release=0):
        assert credential == token and card.id == title["id"] and release == 0
        if not schedule:
            raise ValueError("invalid response " + token)
        return list(schedule)

    monkeypatch.setattr(cinema, "_request", trending)
    monkeypatch.setattr(fnos_schedule, "_today", lambda: release[0])
    monkeypatch.setattr(fnos_schedule, "schedule", directory)
    admin.post(CONFIG, json=dict(EDIT, revision=1, tmdb_enabled=True, tmdb_token=token)).raise_for_status()
    assert admin.get("/api/cinema/trending").json()["source"] == "tmdb"
    result = admin.post(FOLLOW, json={"target": title, **ALL})
    assert result.status_code == 201, result.text
    plan = result.json()
    assert not listing(admin)[1]
    assert episodes(plan)[1, 7]["status"] == "present"
    assert all(episodes(plan)[key]["status"] == "upcoming" for key in ((1, 9), (2, 7)))
    release[0] = date(2026, 3, 2)
    app.state.jobs = fnos_jobs.Jobs(app.state.setup)
    command(admin, plan, "refresh").raise_for_status()
    tick()
    rules, items = listing(admin)
    assert numbers(items) == {(1, 9)}
    assert set(episodes(rules[plan["id"]])) == {(1, 7), (1, 9), (2, 7)}
    schedule.clear()
    command(admin, plan, "refresh").raise_for_status()
    tick()
    response = admin.get(BASE)
    assert token not in response.text
    restored, = response.json()["follows"]
    assert restored["id"] == plan["id"] and restored["status"] == "checking"
    assert numbers(response.json()["items"]) == {(1, 9)}


def test_release_pending_across_real_app_restart_runs_with_no_pages(home, monkeypatch):
    async def pause(_):
        await asyncio.Event().wait()

    # Shut down between announcing and processing the next episode. No HTTP call drives the worker.
    with monkeypatch.context() as startup:
        startup.setattr(fnos_jobs.Jobs, "run", pause)
        with TestClient(app, base_url=ROOT, headers=HEADERS) as browser:
            claim(browser)
            rule = follow(browser, selection((2, 14)))
            assert not listing(browser)[1]
            command(browser, rule, "release").raise_for_status()
    monkeypatch.setattr(fnos_jobs, "DEMO_RETRY", 0)
    monkeypatch.setattr(fnos_jobs, "INDEX_DELAY", 0)
    with TestClient(app, base_url=ROOT, headers=HEADERS) as reopened:
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            items = app.state.jobs.listing()
            if items and items[0]["status"] == "ready":
                break
            time.sleep(.05)
        result = reopened.get(BASE, auth=AUTH).json()
        assert result["follows"][0]["id"] == rule["id"]
        item, = result["items"]
        assert item["target"] == dict(NEXT, episode=14) and item["status"] == "ready"
        assert count() == 1


def test_pansou_search_only_for_missing_episode_and_confirmation_checks_actual_season(admin, monkeypatch):
    from app import fnos_sources

    calls = []
    correct = "回声航线.2026.S02E13.mp4"

    async def search(card, url, token, *, batch=None):
        if card.title == "连接测试":
            return []
        calls.append(card.model_dump(exclude_none=True))
        candidate = fnos_sources.manual(card, "https://115.com/s/1collection", "回声航线 2026",
                                        ["回声航线.2026.S01E13.mp4", correct, "回声航线.2026.S02E14.mkv"])
        return [candidate]

    monkeypatch.setattr(fnos_sources, "search", search)
    admin.post(SEARCH, json={"revision": 1, "mode": "pansou", "url": "https://search.test"}).raise_for_status()
    follow(admin)
    follow(admin, SEASON)
    assert run()["status"] == "review"
    assert calls == [NEXT] and count() == 0 and not app.state.jobs.claim()
    assert "1collection" not in admin.get(BASE).text
    candidate, = admin.get(SEARCH).json()["items"][0]["candidates"]
    path = f"{ADMIN}/candidates/{candidate['id']}"
    files = admin.post(path + "/inspect", json={"revision": 2}).json()["files"]
    assert [file["name"] for file in files] == [correct]
    body = {"revision": 2, "ticket": files[0]["ticket"], "authorized": True}
    for _ in range(2):
        admin.post(path + "/save", json=body).raise_for_status()
    result = run()
    assert result["status"] == "verifying"
    app.state.jobs.retry(result["id"])
    assert run()["status"] == "submitted"
    assert calls == [NEXT] and count() == 1
