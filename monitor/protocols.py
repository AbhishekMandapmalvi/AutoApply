"""Interfaces between monitoring modules (SAD 5.2)."""

from __future__ import annotations

from typing import Protocol

from monitor.models import FeedResult, Platform, PostingRecord, ScoreResult


class FeedReader(Protocol):
    platform: Platform

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        """Raises BoardNotFound (404; Lever also on an empty list), FeedFormatError,
        FeedError; GuardError passes through unchanged."""
        ...


class Scorer(Protocol):
    def __call__(self, record: PostingRecord, company_name: str) -> ScoreResult: ...
