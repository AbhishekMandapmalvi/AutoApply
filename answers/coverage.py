"""Scaffold stub (#130); implemented by #151. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Mapping

from answers.matching import Matcher
from answers.models import Coverage, MatchResult, Question
from answers.protocols import QuestionReader
from core.events import EventBus


class CoverageService:
    def __init__(
        self, postings, store, question_readers: Mapping[str, QuestionReader],
        answers, matcher: Matcher, legal, resume, bus: EventBus,
    ) -> None:
        self.postings = postings
        self.store = store
        self.question_readers = question_readers
        self.answers = answers
        self.matcher = matcher
        self.legal = legal
        self.resume = resume
        self.bus = bus

    def refresh_posting(self, posting_id: int) -> Coverage:
        raise NotImplementedError

    def refresh_all(self) -> int:
        """Every actionable posting. Refetch questions only when the posting version
        (updated_at, else first_seen_at) changed. Publishes coverage_updated."""
        raise NotImplementedError

    def resolve(self, question: Question, company: str) -> MatchResult:
        """classify_category, then match against the current store. Legal questions
        are filled only through approvals (below)."""
        raise NotImplementedError
