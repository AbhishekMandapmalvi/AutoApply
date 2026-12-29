"""Scaffold stub (#130); implemented by #140. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from monitor.models import FeedResult, PollCounts, Posting, ScoreResult

CLOSE_AFTER_MISSES = 2


class PostingsStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def apply_poll(self, company_id: int, result: FeedResult,
                   scores: Mapping[str, ScoreResult], at: str) -> PollCounts:
        """One transaction, idempotent. `scores` is keyed by posting_id. Present:
        upsert, missed_polls=0, reopen if closed. Absent: missed_polls+1, close at 2.
        not_modified: rows with missed_polls=0 are touched, the others miss again.
        Call only for a successful poll."""
        raise NotImplementedError

    def get(self, posting_id: int) -> Posting:          # row id; NotFound
        raise NotImplementedError

    def list_page(self, *, state: str | None = None, decision: str | None = None,
             matching: bool | None = None, company_id: int | None = None,
             limit: int = 50, offset: int = 0) -> tuple[list[Posting], int]:
        """Newest first_seen_at first."""
        raise NotImplementedError

    def list_actionable(self) -> list[Posting]:
        """matches, not closed, decision 'none'."""
        raise NotImplementedError

    def new_count(self) -> int:
        raise NotImplementedError

    def mark_seen(self, ids: list[int]) -> int:         # new -> seen
        raise NotImplementedError

    def set_decision(self, posting_id: int, decision: str) -> Posting:
        raise NotImplementedError
