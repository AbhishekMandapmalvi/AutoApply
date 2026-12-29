"""PostingsStore: upsert, state transitions, timing and thread safety (#140)."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import replace

import pytest

from db.connection import connect
from db.database import Database
from db.errors import NotFound
from db.postings_store import PostingsStore
from monitor.models import FeedResult, Platform, PollCounts, PostingRecord, ScoreResult

NOT_MODIFIED = FeedResult(not_modified=True)


def record(pid: str, **over) -> PostingRecord:
    base = PostingRecord(
        platform=Platform.GREENHOUSE, board_id="acme", posting_id=pid,
        title=f"Role {pid}", url=f"https://example.com/{pid}",
        apply_url=f"https://example.com/{pid}/apply",
    )
    return replace(base, **over)


def feed(*ids: str) -> FeedResult:
    return FeedResult(postings=tuple(record(i) for i in ids))


def at(n: int) -> str:
    return f"2026-01-01T{n // 60:02d}:{n % 60:02d}:00Z"


def add_company(path, name: str) -> int:
    with connect(path) as conn:
        cursor = conn.execute(
            "INSERT INTO watched_companies (name, status, created_at, updated_at)"
            " VALUES (?, 'supported', ?, ?)",
            (name, at(0), at(0)),
        )
        company_id = int(cursor.lastrowid or 0)
        # Checked once already, so that what a test's polls bring in is new.
        conn.execute("INSERT INTO app_kv (key, value) VALUES (?, 'before')",
                     (f"postings.last_poll.{company_id}",))
        return company_id


@pytest.fixture
def path(tmp_path):
    db = tmp_path / "t.db"
    Database(db)
    return db


@pytest.fixture
def company(path) -> int:
    return add_company(path, "Acme")


@pytest.fixture
def store(path) -> PostingsStore:
    return PostingsStore(path)


def poll(store, company, result, n, scores=None) -> PollCounts:
    return store.apply_poll(company, result, scores or {}, at(n))


def by_pid(store) -> dict:
    items, _ = store.list_page(limit=2000)
    return {p.record.posting_id: p for p in items}


# -- upsert -----------------------------------------------------------------

def test_insert_round_trips_every_field(store, company):
    full = record(
        "1", location="Remote", department="R&D", published_at=at(1), updated_at=at(2),
        description_text="text", salary_text="$1", remote=False,
    )
    counts = poll(store, company, FeedResult(postings=(full,)), 1,
                  {"1": ScoreResult(80, True)})

    assert counts == PollCounts(new=1, seen=1)
    posting = by_pid(store)["1"]
    assert posting == store.get(posting.id)
    assert posting.record == full
    assert (posting.company_id, posting.company_name) == (company, "Acme")
    assert (posting.first_seen_at, posting.last_seen_at, posting.closed_at) == (
        at(1), at(1), None)
    assert (posting.state, posting.decision) == ("new", "none")
    assert (posting.score, posting.matches, posting.skip_reason) == (80, True, None)


def test_upsert_is_idempotent(store, company):
    scores = {"1": ScoreResult(80, True), "2": ScoreResult(0, False, "blacklisted")}
    poll(store, company, feed("1", "2"), 1, scores)
    before = by_pid(store)

    for _ in range(2):
        assert poll(store, company, feed("1", "2"), 1, scores) == PollCounts(seen=2)
    assert by_pid(store) == before


def test_same_poll_applied_twice_adds_no_miss(store, company):
    poll(store, company, feed("1"), 1)
    for result in (feed(), feed(), NOT_MODIFIED):
        assert poll(store, company, result, 2).closed == 0
    assert by_pid(store)["1"].state == "new"
    assert poll(store, company, feed(), 3).closed == 1


def test_changed_posting_is_updated_and_keeps_first_seen(store, company):
    poll(store, company, feed("1"), 1, {"1": ScoreResult(80, True)})
    changed = FeedResult(postings=(record("1", title="Renamed"),))

    assert poll(store, company, changed, 2) == PollCounts(updated=1, seen=1)
    posting = by_pid(store)["1"]
    assert posting.record.title == "Renamed"
    assert (posting.first_seen_at, posting.last_seen_at) == (at(1), at(2))
    assert (posting.score, posting.matches) == (80, True)     # no score given: kept


def test_new_score_counts_as_an_update(store, company):
    poll(store, company, feed("1"), 1)
    counts = poll(store, company, feed("1"), 2, {"1": ScoreResult(90, True)})
    assert counts.updated == 1
    assert by_pid(store)["1"].score == 90


def test_duplicate_ids_in_one_feed_are_stored_once(store, company):
    assert poll(store, company, feed("1", "1"), 1) == PollCounts(new=1, seen=1)


def test_same_posting_id_on_another_board_is_another_row(store, path, company):
    other = add_company(path, "Other")
    poll(store, company, feed("1"), 1)
    poll(store, other, FeedResult(postings=(record("1", board_id="other"),)), 1)
    assert store.list_page()[1] == 2


def test_board_moved_to_another_entry_is_reassigned(store, path, company):
    other = add_company(path, "Other")
    poll(store, company, feed("1"), 1)
    assert poll(store, other, feed("1"), 2) == PollCounts(updated=1, seen=1)
    assert by_pid(store)["1"].company_id == other


def test_unknown_company_writes_nothing(store):
    with pytest.raises(NotFound):
        poll(store, 999, feed("1"), 1)
    assert store.list_page() == ([], 0)


def test_a_failing_row_rolls_the_whole_poll_back(store, company):
    bad = FeedResult(postings=(record("1"), record("2", title=None)))
    with pytest.raises(Exception, match="NOT NULL"):
        poll(store, company, bad, 1)
    assert store.list_page() == ([], 0)


# -- state transitions ------------------------------------------------------

def test_closes_only_after_two_consecutive_misses(store, company):
    poll(store, company, feed("1", "2"), 1)

    assert poll(store, company, feed("2"), 2).closed == 0
    assert by_pid(store)["1"].state == "new"
    assert poll(store, company, feed("2"), 3).closed == 1
    closed = by_pid(store)["1"]
    assert (closed.state, closed.closed_at, closed.last_seen_at) == ("closed", at(3), at(1))
    assert poll(store, company, feed("2"), 4).closed == 0
    assert by_pid(store)["1"].closed_at == at(3)


def test_a_list_that_may_be_cut_off_closes_nothing(store, company):
    poll(store, company, feed("a", "b"), 1)
    for n in (2, 3, 4):
        counts = poll(store, company, replace(feed("a"), partial=True), n)
        assert counts.closed == 0
    assert all(p.state != "closed" for p in store.list_page()[0])


def test_reappearing_between_misses_resets_the_count(store, company):
    poll(store, company, feed("1"), 1)
    for n, result in enumerate((feed(), feed("1"), feed(), feed("1"), feed()), start=2):
        assert poll(store, company, result, n).closed == 0
    assert by_pid(store)["1"].state == "new"


def test_failed_polls_in_between_close_nothing(store, company):
    """A failed poll never reaches the store, so it neither counts nor resets."""
    poll(store, company, feed("1"), 1)
    poll(store, company, feed(), 2)
    assert by_pid(store)["1"].state == "new"
    assert poll(store, company, feed(), 50).closed == 1


def test_not_modified_touches_present_rows_and_repeats_misses(store, company):
    poll(store, company, feed("1", "2"), 1)
    poll(store, company, feed("2"), 2)

    assert poll(store, company, NOT_MODIFIED, 3) == PollCounts(closed=1, seen=1)
    rows = by_pid(store)
    assert rows["1"].state == "closed"
    assert rows["2"].last_seen_at == at(3)
    assert poll(store, company, NOT_MODIFIED, 4) == PollCounts(seen=1)


def test_misses_only_affect_the_polled_company(store, path, company):
    other = add_company(path, "Other")
    poll(store, other, FeedResult(postings=(record("9", board_id="other"),)), 1)
    for n in (2, 3):
        poll(store, company, feed(), n)
    assert by_pid(store)["9"].state == "new"


def close(store, company, start: int) -> None:
    poll(store, company, feed(), start)
    poll(store, company, feed(), start + 1)


@pytest.mark.parametrize(("action", "state", "decision"), [
    (lambda store, pid: None, "new", "none"),
    (lambda store, pid: store.mark_seen([pid]), "seen", "none"),
    (lambda store, pid: store.set_decision(pid, "dismissed"), "seen", "dismissed"),
    (lambda store, pid: store.set_decision(pid, "applied"), "seen", "applied"),
])
def test_reopen_is_new_only_if_the_owner_never_handled_it(
    store, company, action, state, decision,
):
    poll(store, company, feed("1"), 1)
    action(store, by_pid(store)["1"].id)
    close(store, company, 2)

    assert poll(store, company, feed("1"), 4) == PollCounts(updated=1, seen=1)
    posting = by_pid(store)["1"]
    assert (posting.state, posting.decision, posting.closed_at) == (state, decision, None)
    assert posting.first_seen_at == at(1)
    assert store.new_count() == (1 if state == "new" else 0)


def test_seen_is_remembered_over_two_closures(store, company):
    poll(store, company, feed("1"), 1)
    store.mark_seen([by_pid(store)["1"].id])
    for start in (2, 5):
        close(store, company, start)
        poll(store, company, feed("1"), start + 2)
        assert by_pid(store)["1"].state == "seen"


@pytest.mark.parametrize("decisions", [["dismissed"], ["dismissed", "none"]])
def test_decision_on_a_closed_posting_keeps_it_from_returning_as_new(
    store, company, decisions,
):
    poll(store, company, feed("1"), 1)
    close(store, company, 2)
    pid = by_pid(store)["1"].id
    for decision in decisions:
        assert store.set_decision(pid, decision).state == "closed"
    poll(store, company, feed("1"), 4)
    assert store.get(pid).state == "seen"


def test_reopened_posting_needs_two_new_misses(store, company):
    poll(store, company, feed("1"), 1)
    close(store, company, 2)
    poll(store, company, feed("1"), 4)
    assert poll(store, company, feed(), 5).closed == 0


def test_mark_seen(store, company):
    poll(store, company, feed("1", "2", "3"), 1)
    rows = by_pid(store)
    close_ids = [rows["1"].id, rows["2"].id]

    assert store.mark_seen([*close_ids, *close_ids, 999, -1, 2**70]) == 2
    assert store.mark_seen(close_ids) == 0
    assert store.mark_seen([]) == 0
    assert store.new_count() == 1


def test_mark_seen_handles_more_ids_than_one_statement(store, company):
    poll(store, company, feed(*map(str, range(1200))), 1)
    ids = [p.id for p in store.list_page(limit=2000)[0]]
    assert store.mark_seen(ids) == 1200


def test_applied_is_final(store, company):
    poll(store, company, feed("1"), 1)
    pid = by_pid(store)["1"].id
    store.set_decision(pid, "applied")
    for decision in ("dismissed", "none", "applied"):
        assert store.set_decision(pid, decision).decision == "applied"


def test_dismiss_and_restore(store, company):
    poll(store, company, feed("1"), 1)
    pid = by_pid(store)["1"].id
    assert store.set_decision(pid, "dismissed").decision == "dismissed"
    restored = store.set_decision(pid, "none")
    assert (restored.decision, restored.state) == ("none", "seen")


def test_errors(store):
    for call in (lambda: store.get(1), lambda: store.get(2**70),
                 lambda: store.set_decision(1, "none"),
                 lambda: store.set_decision(2**70, "none")):
        with pytest.raises(NotFound):
            call()
    with pytest.raises(ValueError, match="unknown decision"):
        store.set_decision(1, "maybe")


# -- queries ----------------------------------------------------------------

def test_list_page_filters_orders_and_pages(store, path, company):
    other = add_company(path, "Other")
    poll(store, company, feed("1"), 1, {"1": ScoreResult(90, True)})
    poll(store, company, feed("1", "2"), 2)
    poll(store, other, FeedResult(postings=(record("3", board_id="other"),)), 3,
         {"3": ScoreResult(90, True)})
    rows = by_pid(store)
    store.set_decision(rows["2"].id, "dismissed")

    def ids(**filters):
        items, total = store.list_page(**filters)
        assert total == len(items)
        return [p.record.posting_id for p in items]

    assert ids() == ["3", "2", "1"]
    assert ids(matching=True) == ["3", "1"]
    assert ids(matching=False) == ["2"]
    assert ids(state="new") == ["3", "1"]
    assert ids(decision="dismissed") == ["2"]
    assert ids(company_id=other) == ["3"]
    page, total = store.list_page(limit=1, offset=1)
    assert ([p.record.posting_id for p in page], total) == (["2"], 3)
    assert store.list_page(offset=2**70) == ([], 3)


def test_list_actionable(store, company):
    scores = {i: ScoreResult(90, True) for i in ("1", "2", "3")}
    poll(store, company, feed("1", "2", "3", "4"), 1, scores)
    store.set_decision(by_pid(store)["2"].id, "dismissed")
    for n in (2, 3):
        poll(store, company, feed("1", "2", "4"), n, scores)
    assert [p.record.posting_id for p in store.list_actionable()] == ["1"]


def test_900_postings_upsert_in_one_transaction(store, company, capsys):
    records = tuple(record(str(i), description_text="x" * 8000) for i in range(900))
    result = FeedResult(postings=records)
    scores = {r.posting_id: ScoreResult(50, False) for r in records}

    timings = {}
    for label, n, payload in (("insert", 1, result), ("unchanged", 2, result),
                              ("not_modified", 3, NOT_MODIFIED), ("miss", 4, FeedResult()),
                              ("close", 5, FeedResult())):
        start = time.perf_counter()
        counts = poll(store, company, payload, n, scores)
        timings[label] = time.perf_counter() - start
    with capsys.disabled():
        print("\n900 postings, seconds:",
              ", ".join(f"{k}={v:.3f}" for k, v in timings.items()))

    assert counts.closed == 900
    assert max(timings.values()) < 5.0       # generous: the machine is shared


# -- thread safety ----------------------------------------------------------

@pytest.fixture
def cheap_connections(monkeypatch):
    """One connection per thread and no fsync. Opening and syncing a database
    takes milliseconds, too slow for 10,000 calls; the threads still contend for
    the one database through separate connections."""
    local = threading.local()
    opened: list[sqlite3.Connection] = []

    @contextmanager
    def reuse(db_path):
        conn = getattr(local, "conn", None)
        if conn is None:
            conn = local.conn = sqlite3.connect(db_path, check_same_thread=False)
            opened.append(conn)
            conn.row_factory = sqlite3.Row
            for pragma in ("busy_timeout=5000", "foreign_keys=ON", "synchronous=OFF"):
                conn.execute(f"PRAGMA {pragma}")
        with conn:
            yield conn

    monkeypatch.setattr("db.postings_store.connect", reuse)
    yield
    for conn in opened:
        conn.close()


@pytest.mark.parametrize(("connections", "iterations"), [
    ("real", 20), ("cheap", 1000),
])
def test_thread_safety_10_threads(request, store, company, connections, iterations):
    if connections == "cheap":
        request.getfixturevalue("cheap_connections")
    ids = [str(i) for i in range(20)]
    poll(store, company, feed(*ids), 0)
    rows = [p.id for p in store.list_page()[0]]
    errors: list[BaseException] = []
    barrier = threading.Barrier(10)

    def work(worker: int) -> None:
        try:
            barrier.wait(30)
            for i in range(iterations):
                row = rows[(worker + i) % len(rows)]
                if i % 100 == 0:
                    poll(store, company, feed(*ids, f"w{worker}"), worker * 1000 + i + 1)
                elif i % 4 == 0:
                    store.mark_seen([row])
                elif i % 4 == 1:
                    store.set_decision(row, "dismissed" if i % 8 == 1 else "none")
                elif i % 4 == 2:
                    store.get(row)
                else:
                    store.new_count()
        except BaseException as e:  # reported by the main thread
            errors.append(e)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, errors[:3]
    items, total = store.list_page(limit=2000)
    assert total == 30      # 20 shared postings and one per thread, no duplicates
    assert {p.record.posting_id for p in items} == {*ids, *(f"w{n}" for n in range(10))}
