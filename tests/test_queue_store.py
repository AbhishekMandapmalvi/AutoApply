"""Queue store: every state pair, evidence, duplicates, crash recovery, threads."""

from __future__ import annotations

import random
import sqlite3
import subprocess
import sys
import textwrap
import threading
from contextlib import contextmanager
from dataclasses import replace
from itertools import product
from pathlib import Path

import pytest

from applyflow.models import ACTIVE_STATES, ItemState, NewQueueItem
from applyflow.states import (
    TRANSITIONS,
    EvidenceRequired,
    InvalidTransition,
    can_transition,
)
from db.connection import connect, utcnow
from db.database import Database
from db.errors import NotFound
from db.queue_store import QueueStore

ROOT = Path(__file__).resolve().parent.parent
NEW = NewQueueItem(
    posting_id=None, company_id=None, platform="greenhouse", board_id="acme",
    external_id="1", company="Acme", title="Role", apply_url="https://example.com/1",
)
S = ItemState


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    return path


@pytest.fixture
def store(db_path):
    return QueueStore(db_path)


def add(store, external_id="1"):
    return store.enqueue(replace(NEW, external_id=external_id))[0]


def add_evidence(db_path, queue_id):
    with connect(db_path) as conn:
        return conn.execute(
            "INSERT INTO evidence (queue_id, kind, captured_at) "
            "VALUES (?, 'owner_statement', ?)", (queue_id, utcnow())).lastrowid


def add_application(db_path, status="applied", external_id="1"):
    with connect(db_path) as conn:
        return conn.execute(
            "INSERT INTO applications (external_id, platform, job_title, company, "
            "apply_url, match_score, status) VALUES (?, 'greenhouse', 'Role', 'Acme', "
            "'https://example.com/1', 0, ?)", (external_id, status)).lastrowid


def force(db_path, item_id, state):
    """Put an item in a state directly; 'applied' needs evidence even here."""
    if state == S.APPLIED:
        add_evidence(db_path, item_id)
    with connect(db_path) as conn:
        conn.execute("UPDATE application_queue SET state = ? WHERE id = ?",
                     (state.value, item_id))


# -- every pair ---------------------------------------------------------------

@pytest.mark.parametrize(("current", "new"), list(product(S, S)))
def test_every_pair(store, db_path, current, new):
    item = add(store)
    force(db_path, item.id, current)
    before = store.get(item.id)

    if new == S.APPLIED:
        with pytest.raises(EvidenceRequired):
            store.transition(item.id, new)
        assert store.get(item.id) == before
        evidence = add_evidence(db_path, item.id)
        act = lambda: store.mark_applied(item.id, evidence, None)  # noqa: E731
    else:
        act = lambda: store.transition(item.id, new)  # noqa: E731

    # An item forced to 'applied' carries evidence, but has no way out anyway.
    if can_transition(current, new):
        assert act().state == new
        assert store.get(item.id).state == new
    else:
        with pytest.raises(InvalidTransition):
            act()
        assert store.get(item.id) == before


# -- evidence -----------------------------------------------------------------

@pytest.mark.parametrize("current", [S.SUBMITTED, S.UNKNOWN, S.FAILED])
def test_mark_applied_needs_this_items_evidence(store, db_path, current):
    item, other = add(store), add(store, "2")
    force(db_path, item.id, current)
    others = add_evidence(db_path, other.id)
    for evidence_id in (others, 999):
        with pytest.raises(EvidenceRequired):
            store.mark_applied(item.id, evidence_id, None)
    assert store.get(item.id).state == current


def test_mark_applied_records_the_application(store, db_path):
    item = add(store)
    force(db_path, item.id, S.SUBMITTED)
    application = add_application(db_path)
    done = store.mark_applied(item.id, add_evidence(db_path, item.id), application)
    assert (done.state, done.application_id, done.reason_code) == (
        S.APPLIED, application, None)
    with pytest.raises(InvalidTransition):
        store.mark_applied(item.id, 1, application)


def test_database_refuses_applied_without_evidence(store, db_path):
    item = add(store)
    with pytest.raises(sqlite3.IntegrityError, match="applied requires evidence"):
        with connect(db_path) as conn:
            conn.execute("UPDATE application_queue SET state = 'applied' WHERE id = ?",
                         (item.id,))
    assert store.get(item.id).state == S.PREPARED


# -- reading and writing ------------------------------------------------------

def test_enqueue_is_idempotent(store):
    first, created = store.enqueue(NEW)
    again, created_again = store.enqueue(replace(NEW, title="Changed"))
    assert created and not created_again
    assert again == first and len(store.list_items()) == 1
    assert store.enqueue(replace(NEW, board_id="other"))[1]


def test_new_item_defaults(store):
    item = add(store)
    assert (item.state, item.attempts, item.unfilled, item.company) == (
        S.PREPARED, 0, (), "Acme")
    assert item.created_at == item.updated_at != ""


@pytest.mark.parametrize("call", [
    lambda s: s.get(5),
    lambda s: s.transition(5, S.PREPARING),
    lambda s: s.mark_applied(5, 1, None),
])
def test_unknown_id(store, call):
    with pytest.raises(NotFound):
        call(store)


