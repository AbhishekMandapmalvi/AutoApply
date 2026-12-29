"""Newest published first, and what counts as "new" (#206)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from applyflow.models import ItemState, NewQueueItem
from db.connection import connect
from db.database import Database
from db.postings_store import PostingsStore
from db.queue_store import QueueStore
from monitor.models import FeedResult, Platform, PostingRecord, ScoreResult

AT = "2026-01-01T00:00:00Z"


def record(pid: str, published: str | None = None) -> PostingRecord:
    return PostingRecord(
        platform=Platform.LEVER, board_id="acme", posting_id=pid, title=f"Role {pid}",
        url=f"https://example.com/{pid}", apply_url=f"https://example.com/{pid}/apply",
        published_at=published,
    )


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with connect(path) as conn:
        company = conn.execute(
            "INSERT INTO watched_companies (name, status, created_at, updated_at)"
            " VALUES ('Acme', 'supported', ?, ?)", (AT, AT)).lastrowid
    store = PostingsStore(path)

    def poll(at, *records):
        store.apply_poll(company, FeedResult(postings=records),
                         {r.posting_id: ScoreResult(90, True) for r in records}, at)

    return SimpleNamespace(path=path, company=company, store=store, poll=poll)


def jobs(env, **filters):
    return [p.record.posting_id for p in env.store.list_page(**filters)[0]]


def test_newest_publication_first_across_offsets_and_without_a_date(env):
    env.poll("2026-03-01T00:00:00Z",
             record("old", "2025-01-01T00:00:00Z"),
             record("early", "2026-02-01T10:00:00+05:00"),
             record("late", "2026-02-01T09:00:00-05:00"),
             record("undated"),
             record("garbled", "soon"))
    order = jobs(env)
    assert order[:2] in (["undated", "garbled"], ["garbled", "undated"])  # first seen
    assert order[2:] == ["late", "early", "old"]
    assert jobs(env, state="open") == order
    assert [p.record.posting_id for p in env.store.list_actionable()] == order


def test_only_what_appears_after_the_first_check_is_new(env):
    env.poll("2026-01-01T00:00:00Z", record("a"), record("b"))
    assert env.store.new_count() == 0
    env.poll("2026-01-02T00:00:00Z", record("a"), record("b"), record("c"))
    assert jobs(env, state="new") == ["c"]
    assert env.store.new_count() == 1


def queue_up(env, queue):
    for posting in env.store.list_page()[0]:
        queue.enqueue(NewQueueItem(
            posting_id=posting.id, company_id=env.company, platform="lever",
            board_id="acme", external_id=posting.record.posting_id, company="Acme",
            title=posting.record.title, apply_url=posting.record.apply_url))
    return {i.external_id: i for i in queue.list_items()}


def test_the_queue_follows_publication_not_arrival(env):
    env.poll(AT, record("old", "2025-01-01T00:00:00Z"), record("new", "2026-01-01T00:00:00Z"),
             record("mid", "2025-06-01T00:00:00Z"))
    queue = QueueStore(env.path)
    queue_up(env, queue)
    assert [i.external_id for i in queue.list_items()] == ["new", "mid", "old"]
    assert queue.next_prepared().external_id == "new"
