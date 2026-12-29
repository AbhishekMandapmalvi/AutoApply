"""Guessed job boards, retried lookups and secondary locations (#202)."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest
from flask import Flask

from core.events import EventBus
from core.request_guard import (
    BlockedAddress,
    ChallengeBlocked,
    DisallowedByRules,
    RequestFailed,
    ResponseTooLarge,
    RulesUnavailable,
)
from db.connection import connect
from db.database import Database
from db.watchlist_store import RETRY_DELAYS, BoardChanged, WatchlistStore
from monitor.models import Platform
from monitor.resolver import FOUND_BY_NAME_GUESS, ResolvedBoard, Resolver
from routes.watchlist import watchlist_bp
from tests.test_feed_ashby import fetch, job

GUESS = ResolvedBoard(Platform.GREENHOUSE, "acme", "supported", found_by=FOUND_BY_NAME_GUESS)
FAILED = ResolvedBoard(None, None, "not_yet_supported", reason_code="request_failed",
                       retryable=True)


class Guard:
    def __init__(self, error):
        self.error = error

    def get(self, url, **_):
        raise self.error


@pytest.fixture()
def store(tmp_path):
    Database(tmp_path / "t.db")
    return WatchlistStore(tmp_path / "t.db")


def make_due(store):
    with connect(store.db_path) as conn:
        conn.execute("UPDATE watched_companies SET retry_at = '2000-01-01T00:00:00Z'"
                     " WHERE retry_at IS NOT NULL")


@pytest.mark.parametrize(("error", "retryable"), [
    (RequestFailed("network"), True),
    (RequestFailed("busy", 429), True),
    (RequestFailed("server", 503), True),
    (RulesUnavailable("robots"), True),
    (RequestFailed("refused", 403), False),
    (ResponseTooLarge("big"), False),
    (DisallowedByRules("rules"), False),
    (ChallengeBlocked("human check"), False),
    (BlockedAddress("address"), False),
])
@pytest.mark.parametrize("target", ["Acme", "https://jobs.lever.co/acme"])
def test_only_failures_that_can_pass_are_retried(error, retryable, target):
    resolver = Resolver(Guard(error), {"greenhouse", "ashby", "lever"})
    assert resolver.resolve(target).retryable is retryable


def test_retries_grow_stop_at_the_limit_and_then_resolve(store):
    company = store.add("Acme")
    waits = []
    for attempt in range(1, len(RETRY_DELAYS) + 1):
        done = store.apply_resolution(company.id, FAILED)
        assert (done.lookup_attempts, done.status) == (attempt, "not_yet_supported")
        waits.append(done.retry_at)
        assert store.list_resolving() == []         # not due yet
        make_due(store)
        assert [c.id for c in store.list_resolving()] == [company.id]
    assert waits == sorted(waits) and len(set(waits)) == len(waits)
    assert store.apply_resolution(company.id, FAILED).retry_at is None
    assert store.list_resolving() == []

    done = store.apply_resolution(company.id, GUESS)
    assert (done.status, done.lookup_attempts, done.retry_at) == ("supported", 0, None)


def test_a_company_switched_off_is_not_retried(store):
    company = store.add("Acme")
    store.apply_resolution(company.id, FAILED)
    store.update(company.id, enabled=False)
    make_due(store)
    assert store.list_resolving() == []


def test_a_guess_stays_marked_until_confirmed_or_replaced(store):
    company = store.add("Acme")
    assert store.apply_resolution(company.id, GUESS).board_unconfirmed
    with pytest.raises(BoardChanged):
        store.confirm_board(company.id, "other")
    assert not store.confirm_board(company.id, "acme").board_unconfirmed
    assert not store.confirm_board(company.id, "acme").board_unconfirmed

    other = store.add("Beta")
    store.apply_resolution(other.id, ResolvedBoard(
        Platform.LEVER, "beta", "supported", found_by=FOUND_BY_NAME_GUESS))
    changed = store.update(other.id, careers_url="https://jobs.lever.co/beta-inc")
    assert (changed.found_by, changed.board_unconfirmed) == ("", False)


def test_confirm_endpoint(store):
    refreshed = []
    services = SimpleNamespace(watchlist=store, bus=EventBus(),
                               queue=SimpleNamespace(refresh=lambda: refreshed.append(1)))
    app = Flask(__name__)
    app.register_blueprint(watchlist_bp)
    app.extensions["autoapply"] = services
    client = app.test_client()
    company = store.add("Acme")
    store.apply_resolution(company.id, GUESS)

    item = client.get("/api/watchlist").get_json()["items"][0]
    assert item["board_unconfirmed"] is True
    assert item["board_url"] == "https://boards.greenhouse.io/acme"

    url = f"/api/watchlist/{company.id}/confirm-board"
    assert client.post(url, json={}).status_code == 400
    assert client.post(url, json={"board_id": "x"}).get_json()["code"] == "board_changed"
    assert client.post("/api/watchlist/99/confirm-board",
                       json={"board_id": "acme"}).status_code == 404
    assert refreshed == []
    body = client.post(url, json={"board_id": "acme"}).get_json()
    assert body["board_unconfirmed"] is False and refreshed == [1]


# The table as it was before #202.
OLD_TABLE = """
CREATE TABLE watched_companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, careers_url TEXT,
    platform TEXT, board_id TEXT, status TEXT NOT NULL DEFAULT 'resolving', reason_code TEXT,
    needs_sign_in INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
    unattended_submit INTEGER NOT NULL DEFAULT 0, etag TEXT, last_modified TEXT,
    last_polled_at TEXT, last_poll_ok INTEGER, last_error_code TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""


