"""Poller (#141) against fakes of the reader and store contracts. No network, no sleeps."""

from __future__ import annotations

import logging
import random
import threading
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from config.settings import MonitorConfig
from core.clock import FakeClock
from core.events import EventBus
from core.request_guard import ChallengeBlocked, DisallowedByRules, RulesUnavailable
from monitor.models import (
    BoardNotFound,
    Company,
    FeedResult,
    Platform,
    PollCounts,
    PostingRecord,
    ScoreResult,
)
from monitor.poller import Poller

HOUR = 3600.0


def company(company_id=1, **changes) -> Company:
    base = Company(
        id=company_id, name=f"Example {company_id}", careers_url=None,
        platform=Platform.GREENHOUSE, board_id=f"board{company_id}", status="supported",
        reason_code=None, needs_sign_in=False, enabled=True, unattended_submit=False,
        etag=None, last_modified=None, last_polled_at=None, last_poll_ok=None,
        last_error_code=None, created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )
    return replace(base, **changes)


def record(posting_id="p1") -> PostingRecord:
    return PostingRecord(Platform.GREENHOUSE, "board1", posting_id, "Title",
                         "https://example.com/p", "https://example.com/a")


class Watchlist:
    def __init__(self, *companies):
        self.items = {c.id: c for c in companies}
        self.polls = []
        self.broken = False

    def list_all(self):
        return list(self.items.values())

    def record_poll(self, company_id, *, ok, at, error_code=None, etag=None,
                    last_modified=None):
        if self.broken:
            raise RuntimeError("database is locked")
        self.polls.append((company_id, ok, at, error_code, etag, last_modified))
        changes = {"last_polled_at": at, "last_poll_ok": ok, "last_error_code": error_code}
        if ok:
            changes.update(etag=etag, last_modified=last_modified)
        self.items[company_id] = replace(self.items[company_id], **changes)

    def set_status(self, company_id, status, reason_code):
        self.items[company_id] = replace(self.items[company_id], status=status,
                                         reason_code=reason_code)


class Postings:
    def __init__(self):
        self.applied = []
        self.counts = PollCounts(new=1, seen=1)

    def apply_poll(self, company_id, result, scores, at):
        self.applied.append((company_id, result, dict(scores), at))
        return self.counts


class Reader:
    platform = Platform.GREENHOUSE

    def __init__(self):
        self.calls = []
        self.errors = {}
        self.result = FeedResult((record(),), etag="v1", last_modified="lm1")

    def fetch(self, board_id, *, etag=None, last_modified=None):
        self.calls.append((board_id, etag, last_modified))
        if board_id in self.errors:
            raise self.errors[board_id]
        return self.result


class Wake(threading.Event):
    """Waiting moves the fake clock instead of blocking. `hook(wake)` runs per wait."""

    def __init__(self, clock, hook):
        super().__init__()
        self.clock, self.hook, self.waits = clock, hook, []

    def wait(self, timeout=None):
        assert timeout is not None and timeout > 0
        self.waits.append(timeout)
        assert len(self.waits) < 200_000, "runaway loop"
        self.clock.advance(timeout)
        self.hook(self)
        return self.is_set()


class SleptClock(FakeClock):
    """A wall clock that can move while the monotonic clock stands still."""

    offset = timedelta()

    def now(self):
        return super().now() + self.offset


def make(*companies, clock=None, jitter=0, per_day=4, reader=None, scorer=None):
    clock = clock or FakeClock()
    watchlist, postings, bus = Watchlist(*companies), Postings(), EventBus()
    reader = reader or Reader()
    config = SimpleNamespace(monitor=MonitorConfig(polls_per_day=per_day,
                                                   jitter_minutes=jitter))
    poller = Poller(watchlist, postings, {"greenhouse": reader},
                    scorer or (lambda r, name: ScoreResult(50, True)), bus, clock,
                    lambda: config, rng=random.Random(1))
    return SimpleNamespace(poller=poller, watchlist=watchlist, postings=postings,
                           bus=bus, reader=reader, clock=clock)


def run(env, hook, *, paused=False, force=False):
    stop, pause, forced = threading.Event(), threading.Event(), threading.Event()
    if paused:
        pause.set()
    if force:
        forced.set()
    wake = Wake(env.clock, lambda w: hook(SimpleNamespace(
        stop=stop, paused=pause, force=forced, wake=w)))
    env.poller.run_forever(stop, pause, wake, forced)
    return wake


def test_never_polled_is_due_now():
    env = make(company())
    assert env.poller.next_poll_at(company()) == env.clock.now()


@pytest.mark.parametrize("per_day", [1, 4, 24])
def test_spacing_follows_polls_per_day(per_day):
    env = make(per_day=per_day)
    polled = company(last_polled_at="2026-01-01T00:00:00Z")
    assert env.poller.next_poll_at(polled) == env.clock.now() + timedelta(hours=24 / per_day)


