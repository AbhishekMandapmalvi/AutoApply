"""Postings found on watched boards (SAD-TASK-032 sections 4 and 5.3).

A posting is keyed by platform, board and posting id. ``state`` is new, seen or
closed; ``decision`` is what the owner did with it (none, dismissed, applied).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from db.connection import connect
from db.errors import NotFound
from db.postings_search import JobFilter, PostingsSearch
from monitor.models import (
    FeedResult,
    Platform,
    PollCounts,
    Posting,
    PostingRecord,
    ScoreResult,
)

logger = logging.getLogger(__name__)

CLOSE_AFTER_MISSES = 2

STATES = ("new", "seen", "closed")
# Newest publication first; first seen stands in for a missing or unreadable date.
# datetime() puts the feeds' different offsets on one scale.
NEWEST_FIRST = "COALESCE(datetime(p.published_at), datetime(p.first_seen_at)) DESC, p.id DESC"
DECISIONS = ("none", "dismissed", "applied")

# A closed row has no column that says whether the owner had already seen it, and
# its missed_polls no longer counts anything. So it is CLOSE_AFTER_MISSES for a
# posting that closed unseen and this value for one the owner had seen or decided
# on. That decides whether a reappearing posting comes back as 'new' or 'seen'.
_CLOSED_HANDLED = CLOSE_AFTER_MISSES + 1

_MAX_ID = 2**63 - 1              # larger values overflow SQLite
_ID_CHUNK = 500                  # stays below SQLite's bound-parameter limit
_LAST_POLL_KEY = "postings.last_poll.{}"
_FILTER_KEY = "postings.filter"

# Columns taken from the feed, in the order of _record_values().
_FEED_COLUMNS = (
    "title", "location", "department", "url", "apply_url", "description_text",
    "salary_text", "remote", "published_at", "updated_at",
)
_SCORE_COLUMNS = ("score", "matches", "skip_reason")
_DATA_COLUMNS = ("company_id", *_FEED_COLUMNS, *_SCORE_COLUMNS)

_INSERT = (
    f"INSERT INTO postings (platform, board_id, posting_id, {', '.join(_DATA_COLUMNS)},"
    " first_seen_at, last_seen_at) VALUES"
    f" ({', '.join('?' * (len(_DATA_COLUMNS) + 5))})"
)
_UPDATE = (
    f"UPDATE postings SET {', '.join(f'{c}=?' for c in _DATA_COLUMNS)},"
    " last_seen_at=?, missed_polls=0, state=?, closed_at=NULL WHERE id=?"
)
_SELECT = (
    "SELECT p.*, c.name AS company_name FROM postings p"
    " JOIN watched_companies c ON c.id = p.company_id"
)


class PostingsStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        # Queues this process's writers instead of leaving them to SQLite's
        # busy-wait, which can starve one of many threads.
        self._lock = threading.Lock()
        self._search = PostingsSearch(db_path)

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock, connect(self.db_path) as conn:
            yield conn

    # -- polling ------------------------------------------------------------

    def apply_poll(self, company_id: int, result: FeedResult,
                   scores: Mapping[str, ScoreResult], at: str) -> PollCounts:
        """One transaction, idempotent. `scores` is keyed by posting_id. Present:
        upsert, missed_polls=0, reopen if closed. Absent: missed_polls+1, close at 2.
        not_modified: rows with missed_polls=0 are touched, the others miss again.
        partial: absent rows are left alone, because the list may be cut off.
        Call only for a successful poll.

        `at` identifies the poll: applying the same one again adds no misses.
        Raises NotFound when the company is no longer watched.
        """
        with self._write() as conn:
            # Take the write lock before reading, so the read cannot go stale.
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "SELECT 1 FROM watched_companies WHERE id=?", (company_id,)
            ).fetchone():
                raise NotFound(f"company {company_id}")

            key = _LAST_POLL_KEY.format(company_id)
            last = conn.execute("SELECT value FROM app_kv WHERE key=?", (key,)).fetchone()
            replay = last is not None and last["value"] == at
            # What the first check finds was there before the company was watched:
            # it is not news, so it starts as 'seen'.
            first = last is None

            if result.not_modified:
                new = updated = 0
                seen = conn.execute(
                    "UPDATE postings SET last_seen_at=?"
                    " WHERE company_id=? AND state<>'closed' AND missed_polls=0",
                    (at, company_id),
                ).rowcount
                absent = [row["id"] for row in conn.execute(
                    "SELECT id FROM postings"
                    " WHERE company_id=? AND state<>'closed' AND missed_polls>0",
                    (company_id,),
                )]
            else:
                new, updated, seen, absent = self._upsert(
                    conn, company_id, result.postings, scores, at
                )
                if first:
                    conn.execute(
                        "UPDATE postings SET state='seen' WHERE company_id=? AND state='new'",
                        (company_id,),
                    )
                # In this transaction, so nothing ever sees a posting not yet filtered.
                self._refit(conn, company_id)

            closed = 0 if replay or result.partial else self._miss(conn, absent, at)
            conn.execute(
                "INSERT INTO app_kv (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, at),
            )
        counts = PollCounts(new=new, updated=updated, closed=closed, seen=seen)
        logger.debug("Applied poll for company %s: %s", company_id, counts)
        return counts

    def _upsert(
        self, conn: sqlite3.Connection, company_id: int,
        records: tuple[PostingRecord, ...], scores: Mapping[str, ScoreResult], at: str,
    ) -> tuple[int, int, int, list[int]]:
        """Write the postings of one feed. Returns new, updated, present and the
        row ids of this company's open postings that the feed no longer lists."""
        present = {(r.platform.value, r.board_id, r.posting_id): r for r in records}

        # This company's rows, plus rows of the same boards left by another entry.
        rows = {}
        query = ("SELECT id, platform, board_id, posting_id, state, decision, missed_polls, "
                 f"{', '.join(_DATA_COLUMNS)} FROM postings WHERE ")
        for row in conn.execute(query + "company_id=?", (company_id,)):
            rows[(row["platform"], row["board_id"], row["posting_id"])] = row
        for board in {key[:2] for key in present}:
            for row in conn.execute(query + "platform=? AND board_id=?", board):
                rows[(row["platform"], row["board_id"], row["posting_id"])] = row

        inserts: list[tuple[Any, ...]] = []
        updates: list[tuple[Any, ...]] = []
        updated = 0
        for key, record in present.items():
            row = rows.get(key)
            score = scores.get(record.posting_id)
            if score is not None:
                scored: tuple[Any, ...] = (score.score, int(score.matches), score.skip_reason)
            elif row is not None:
                scored = tuple(row[c] for c in _SCORE_COLUMNS)
            else:
                scored = (0, 0, None)
            data = (company_id, *_record_values(record), *scored)
            if row is None:
                inserts.append((*key, *data, at, at))
                continue

            state = row["state"]
            if state == "closed":
                handled = row["decision"] != "none" or row["missed_polls"] >= _CLOSED_HANDLED
                state = "seen" if handled else "new"
            if state != row["state"] or data != tuple(row[c] for c in _DATA_COLUMNS):
                updated += 1
            updates.append((*data, at, state, row["id"]))

        conn.executemany(_INSERT, inserts)
        conn.executemany(_UPDATE, updates)
        absent = [
            row["id"] for key, row in rows.items()
            if key not in present and row["company_id"] == company_id
            and row["state"] != "closed"
        ]
        return len(inserts), updated, len(present), absent

    @staticmethod
    def _miss(conn: sqlite3.Connection, ids: list[int], at: str) -> int:
        """Count one miss for each row and close those that reach the limit."""
        conn.executemany(
            "UPDATE postings SET missed_polls=missed_polls+1 WHERE id=?",
            [(row_id,) for row_id in ids],
        )
        cursor = conn.executemany(
            "UPDATE postings SET state='closed', closed_at=?,"
            " missed_polls=CASE WHEN state='new' AND decision='none' THEN ? ELSE ? END"
            " WHERE id=? AND missed_polls>=?",
            [(at, CLOSE_AFTER_MISSES, _CLOSED_HANDLED, row_id, CLOSE_AFTER_MISSES)
             for row_id in ids],
        )
        return max(cursor.rowcount, 0)

    # -- the owner's filter (#212) --------------------------------------------

    def saved_filter(self) -> JobFilter | None:
        """None if the owner never saved one."""
        with connect(self.db_path) as conn:
            return self._saved_filter(conn)

    @staticmethod
    def _saved_filter(conn: sqlite3.Connection) -> JobFilter | None:
        row = conn.execute("SELECT value FROM app_kv WHERE key=?", (_FILTER_KEY,)).fetchone()
        return JobFilter.from_json(json.loads(row["value"])) if row else None

    def save_filter(self, wanted: JobFilter) -> int:
        """Keep the filter and apply it to the open postings. Only those that fit are
        actionable. Returns how many went in or out."""
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO app_kv (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_FILTER_KEY, json.dumps(wanted.as_json())),
            )
            return self._refit(conn)

    def refit(self) -> int:
        """Apply the saved filter again, after an update of the app may have changed how
        postings are read."""
        with self._write() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return self._refit(conn)

    def _refit(self, conn: sqlite3.Connection, company_id: int | None = None) -> int:
        clause = " WHERE p.state<>'closed'"
        params: list[Any] = []
        if company_id is not None:
            clause += " AND p.company_id=?"
            params.append(company_id)
        wanted = self._saved_filter(conn)
        before = {row["id"]: row["fits"] for row in conn.execute(
            f"SELECT p.id, p.fits FROM postings p{clause}", params)}
        if wanted is None or not wanted.active:
            fitting = set(before)
        else:
            fitting = set(self._search.ids(clause, params, "p.id", wanted, conn))
        changes = [(int(i in fitting), i) for i, fits in before.items()
                   if fits != int(i in fitting)]
        conn.executemany("UPDATE postings SET fits=? WHERE id=?", changes)
        return len(changes)

    # -- scoring ------------------------------------------------------------

    def rescore(self, scorer: Callable[[PostingRecord, str], ScoreResult],
                company_id: int | None = None) -> int:
        """Score the open postings again, of one company or of all. Only score,
        matches and skip_reason are written: states and decisions stay. Returns
        the number of rows that changed.

        Scoring happens outside the write transaction, a chunk at a time. A row
        whose feed content changed meanwhile is left to the poll that wrote it.
        """
        where = " WHERE p.state<>'closed' AND p.id>?"
        if company_id is not None:
            where += " AND p.company_id=?"
        unchanged = " AND ".join(f"{column} IS ?" for column in _FEED_COLUMNS)
        changed = last = 0
        while True:
            params = [last] if company_id is None else [last, company_id]
            with connect(self.db_path) as conn:
                rows = conn.execute(
                    f"{_SELECT}{where} ORDER BY p.id LIMIT ?", [*params, _ID_CHUNK]
                ).fetchall()
            if not rows:
                return changed
            last = rows[-1]["id"]
            updates = []
            for row in rows:
                score = scorer(_posting(row).record, row["company_name"])
                new = (score.score, int(score.matches), score.skip_reason)
                if new != tuple(row[c] for c in _SCORE_COLUMNS):
                    updates.append((*new, row["id"], *(row[c] for c in _FEED_COLUMNS)))
            if updates:
                with self._write() as conn:
                    changed += conn.executemany(
                        "UPDATE postings SET score=?, matches=?, skip_reason=?"
                        f" WHERE id=? AND {unchanged}",
                        updates,
                    ).rowcount

    # -- reading ------------------------------------------------------------

    def get(self, posting_id: int) -> Posting:          # row id; NotFound
        if not 0 < posting_id <= _MAX_ID:
            raise NotFound(f"posting {posting_id}")
        with connect(self.db_path) as conn:
            row = conn.execute(f"{_SELECT} WHERE p.id=?", (posting_id,)).fetchone()
        if row is None:
            raise NotFound(f"posting {posting_id}")
        return _posting(row)

    def list_page(self, *, state: str | None = None, decision: str | None = None,
             matching: bool | None = None, company_id: int | None = None,
             ids: list[int] | None = None, wanted: JobFilter | None = None,
             fits: bool | None = None,
             limit: int = 50, offset: int = 0) -> tuple[list[Posting], int]:
        """Newest publication first (first seen if unpublished). `state` may also be
        'open': new or seen. `ids` keeps only those rows; `wanted` filters by content,
        `fits` by the saved filter."""
        where, params = self._where(state, decision, matching, company_id, ids, fits)
        if wanted is not None and wanted.active:
            found = self._search.ids(where, params, NEWEST_FIRST, wanted)
            return self._by_ids(found[offset:offset + limit]), len(found)
        with connect(self.db_path) as conn:
            conn.execute("BEGIN")       # one snapshot for the count and the page
            total = conn.execute(
                f"SELECT COUNT(*) FROM postings p{where}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"{_SELECT}{where} ORDER BY {NEWEST_FIRST} LIMIT ? OFFSET ?",
                [*params, limit, min(offset, _MAX_ID)],
            ).fetchall()
        return [_posting(row) for row in rows], total

    def filter_options(self, *, state: str | None = None, decision: str | None = None,
                       matching: bool | None = None, company_id: int | None = None,
                       ids: list[int] | None = None,
                       wanted: JobFilter | None = None) -> dict[str, Any]:
        """What the filters can be set to, with counts, within the given postings."""
        where, params = self._where(state, decision, matching, company_id, ids)
        return self._search.options(where, params, wanted or JobFilter())

    def _by_ids(self, ids: list[int]) -> list[Posting]:
        """In the order of `ids`. One page at most, so below the parameter limit."""
        with connect(self.db_path) as conn:
            rows = {row["id"]: row for row in conn.execute(
                f"{_SELECT} WHERE p.id IN ({', '.join('?' * len(ids))})", ids)}
        return [_posting(rows[i]) for i in ids if i in rows]

    @staticmethod
    def _where(state: str | None, decision: str | None, matching: bool | None,
               company_id: int | None, ids: list[int] | None,
               fits: bool | None = None) -> tuple[str, list[Any]]:
        filters: list[tuple[str, Any]] = [
            ("p.state<>?" if state == "open" else "p.state=?",
             "closed" if state == "open" else state),
            ("p.decision=?", decision),
            ("p.matches=?", None if matching is None else int(matching)),
            ("p.company_id=?", company_id),
            ("p.fits=?", None if fits is None else int(fits)),
        ]
        used = [(clause, value) for clause, value in filters if value is not None]
        clauses = [clause for clause, _ in used]
        params = [value for _, value in used]
        if ids is not None:
            clauses.append(f"p.id IN ({', '.join('?' * len(ids))})")
            params += ids
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), params

    def list_actionable(self) -> list[Posting]:
        """matches, fits the saved filter, not closed, decision 'none'."""
        with connect(self.db_path) as conn:
            rows = conn.execute(
                f"{_SELECT} WHERE p.matches=1 AND p.fits=1 AND p.decision='none' AND p.state<>'closed'"
                f" ORDER BY {NEWEST_FIRST}"
            ).fetchall()
        return [_posting(row) for row in rows]

    def new_count(self) -> int:
        with connect(self.db_path) as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM postings WHERE state='new' AND decision='none'"
            ).fetchone()[0])

    # -- owner actions ------------------------------------------------------

    def mark_seen(self, ids: list[int]) -> int:         # new -> seen
        wanted = sorted({i for i in ids if 0 < i <= _MAX_ID})
        changed = 0
        with self._write() as conn:
            for start in range(0, len(wanted), _ID_CHUNK):
                chunk = wanted[start:start + _ID_CHUNK]
                changed += conn.execute(
                    "UPDATE postings SET state='seen' WHERE state='new'"
                    f" AND id IN ({', '.join('?' * len(chunk))})",
                    chunk,
                ).rowcount
        return changed

    def set_decision(self, posting_id: int, decision: str) -> Posting:
        """Record the owner's decision. 'applied' is final: a later 'dismissed' or
        'none' leaves the row unchanged, so read the returned decision.

        Raises ValueError for an unknown decision, NotFound for an unknown row.
        """
        if decision not in DECISIONS:
            raise ValueError(f"unknown decision: {decision!r}")
        if 0 < posting_id <= _MAX_ID:
            with self._write() as conn:
                conn.execute(
                    "UPDATE postings SET decision=?,"
                    " state=CASE WHEN state='new' AND ?<>'none' THEN 'seen' ELSE state END,"
                    " missed_polls=CASE WHEN state='closed' THEN ? ELSE missed_polls END"
                    " WHERE id=? AND (decision<>'applied' OR ?='applied')",
                    (decision, decision, _CLOSED_HANDLED, posting_id, decision),
                )
        return self.get(posting_id)


def _record_values(record: PostingRecord) -> tuple[Any, ...]:
    """The feed columns of a record, as SQLite stores them."""
    remote = None if record.remote is None else int(record.remote)
    return (
        record.title, record.location, record.department, record.url, record.apply_url,
        record.description_text, record.salary_text, remote, record.published_at,
        record.updated_at,
    )


def _posting(row: sqlite3.Row) -> Posting:
    feed = {column: row[column] for column in _FEED_COLUMNS}
    feed["remote"] = None if row["remote"] is None else bool(row["remote"])
    return Posting(
        id=row["id"],
        company_id=row["company_id"],
        company_name=row["company_name"],
        record=PostingRecord(
            platform=Platform(row["platform"]), board_id=row["board_id"],
            posting_id=row["posting_id"], **feed,
        ),
        first_seen_at=row["first_seen_at"],
        last_seen_at=row["last_seen_at"],
        closed_at=row["closed_at"],
        state=row["state"],
        decision=row["decision"],
        score=row["score"],
        matches=bool(row["matches"]),
        skip_reason=row["skip_reason"],
        fits=bool(row["fits"]),
    )