def test_migration_keeps_rows_and_repeats(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_TABLE)
    for name, status in (("Acme", "supported"), ("Beta", "not_yet_supported")):
        conn.execute("INSERT INTO watched_companies (name, platform, board_id, status,"
                     " created_at, updated_at) VALUES (?, 'lever', ?, ?, 'c', 'u')",
                     (name, name.lower(), status))
    conn.commit()
    conn.close()

    Database(path)
    Database(path)

    rows = WatchlistStore(path).list_all()
    assert [(c.name, c.board_id, c.status, c.updated_at) for c in rows] == [
        ("Acme", "acme", "supported", "u"), ("Beta", "beta", "not_yet_supported", "u")]
    assert all((c.found_by, c.lookup_attempts, c.retry_at) == ("", 0, None) for c in rows)


def test_secondary_locations_are_joined_and_score():
    posting = job(location="Berlin", secondaryLocations=[
        {"location": "London"}, {"location": "Berlin"}, {"location": " "}, "junk"])
    record = fetch({"jobs": [posting]}).postings[0]
    assert record.location == "Berlin; London"

    from config.settings import SearchCriteria
    from core.filter import _location_matches

    assert _location_matches(record, SearchCriteria(
        job_titles=["x"], locations=["London"]).locations, False)


# -- the queue ------------------------------------------------------------------

@pytest.mark.parametrize(("change", "added"), [
    ({}, 3),
    ({"board_unconfirmed": True}, 0),
    ({"board_id": "replacement"}, 0),
    ({"board_id": None}, 0),
])
def test_only_a_trusted_board_is_queued(tmp_path, change, added):
    from tests.test_queue_service import build, watched

    service = build(tmp_path)
    service.watchlist = SimpleNamespace(
        get=lambda i: watched(service.postings, i, **change))
    assert service.refresh() == added


@pytest.mark.parametrize("url", [
    "https://acme.wd1.myworkdayjobs.com/", "https://acme.wd1.myworkdayjobs.com/en-US",
    "https://wd5.myworkdaysite.com/recruiting/acme",
])
def test_workday_address_without_a_site_asks_for_the_careers_page(url):
    done = Resolver(Guard(AssertionError("no request")), {"workday"}).resolve(url)
    assert (done.platform, done.board_id, done.status, done.needs_sign_in, done.reason_code) == (
        Platform.WORKDAY, None, "not_yet_supported", True, "workday_needs_url")