def test_list_counts_active_and_next(store):
    assert (store.active(), store.next_prepared()) == (None, None)
    a, b, c = (add(store, n) for n in "abc")
    assert store.counts() == {**{s.value: 0 for s in S}, "prepared": 3}
    assert store.next_prepared().id == a.id
    store.transition(a.id, S.PREPARING)
    assert store.active().id == a.id
    assert store.next_prepared().id == b.id
    assert [i.id for i in store.list_items()] == [a.id, b.id, c.id]
    assert [i.id for i in store.list_items([S.PREPARED])] == [b.id, c.id]
    assert store.list_items([]) == []


UNFILLED = [{"field_name": "q1", "label": "Why"}]


def ready(store, **details):
    item = add(store)
    store.transition(item.id, S.PREPARING)
    return store.transition(item.id, S.READY, **details)


def test_reason_is_cleared_by_none(store):
    item = ready(store, reason_code="incomplete", reason_detail="one field")
    assert (item.reason_code, item.reason_detail) == ("incomplete", "one field")
    after = store.transition(item.id, S.SUBMITTED, reason_code=None)
    assert (after.reason_code, after.reason_detail) == (None, None)


def test_human_check_is_cleared_by_none(store):
    item = ready(store, human_check="widget")
    assert item.human_check == "widget"
    assert store.transition(item.id, S.SUBMITTED, human_check=None).human_check is None


def test_unfilled_is_kept_when_not_given(store):
    item = ready(store, unfilled=UNFILLED)
    for new in (S.SUBMITTED, S.FAILED, S.PREPARED, S.PREPARING):
        assert store.transition(item.id, new).unfilled == tuple(UNFILLED)


@pytest.mark.parametrize("given", [(), [{"field_name": "q2", "label": "When"}]])
def test_unfilled_is_replaced_when_given(store, given):
    item = ready(store, unfilled=UNFILLED)
    after = store.transition(item.id, S.PREPARED, unfilled=given)
    assert after.unfilled == tuple(given)


def test_submitted_by_and_attempts(store):
    item = ready(store)
    store.transition(item.id, S.SUBMITTED, submitted_by="app")
    assert store.transition(item.id, S.FAILED).submitted_by == "app"
    assert store.transition(item.id, S.PREPARED).submitted_by is None
    assert store.transition(item.id, S.PREPARING).attempts == 2


# -- never twice --------------------------------------------------------------

@pytest.mark.parametrize("active", ACTIVE_STATES)
def test_only_one_item_active(store, db_path, active):
    first, second = add(store), add(store, "2")
    force(db_path, first.id, active)
    with pytest.raises(InvalidTransition, match="another item"):
        store.transition(second.id, S.PREPARING)
    with pytest.raises(sqlite3.IntegrityError):
        force(db_path, second.id, S.READY)


@pytest.mark.parametrize(("status", "opens"), [
    ("applied", False), ("interview", False),
    ("failed", True), ("unknown", True), ("error", True),
])
def test_applied_posting_is_not_opened(store, db_path, status, opens):
    item = add(store)
    add_application(db_path, status)
    if opens:
        assert store.next_prepared().id == item.id
        assert store.transition(item.id, S.PREPARING).state == S.PREPARING
    else:
        assert store.next_prepared() is None
        with pytest.raises(InvalidTransition, match="already applied"):
            store.transition(item.id, S.PREPARING)
        assert store.transition(item.id, S.DISMISSED).state == S.DISMISSED


@pytest.mark.parametrize("current", [S.UNKNOWN, S.FAILED, S.DISMISSED])
def test_item_with_evidence_is_not_retried(store, db_path, current):
    item = add(store)
    force(db_path, item.id, current)
    add_evidence(db_path, item.id)
    with pytest.raises(InvalidTransition, match="evidence"):
        store.transition(item.id, S.PREPARED)


def test_requeued_item_with_evidence_is_not_opened(store, db_path):
    item = add(store)
    add_evidence(db_path, item.id)
    assert store.next_prepared() is None
    with pytest.raises(InvalidTransition, match="evidence"):
        store.transition(item.id, S.PREPARING)


@pytest.mark.parametrize("state", [S.READY, S.SUBMITTED, S.UNKNOWN, S.APPLIED])
def test_enqueue_never_resets_a_sent_item(store, db_path, state):
    item = add(store)
    force(db_path, item.id, state)
    again, created = store.enqueue(NEW)
    assert not created and again.state == state


# -- crash recovery -----------------------------------------------------------

RECOVERED = {S.PREPARING: S.PREPARED, S.READY: S.UNKNOWN, S.SUBMITTED: S.UNKNOWN,
             S.NEEDS_SIGNIN: S.PREPARED}


@pytest.mark.parametrize("state", list(S))
def test_recover_every_state(store, db_path, state):
    item = add(store)
    force(db_path, item.id, state)
    assert store.recover() == (1 if state in RECOVERED else 0)
    after = store.get(item.id)
    assert after.state == RECOVERED.get(state, state)
    if RECOVERED.get(state) == S.UNKNOWN:
        assert after.reason_code == "restarted"
    assert store.recover() == 0
    assert store.active() is None


