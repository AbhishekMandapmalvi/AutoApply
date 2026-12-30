"""Application queue store (SAD 5.7). State changes are atomic check-and-set."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from applyflow.models import ACTIVE_STATES, ItemState, NewQueueItem, QueueItem
from applyflow.states import EvidenceRequired, InvalidTransition, check_transition
from db.connection import connect, utcnow
from db.errors import NotFound

logger = logging.getLogger(__name__)

# Threads of this process take turns here rather than in SQLite's sleep-and-retry
# busy handler, which is slow and can starve a writer.
_WRITE_LOCK = threading.Lock()

# A posting that was already applied to (by any route) must not be opened again.
_HAS_APPLICATION = """EXISTS (SELECT 1 FROM applications a
    WHERE a.external_id = application_queue.external_id
      AND a.platform = application_queue.platform
      AND a.status NOT IN ('failed', 'unknown', 'error'))"""
# Evidence without state 'applied' means a crash hit between the two writes.
_HAS_EVIDENCE = """EXISTS (SELECT 1 FROM evidence e
    WHERE e.queue_id = application_queue.id)"""

# Waiting items: newest publication first (first seen, then queued, stand in).
# Applied ones: the latest application first.
_NEWEST_FIRST = """CASE state WHEN 'applied' THEN datetime(updated_at) ELSE COALESCE(
    (SELECT COALESCE(datetime(p.published_at), datetime(p.first_seen_at))
       FROM postings p WHERE p.id = application_queue.posting_id),
    datetime(created_at)) END DESC, id"""

_ACTIVE_SQL = f"state IN ({', '.join(repr(s.value) for s in ACTIVE_STATES)})"


def _item(row: sqlite3.Row) -> QueueItem:
    data = dict(row)
    data["state"] = ItemState(data["state"])
    data["unfilled"] = tuple(json.loads(data.pop("unfilled_json")))
    return QueueItem(**data)


def _fetch(conn: sqlite3.Connection, item_id: int) -> QueueItem:
    row = conn.execute("SELECT * FROM application_queue WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise NotFound(f"queue item {item_id}")
    return _item(row)


def _matches(conn: sqlite3.Connection, item_id: int, condition: str) -> bool:
    sql = f"SELECT 1 FROM application_queue WHERE id = ? AND ({condition})"  # noqa: S608
    return conn.execute(sql, (item_id,)).fetchone() is not None


class QueueStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """One transaction holding the write lock from the first read on."""
        with _WRITE_LOCK, connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def enqueue(self, new: NewQueueItem) -> tuple[QueueItem, bool]:
        """Idempotent on (platform, board_id, external_id): (item, created)."""
        now = utcnow()
        key = (new.platform, new.board_id, new.external_id)
        with self._write() as conn:
            created = conn.execute(
                """INSERT INTO application_queue (posting_id, company_id, platform,
                       board_id, external_id, company, title, apply_url,
                       created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (platform, board_id, external_id) DO NOTHING""",
                (new.posting_id, new.company_id, *key, new.company, new.title,
                 new.apply_url, now, now),
            ).rowcount == 1
            row = conn.execute(
                "SELECT * FROM application_queue "
                "WHERE platform = ? AND board_id = ? AND external_id = ?", key,
            ).fetchone()
        item = _item(row)
        if created:
            logger.info("Queued item %s", item.id)
        return item, created

    def get(self, item_id: int) -> QueueItem:                      # NotFound
        with connect(self.db_path) as conn:
            return _fetch(conn, item_id)

    def list_items(self, states: Sequence[ItemState] | None = None) -> list[QueueItem]:
        """Newest publication first; applied items by when they were applied."""
        where: str = ""
        params: tuple[str, ...] = ()
        if states is not None:
            params = tuple(ItemState(s).value for s in states)
            where = f"WHERE state IN ({', '.join('?' * len(params))})"
        sql = f"SELECT * FROM application_queue {where} ORDER BY {_NEWEST_FIRST}"  # noqa: S608
        with connect(self.db_path) as conn:
            return [_item(row) for row in conn.execute(sql, params)]

    def active(self) -> QueueItem | None:
        sql = f"SELECT * FROM application_queue WHERE {_ACTIVE_SQL}"  # noqa: S608
        with connect(self.db_path) as conn:
            row = conn.execute(sql).fetchone()
        return _item(row) if row else None

    def next_prepared(
        self, wanted: Callable[[QueueItem], bool] | None = None,
        rank: Mapping[int, int] | None = None,
    ) -> QueueItem | None:
        """The prepared item that may still be opened (and is `wanted`) with the highest
        `rank`; the newest published of equals."""
        sql = (
            "SELECT * FROM application_queue WHERE state = 'prepared' "  # noqa: S608
            f"AND NOT {_HAS_APPLICATION} AND NOT {_HAS_EVIDENCE} "
            f"ORDER BY {_NEWEST_FIRST}"
        )
        with connect(self.db_path) as conn:
            items = sorted((_item(row) for row in conn.execute(sql)),
                           key=lambda i: -(rank or {}).get(i.id, 0))
            return next((i for i in items if wanted is None or wanted(i)), None)

    def prepared_ids(self) -> set[int]:
        with connect(self.db_path) as conn:
            return {row["id"] for row in conn.execute(
                "SELECT id FROM application_queue WHERE state = 'prepared'")}

    def counts(self) -> dict[str, int]:             # every state, zero included
        result = {state.value: 0 for state in ItemState}
        with connect(self.db_path) as conn:
            for state, n in conn.execute(
                    "SELECT state, COUNT(*) FROM application_queue GROUP BY state"):
                result[state] = n
        return result

    def transition(self, item_id: int, new: ItemState, *, reason_code: str | None = None,
                   reason_detail: str | None = None, unfilled: Sequence[dict] | None = None,
                   human_check: str | None = None,
                   submitted_by: str | None = None) -> QueueItem:
        """Atomic check-and-set. new=APPLIED raises EvidenceRequired. PREPARING
        increments attempts. A second active item raises InvalidTransition.

        reason_code, reason_detail and human_check are replaced on every change,
        so None clears them. unfilled is kept when None and replaced otherwise
        (pass () to clear). submitted_by is kept when None and cleared when the
        item goes back to prepared or preparing.
        An item with evidence is never reopened or retried, and one whose posting
        already has an application is never opened.
        """
        if new == ItemState.APPLIED:
            raise EvidenceRequired("use mark_applied")
        with self._write() as conn:
            current = _fetch(conn, item_id)
            check_transition(current.state, new)
            if new in ACTIVE_STATES:
                busy = conn.execute(
                    f"SELECT 1 FROM application_queue WHERE {_ACTIVE_SQL} "  # noqa: S608
                    "AND id <> ?", (item_id,)).fetchone()
                if busy:
                    raise InvalidTransition("another item is active")
            if new == ItemState.PREPARING and _matches(conn, item_id, _HAS_APPLICATION):
                raise InvalidTransition("posting already applied to")
            retried = new == ItemState.PREPARED and current.state in (
                ItemState.UNKNOWN, ItemState.FAILED, ItemState.DISMISSED)
            if (new == ItemState.PREPARING or retried) and _matches(
                    conn, item_id, _HAS_EVIDENCE):
                raise InvalidTransition("item has evidence of an application")

            values: dict[str, object] = {
                "state": ItemState(new).value,
                "reason_code": reason_code,
                "reason_detail": reason_detail,
                "human_check": human_check,
                "updated_at": utcnow(),
            }
            if new in (ItemState.PREPARED, ItemState.PREPARING):
                values["submitted_by"] = None
            if unfilled is not None:
                values["unfilled_json"] = json.dumps(list(unfilled))
            if submitted_by is not None:
                values["submitted_by"] = submitted_by
            if new == ItemState.PREPARING:
                values["attempts"] = current.attempts + 1
            columns = ", ".join(f"{name} = ?" for name in values)
            conn.execute(
                f"UPDATE application_queue SET {columns} WHERE id = ?",  # noqa: S608
                (*values.values(), item_id))
            item = _fetch(conn, item_id)
        logger.info("Queue item %s: %s -> %s", item_id, current.state, item.state)
        return item

    def set_limit_override(self, item_id: int) -> QueueItem:           # NotFound
        with self._write() as conn:
            _fetch(conn, item_id)
            conn.execute(
                "UPDATE application_queue SET limit_override = 1, updated_at = ? "
                "WHERE id = ?", (utcnow(), item_id))
            item = _fetch(conn, item_id)
        logger.info("Queue item %s: company limit overridden by the owner", item_id)
        return item

    def mark_applied(self, item_id: int, evidence_id: int,
                     application_id: int | None) -> QueueItem:
        """EvidenceRequired unless that evidence row belongs to this item."""
        with self._write() as conn:
            current = _fetch(conn, item_id)
            check_transition(current.state, ItemState.APPLIED)
            if not conn.execute(
                    "SELECT 1 FROM evidence WHERE id = ? AND queue_id = ?",
                    (evidence_id, item_id)).fetchone():
                raise EvidenceRequired(f"no such evidence for queue item {item_id}")
            conn.execute(
                """UPDATE application_queue SET state = 'applied', reason_code = NULL,
                       reason_detail = NULL,
                       application_id = COALESCE(?, application_id), updated_at = ?
                   WHERE id = ?""",
                (application_id, utcnow(), item_id))
            item = _fetch(conn, item_id)
        logger.info("Queue item %s: %s -> applied", item_id, current.state)
        return item

    def recover(self) -> int:
        """preparing->prepared; ready, submitted->unknown (reason 'restarted').
        needs_signin (older versions, for forms the app no longer fills)->prepared."""
        now = utcnow()
        with self._write() as conn:
            requeued = conn.execute(
                """UPDATE application_queue SET state = 'prepared', reason_code = NULL,
                       reason_detail = NULL, unfilled_json = '[]', human_check = NULL,
                       submitted_by = NULL, updated_at = ?
                   WHERE state IN ('preparing', 'needs_signin')""", (now,)).rowcount
            unknown = conn.execute(
                """UPDATE application_queue SET state = 'unknown',
                       reason_code = 'restarted', reason_detail = NULL, updated_at = ?
                   WHERE state IN ('ready', 'submitted')""", (now,)).rowcount
        if requeued or unknown:
            logger.info("Recovered queue: %s requeued, %s unknown", requeued, unknown)
        return requeued + unknown
