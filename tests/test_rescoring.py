"""Scoring stored postings again after the matching settings change (#204)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import Flask

from applyflow.queue_service import QueueService
from config.settings import AppConfig, load_config, save_config
from core import filter as job_filter
from core.events import EventBus
from core.rescoring import Rescorer
from db.database import Database
from db.postings_store import PostingsStore
from monitor.models import FeedResult, ScoreResult
from routes.config import config_bp
from tests.test_postings_store import add_company, at, by_pid, poll, record


def settings(**over) -> AppConfig:
    data = {
        "profile": {"first_name": "Test", "last_name": "User", "email": "t@example.com",
                    "phone": "555-0100", "city": "Springfield", "state": "IL", "bio": ""},
        "search_criteria": {"job_titles": ["Role"], "locations": []},
    }
    data.update(over)
    return AppConfig(**data)


@pytest.fixture
def path(tmp_path):
    db = tmp_path / "t.db"
    Database(db)
    return db


@pytest.fixture
def store(path):
    return PostingsStore(path)


@pytest.fixture
def filled(path, store):
    """Two companies; scores are all stale (0, not matching)."""
    acme, other = add_company(path, "Acme"), add_company(path, "Other")
    poll(store, acme, FeedResult(postings=(record("new"), record("seen"), record("gone"),
                                           record("no", board_id="acme"))), 1)
    poll(store, other, FeedResult(postings=(record("x", board_id="other"),)), 1)
    store.mark_seen([by_pid(store)["seen"].id])
    store.set_decision(by_pid(store)["no"].id, "dismissed")
    for n in (2, 3):                      # "gone" closes after two misses
        poll(store, acme, FeedResult(postings=(record("new"), record("seen"),
                                               record("no"))), n)
    return SimpleNamespace(acme=acme, other=other)


def rescorer(store, config, bus=None) -> Rescorer:
    return Rescorer(store, lambda: config, bus or EventBus())


def test_scores_open_postings_and_keeps_states_and_decisions(store, filled):
    before = by_pid(store)
    bus = EventBus()
    service = rescorer(store, settings(), bus)
    service.request()

    assert service.run() == 4
    after = by_pid(store)
    for pid in ("new", "seen", "no", "x"):
        assert (after[pid].score, after[pid].matches, after[pid].skip_reason) == (100, True, None)
    assert after["gone"] == before["gone"]
    for pid, posting in after.items():
        assert (posting.state, posting.decision) == (before[pid].state, before[pid].decision)
    assert bus.drain() == [("postings_updated",
                            {"company_id": None, "new": 0, "updated": 4, "closed": 0})]

    service.request()
    assert service.run() == 0 and bus.drain() == []


def test_one_company_and_blacklist(store, filled):
    service = rescorer(store, settings(company_blacklist=["acme"]))
    service.request(filled.acme)
    assert service.run() == 3
    assert by_pid(store)["new"].skip_reason == "blacklisted"
    assert by_pid(store)["x"].skip_reason is None and not by_pid(store)["x"].matches


def test_more_rows_than_one_chunk(path, store):
    company = add_company(path, "Acme")
    poll(store, company, FeedResult(postings=tuple(record(str(i)) for i in range(1201))), 1)
    assert store.rescore(lambda r, c: ScoreResult(50, False, "below_threshold")) == 1201


def test_a_row_changed_by_a_poll_meanwhile_is_left_alone(path, store):
    company = add_company(path, "Acme")
    poll(store, company, FeedResult(postings=(record("1"),)), 1)

    def scorer(posting, name):
        poll(store, company, FeedResult(postings=(record("1", title="Changed"),)), 2,
             {"1": ScoreResult(10, False, "below_threshold")})
        return ScoreResult(99, True)

    assert store.rescore(scorer) == 0
    assert by_pid(store)["1"].score == 10


def test_no_keywords_counted_without_a_description(path, store):
    company = add_company(path, "Acme")
    poll(store, company, FeedResult(postings=(record("1"),)), 1)
    config = settings(search_criteria={"job_titles": ["Role"], "locations": [],
                                       "keywords_include": ["python"]})
    store.rescore(lambda r, c: job_filter.score_posting(r, c, config))
    assert by_pid(store)["1"].score == 100


def test_nothing_to_do_without_request_or_configuration(store, filled):
    assert rescorer(store, settings()).run() == 0
    service = rescorer(store, None)
    service.request()
    assert service.run() == 0 and at(1)


def test_request_runs_on_the_worker_thread(store, filled):
    import threading

    done = threading.Event()
    bus = EventBus()
    bus.subscribe("postings_updated", lambda p: done.set())
    service = rescorer(store, settings(), bus)
    service.worker.start()
    try:
        service.request()
        assert done.wait(10)
    finally:
        service.worker.stop()


# -- queue -------------------------------------------------------------------

@pytest.mark.parametrize("matches,reason", [(False, "posting_unmatched"), (True, None)])
def test_prepared_item_leaves_the_queue_when_its_posting_no_longer_matches(matches, reason):
    queue = QueueService.__new__(QueueService)
    queue.postings = MagicMock()
    queue.postings.get.return_value = SimpleNamespace(
        closed_at=None, decision="none", matches=matches)
    queue.applications = MagicMock()
    queue.applications.is_applied.return_value = False
    item = SimpleNamespace(id=1, posting_id=1, platform="greenhouse", external_id="1")
    assert queue._dismissal_reason(item) == reason


# -- configuration route ------------------------------------------------------

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("config.settings._check_keyring", lambda: False)
    save_config(settings(bot={"enabled_platforms": ["lever"]}))
    app = Flask(__name__)
    app.register_blueprint(config_bp)
    services = SimpleNamespace(rescorer=MagicMock(), monitor=MagicMock())
    app.extensions["autoapply"] = services
    return app.test_client(), services


def test_all_five_settings_are_saved_and_applied(client):
    http, services = client
    response = http.put("/api/config", json={
        "search_criteria": {"keywords_include": ["python"], "keywords_exclude": ["intern"]},
        "bot": {"min_match_score": 40}, "company_blacklist": ["Example, Inc."],
        "monitor": {"polls_per_day": 12},
    })
    assert response.status_code == 200
    saved = load_config()                 # read from disk, as after a restart
    assert saved.search_criteria.keywords_include == ["python"]
    assert saved.search_criteria.keywords_exclude == ["intern"]
    assert saved.search_criteria.job_titles == ["Role"]
    assert (saved.bot.min_match_score, saved.bot.enabled_platforms) == (40, ["lever"])
    assert saved.company_blacklist == ["Example, Inc."]
    assert (saved.monitor.polls_per_day, saved.monitor.jitter_minutes) == (12, 15)
    services.rescorer.request.assert_called_once_with()
    services.monitor.wake.assert_called_once_with()


def test_unrelated_change_scores_nothing(client):
    http, services = client
    assert http.put("/api/config", json={"llm": {"model": "m"}}).status_code == 200
    services.rescorer.request.assert_not_called()
    services.monitor.wake.assert_not_called()


@pytest.mark.parametrize("body", [
    {"bot": {"min_match_score": 101}}, {"bot": {"min_match_score": -1}},
    {"bot": {"min_match_score": "high"}}, {"monitor": {"polls_per_day": 0}},
    {"monitor": {"polls_per_day": 25}}, {"company_blacklist": "Example"},
])
def test_invalid_values_are_refused(client, body):
    http, services = client
    assert http.put("/api/config", json=body).status_code == 400
    assert load_config().bot.min_match_score == 75
    services.rescorer.request.assert_not_called()