def crash_after(db_path, code):
    """Run code against the store in a process that dies without any cleanup."""
    script = textwrap.dedent("""
        import os, sys
        from pathlib import Path
        from applyflow.models import ItemState as S
        from db.queue_store import QueueStore
        store = QueueStore(Path(sys.argv[1]))
    """) + textwrap.dedent(code) + "\nos._exit(7)\n"
    done = subprocess.run([sys.executable, "-c", script, str(db_path)], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 7, done.stderr


def test_killed_after_submit_is_never_silently_requeued(store, db_path):
    item = add(store)
    crash_after(db_path, f"""
        store.transition({item.id}, S.PREPARING)
        store.transition({item.id}, S.READY)
        store.transition({item.id}, S.SUBMITTED, submitted_by="owner")
    """)
    assert store.recover() == 1
    after = store.get(item.id)
    assert (after.state, after.submitted_by, after.attempts) == (S.UNKNOWN, "owner", 1)
    assert store.next_prepared() is None
    with pytest.raises(InvalidTransition):
        store.transition(item.id, S.PREPARING)


def test_killed_inside_a_transaction_changes_nothing(store, db_path):
    item = add(store)
    force(db_path, item.id, S.SUBMITTED)
    crash_after(db_path, f"""
        with store._write() as conn:
            conn.execute("UPDATE application_queue SET state='unknown' WHERE id={item.id}")
            os._exit(7)
    """)
    assert store.get(item.id).state == S.SUBMITTED


@pytest.mark.parametrize("written", [add_evidence, add_application])
def test_crash_between_proof_and_applied(store, db_path, written):
    """Restart finds the item unknown; it can be recorded but never sent again."""
    item = add(store)
    force(db_path, item.id, S.SUBMITTED)
    if written is add_evidence:
        add_evidence(db_path, item.id)
    else:
        add_application(db_path)
    store.recover()
    if written is add_application:
        store.transition(item.id, S.PREPARED)
    with pytest.raises(InvalidTransition):
        store.transition(item.id, S.PREPARED if written is add_evidence
                         else S.PREPARING)
    if written is add_evidence:
        assert store.mark_applied(item.id, 1, None).state == S.APPLIED


# -- threads ------------------------------------------------------------------

def run_threads(target, n):
    errors = []

    def guarded(i):
        try:
            target(i)
        except Exception as e:  # reported to the test below
            errors.append(e)

    threads = [threading.Thread(target=guarded, args=(i,)) for i in range(n)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []


def test_one_winner_when_racing_to_submit(db_path, store):
    item = add(store)
    force(db_path, item.id, S.READY)
    barrier, won = threading.Barrier(10), []

    def submit(_):
        barrier.wait()
        try:
            won.append(QueueStore(db_path).transition(item.id, S.SUBMITTED))
        except InvalidTransition:
            pass

    run_threads(submit, 10)
    assert len(won) == 1


def test_thread_safety(db_path, store, monkeypatch):
    """10 threads x 1000 iterations over the same few postings."""

    local, opened_connections = threading.local(), []

    @contextmanager
    def reused(path):
        # One connection per thread, no fsync: same transactions and locking, but
        # not minutes spent opening and syncing on a busy machine.
        if not hasattr(local, "conn"):
            local.conn = sqlite3.connect(path, check_same_thread=False)
            local.conn.row_factory = sqlite3.Row
            local.conn.execute("PRAGMA busy_timeout=5000")
            local.conn.execute("PRAGMA synchronous=OFF")
            opened_connections.append(local.conn)
        with local.conn:
            yield local.conn

    monkeypatch.setattr("db.queue_store.connect", reused)
    keys = [str(n) for n in range(5)]
    for key in keys:
        add(store, key)
    opened, most_active = [], []
    targets = [s for s in S if s != S.APPLIED]

    def work(seed):
        rng = random.Random(seed)
        mine = QueueStore(db_path)
        state = {}
        for _ in range(1000):
            item_id = rng.randrange(1, 6)
            current = state.get(item_id, S.PREPARED)
            # Mostly plausible moves from a possibly stale view, some nonsense.
            choices = [s for s in TRANSITIONS[current] if s != S.APPLIED]
            new = rng.choice(choices if choices and rng.random() < 0.8 else targets)
            try:
                state[item_id] = mine.transition(item_id, new).state
                if new == S.PREPARING:
                    opened.append(item_id)
            except InvalidTransition:
                if rng.random() < 0.5:
                    state[item_id] = mine.get(item_id).state
            if rng.random() < 0.05:
                assert not mine.enqueue(replace(NEW, external_id=rng.choice(keys)))[1]
                counts = mine.counts()
                most_active.append(sum(counts[s.value] for s in ACTIVE_STATES))

    run_threads(work, 10)
    items = store.list_items()
    for conn in opened_connections:
        conn.close()
    assert len(items) == len(keys)
    assert max(most_active) <= 1
    assert opened and sum(i.attempts for i in items) == len(opened)
