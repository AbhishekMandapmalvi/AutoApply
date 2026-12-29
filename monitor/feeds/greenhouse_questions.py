"""Scaffold stub (#130); implemented by #151. Contract: SAD-TASK-032."""

from __future__ import annotations

from answers.models import QuestionSet
from core.request_guard import RequestGuard


class GreenhouseQuestionReader:
    platform = "greenhouse"

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, posting_id: str) -> QuestionSet:
        raise NotImplementedError


def create_question_reader(guard: RequestGuard) -> GreenhouseQuestionReader:
    return GreenhouseQuestionReader(guard)
