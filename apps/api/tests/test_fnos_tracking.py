"""Follow recovery when a broadcaster changes dates or renumbers a show."""
import time

from app import fnos_follows, fnos_schedule
from app.fnos_main import app
from test_fnos_jobs import BASE, CONFIG, EDIT, INDEX, NEXT, SEARCH, admin, home, run, subscribe
from test_fnos_follows import SEASON, command, episodes, follow, listing, numbers, selection, tick
from test_fnos_sources import index


def directory(monkeypatch, numbers):
    async def load(card, token, step):
        return [fnos_schedule.Episode(s, e, "2000-01-01") for s, e in numbers]

    monkeypatch.setattr(fnos_schedule, "schedule", load)


def test_withdrawal_does_not_stall_another_rule_or_keep_searching(admin, monkeypatch):
    series = follow(admin)
    selected = follow(admin, selection((2, 13), (2, 14)))
    directory(monkeypatch, [(2, 14), (3, 1)])
    command(admin, selected, "refresh").raise_for_status()
    tick()
    plans, items = listing(admin)
    assert numbers(items) == {(2, 14), (3, 1)}
    assert plans[series["id"]]["status"] == "tracking"
    assert plans[selected["id"]]["status"] == "checking"
    assert episodes(plans[selected["id"]])[2, 13]["status"] == "unverified"
    assert not episodes(plans[selected["id"]])[2, 13].get("job")
    assert follow(admin, SEASON)["status"] == "tracking"
    directory(monkeypatch, [(2, 13), (2, 14), (3, 1)])
    command(admin, series, "refresh").raise_for_status()
    tick()
    plans, items = listing(admin)
    assert numbers(items) == {(2, 13), (2, 14), (3, 1)}
    assert plans[selected["id"]]["status"] == "tracking"


def test_capacity_defers_gaps_but_still_reconciles_later_episodes(admin, monkeypatch):
    original = follow(admin, selection((2, 13)))
    directory(monkeypatch, [(2, 13)] + [(3, n) for n in range(1, 31)])
    series = follow(admin)
    assert len(listing(admin)[1]) == 1 + fnos_follows.NEW_PER_SWEEP
    assert series["next_run"] <= time.time() + fnos_follows.RETRY
    command(admin, original, "refresh").raise_for_status()
    tick()
    plans, items = listing(admin)
    assert len(items) == 31
    assert plans[series["id"]]["next_run"] > time.time() + fnos_follows.RETRY
    # Renumber a season with a gap beyond the batch limit. The prior job is no longer aired.
    async def revised(card, token, step):
        return [fnos_schedule.Episode(2, n, "2000-01-01") for n in range(14, 42)] + [
            fnos_schedule.Episode(3, 30, None)]

    monkeypatch.setattr(fnos_schedule, "schedule", revised)
    command(admin, series, "refresh").raise_for_status()
    tick()
    assert (3, 30) not in numbers(listing(admin)[1])


def test_cancelling_direct_subscription_keeps_its_shared_episode(admin):
    job = subscribe(admin, NEXT)
    plan = follow(admin, SEASON)
    admin.post(f"{BASE}/{job}/cancel", json={}).raise_for_status()
    child, = listing(admin)[1]
    assert child["id"] == job and child["managed"]
    command(admin, plan, "cancel").raise_for_status()
    assert listing(admin) == ({}, [])


def test_consecutive_gaps_share_one_title_query_but_filter_independently(admin, index, monkeypatch):
    requests, replies = index
    directory(monkeypatch, [(2, 13), (2, 14)])
    replies.extend([{"total": 0}, {"merged_by_type": {"quark": [
        {"url": f"https://pan.quark.cn/s/test{e}", "note": f"回声航线 2026 S02E{e}"}
        for e in [13, 14]]}}])
    admin.post(SEARCH, json=INDEX).raise_for_status()
    follow(admin)
    assert run()["status"] == run()["status"] == "review"
    assert len(requests) == 2  # Connection check and one PanSou title query.
    items = admin.get(SEARCH).json()["items"]
    for row in items:
        offer, = row["candidates"]
        assert offer["url"].endswith(str(row["target"]["episode"]))
    replies.append({"total": 0})
    app.state.jobs.retry(items[0]["id"])
    assert run()["status"] == "waiting" and len(requests) == 3


def test_configuration_change_does_not_look_up_an_old_show_on_new_library(admin, monkeypatch):
    plan = follow(admin)
    calls = []

    async def changed(card, token, step):
        admin.post(CONFIG, json=dict(EDIT, revision=1, scenario="offline")).raise_for_status()
        return [fnos_schedule.Episode(2, 14, "2000-01-01")]

    async def wrong_library(batch):
        calls.append(batch)

    monkeypatch.setattr(fnos_schedule, "schedule", changed)
    monkeypatch.setattr(app.state.jobs, "lookup", wrong_library)
    command(admin, plan, "refresh").raise_for_status()
    tick()
    assert calls == []
    assert numbers(listing(admin)[1]) == {(2, 13)}
