"""Scaffold stub (#130); implemented by #151. Contract: SAD-TASK-032."""

from __future__ import annotations

from pathlib import Path

from answers.models import Coverage, QuestionSet


class CoverageStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def save_questions(self, posting_id: int, version: str, questions: QuestionSet) -> None:
        raise NotImplementedError

    def get_questions(self, posting_id: int, version: str) -> QuestionSet | None:
        raise NotImplementedError

    def save(self, coverage: Coverage) -> None:         # replaces gaps
        raise NotImplementedError

    def get(self, posting_id: int) -> Coverage | None:
        raise NotImplementedError

    def open_gaps(self) -> list[dict]:
        """One per question_key over actionable postings: keys as an item of
        GET /api/needs-answer, with 'suggestion_answer_id' and
        'suggestion_confidence' in place of 'suggestion'."""
        raise NotImplementedError

    def postings_for(self, question_key: str) -> list[int]:
        raise NotImplementedError

    def summary(self) -> dict:
        """{'postings','complete','with_gaps','unknown'} over actionable postings."""
        raise NotImplementedError