def test_jitter_is_bounded_varies_and_is_stable():
    env = make(jitter=15)
    base = env.clock.now() + timedelta(hours=6)
    times = []
    for company_id in range(1, 30):
        polled = company(company_id, last_polled_at="2026-01-01T00:00:00Z")
        times.append(env.poller.next_poll_at(polled))
        assert env.poller.next_poll_at(polled) == times[-1]
    assert all(abs((t - base).total_seconds()) <= 900 for t in times)
    assert len(set(times)) > 20


@pytest.mark.parametrize("value", ["2026-03-01T00:00:00Z", "not a time"])
def test_clock_set_back_or_bad_time_is_due_now(value):
    env = make()
    assert env.poller.next_poll_at(company(last_polled_at=value)) == env.clock.now()


def test_missing_config_uses_defaults():
    env = make()

    def broken():
        raise OSError("unreadable")

    polled = company(last_polled_at="2026-01-01T00:00:00")  # naive is read as UTC
    for loader in (lambda: None, broken):
        env.poller.config_loader = loader
        gap = env.poller.next_poll_at(polled) - env.clock.now()
        assert abs(gap - timedelta(hours=6)) <= timedelta(minutes=15)


def test_successful_poll_scores_applies_records_publishes_and_logs(caplog):
    env = make(company(etag="old", last_modified="oldlm"))
    with caplog.at_level(logging.INFO, logger="monitor.poller"):
        result = env.poller.poll_company(env.watchlist.items[1])
    assert result.ok and result.counts.new == 1 and result.error_code is None
    assert env.reader.calls == [("board1", "old", "oldlm")]
    assert env.postings.applied[0][2] == {"p1": ScoreResult(50, True)}
    assert env.postings.applied[0][3] == "2026-01-01T00:00:00Z"
    assert env.watchlist.polls == [(1, True, "2026-01-01T00:00:00Z", None, "v1", "lm1")]
    assert env.bus.drain() == [("postings_updated",
                                {"company_id": 1, "new": 1, "updated": 0, "closed": 0})]
    assert "company='Example 1' result=ok new=1 updated=0 closed=0 seen=1" in caplog.text


def test_not_modified_keeps_validators_and_publishes_nothing():
    env = make(company(etag="old", last_modified="oldlm"))
    env.reader.result = FeedResult(not_modified=True)
    env.postings.counts = PollCounts(seen=3)
    assert env.poller.poll_company(env.watchlist.items[1]).ok
    assert env.watchlist.polls[0][4:] == ("old", "oldlm")
    assert env.bus.drain() == []


@pytest.mark.parametrize(("error", "code"), [
    (BoardNotFound("gone"), "board_not_found"),
    (RulesUnavailable("no rules"), "rules_unavailable"),
    (ChallengeBlocked("check"), "challenge_page"),
    (ValueError("bug"), "internal_error"),
])
def test_one_failure_does_not_stop_the_others(error, code, caplog):
    env = make(company(1), company(2), company(3))
    env.reader.errors["board2"] = error
    with caplog.at_level(logging.INFO, logger="monitor.poller"):
        results = env.poller.run_once()
    assert [(r.company_id, r.ok) for r in results] == [(1, True), (2, False), (3, True)]
    assert results[1].error_code == code
    assert env.watchlist.items[2].status == "supported"
    assert [p[0] for p in env.postings.applied] == [1, 3]
    assert f"result={code}" in caplog.text


def test_disallowed_by_rules_stops_monitoring_the_company():
    env = make(company())
    env.reader.errors["board1"] = DisallowedByRules("no")
    assert env.poller.run_once()[0].error_code == "disallowed_by_rules"
    saved = env.watchlist.items[1]
    assert (saved.status, saved.reason_code) == ("not_monitored_rules",
                                                 "disallowed_by_rules")
    assert env.bus.drain() == [("watchlist_updated",
                                {"company_id": 1, "status": "not_monitored_rules"})]
    assert env.poller.run_once(force=True) == []


def test_status_change_failure_is_not_raised():
    env = make(company())
    env.reader.errors["board1"] = DisallowedByRules("no")

    def broken(*args):
        raise RuntimeError("locked")

    env.watchlist.set_status = broken
    assert not env.poller.poll_company(company()).ok
    assert env.bus.drain() == []


def test_scorer_failure_and_missing_reader_are_isolated():
    def scorer(r, name):
        raise RuntimeError("bad")

    env = make(company(), scorer=scorer)
    assert env.poller.poll_company(company()).error_code == "internal_error"
    assert env.postings.applied == []
    assert env.poller.poll_company(company(platform=Platform.LEVER)).error_code == "feed_error"
    assert env.poller.poll_company(company(board_id=None)).error_code == "feed_error"


