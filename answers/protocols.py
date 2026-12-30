"""Interfaces for question readers (SAD 5.4)."""

from __future__ import annotations

from typing import Protocol

from answers.models import QuestionSet


class QuestionReader(Protocol):
    platform: str

    def fetch(self, board_id: str, posting_id: str) -> QuestionSet:
        """Raises monitor.models.FeedError; GuardError passes through."""
        ...