def test_unrecorded_poll_is_not_repeated_at_once():
    env = make(company())
    env.watchlist.broken = True
    assert env.poller.run_once()[0].ok
    assert env.poller.run_once() == []
    env.clock.advance(6 * HOUR)
    env.watchlist.broken = False
    assert len(env.poller.run_once()) == 1


def test_run_once_skips_disabled_unsupported_and_not_due():
    env = make(company(1, enabled=False), company(2, status="resolving"),
               company(3, last_polled_at="2026-01-01T00:00:00Z"), company(4))
    assert [r.company_id for r in env.poller.run_once()] == [4]
    assert [r.company_id for r in env.poller.run_once(force=True)] == [3, 4]


def test_polls_are_spaced_over_a_day():
    env = make(company())
    start = env.clock.monotonic()

    def hook(events):
        if env.clock.monotonic() - start >= 24 * HOUR - 1:
            events.stop.set()

    run(env, hook)
    stamps = [p[2][11:13] for p in env.watchlist.polls]
    assert stamps == ["00", "06", "12", "18"]


def test_one_catch_up_poll_after_downtime():
    env = make(company(last_polled_at="2025-12-28T00:00:00Z"))
    run(env, lambda events: events.stop.set() if env.clock.monotonic() > HOUR else None)
    assert len(env.reader.calls) == 1


def test_catch_up_after_the_computer_slept():
    """Wall clock jumps eight hours while the monotonic clock hardly moves."""
    env = make(company(), clock=SleptClock())
    seen = []

    def hook(events):
        if len(events.wake.waits) == 10:
            env.clock.offset = timedelta(hours=8)
        seen.append(len(env.reader.calls))
        if len(env.reader.calls) == 2:
            events.stop.set()

    run(env, hook)
    assert env.clock.monotonic() < 15
    assert len(env.reader.calls) == 2


def test_wall_clock_set_back_does_not_stall_the_wait():
    env = make(company(), clock=SleptClock())

    def hook(events):
        if len(events.wake.waits) == 10:
            env.clock.offset = -timedelta(days=30)
        if len(env.reader.calls) == 2:
            events.stop.set()

    run(env, hook)
    assert env.clock.monotonic() <= 302


def test_stop_during_a_long_wait_is_seen_without_a_wake():
    env = make(company())

    def hook(events):
        if len(events.wake.waits) == 5:
            events.stop.set()

    wake = run(env, hook)
    assert len(wake.waits) == 5 and max(wake.waits) <= 1.0
    assert len(env.reader.calls) == 1


def test_stop_between_companies():
    env = make(company(1), company(2))
    stop = threading.Event()
    fetch = env.reader.fetch

    def fetch_then_stop(board_id, **kwargs):
        stop.set()
        return fetch(board_id, **kwargs)

    env.reader.fetch = fetch_then_stop
    env.poller.run_forever(stop, threading.Event(), threading.Event(), threading.Event())
    assert len(env.reader.calls) == 1
    # The stopped loop leaves no state behind for a later manual run.
    assert len(env.poller.run_once(force=True)) == 2


def test_real_thread_stops_promptly_on_wake():
    env = make()
    stop, wake = threading.Event(), threading.Event()
    thread = threading.Thread(target=env.poller.run_forever,
                              args=(stop, threading.Event(), wake, threading.Event()),
                              daemon=True)
    thread.start()
    stop.set()
    wake.set()
    thread.join(5)
    assert not thread.is_alive()


def test_paused_does_not_poll_until_resumed():
    env = make(company())

    def hook(events):
        waits = len(events.wake.waits)
        if waits == 400:
            assert env.reader.calls == []
            events.paused.clear()
        if waits > 400:
            events.stop.set()

    run(env, hook, paused=True, force=True)
    assert len(env.reader.calls) == 1


def test_force_and_wake_start_a_round():
    env = make(company(last_polled_at="2026-01-01T00:00:00Z"))

    def hook(events):
        waits = len(events.wake.waits)
        if waits == 1:
            assert env.reader.calls == []
            events.force.set()
        elif waits == 2:
            assert len(env.reader.calls) == 1
            env.watchlist.items[2] = company(2)
            events.wake.set()
        else:
            events.stop.set()

    run(env, hook)
    assert [c[0] for c in env.reader.calls] == ["board1", "board2"]


def test_loop_survives_a_failing_round():
    env = make(company())
    listing = env.watchlist.list_all
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("locked")
        return listing()

    env.watchlist.list_all = flaky
    run(env, lambda events: events.stop.set() if env.reader.calls else None)
    assert len(env.reader.calls) == 1
