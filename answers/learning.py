"""Keep what the owner filled in on an application, for the company's other jobs (#236).

Called only once the application counts as submitted. Legal texts are never accepted
this way, an existing answer is never replaced, and values are never logged.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any

from answers import referral, shared
from answers.coverage import (
    LOCATION_QUALIFIER,
    CoverageService,
    _classified,
    _depends_on_location,
    _is_acknowledgement,
)
from answers.models import (
    FIELD_KEY_MAP,
    FieldType,
    MatchStatus,
    NewAnswer,
    Question,
    normalise_question,
)
from core.events import EventBus

logger = logging.getLogger(__name__)

_VALUE_TYPES = {
    FieldType.TEXT: "text", FieldType.LONG_TEXT: "text",
    FieldType.SINGLE_SELECT: "choice", FieldType.MULTI_SELECT: "multi_choice",
}
# A code that is sent for one submission is a secret and useless afterwards (#250).
_ONE_TIME_CODE = re.compile(
    r"\b(security|verification|confirmation|authentication|one[\s-]?time)[\s-]*"
    r"(code|input|pin|pass(word|code)?)\b|\b(otp|captcha)\b", re.IGNORECASE)


class FirstAnswers:
    def __init__(self, answers, coverage: CoverageService, bus: EventBus) -> None:
        self.answers = answers
        self.coverage = coverage
        self.bus = bus

    def save(self, company: str, typed: Iterable[tuple[Question, Any]]) -> int:
        """Store each value (text, or option labels) for this company. Returns how many."""
        here = normalise_question(company)
        stored = self.answers.list_all()
        kept = {normalise_question(a.question) for a in stored
                if a.company and normalise_question(a.company) == here}
        saved = 0
        for question, value in typed:
            question = _classified(question)
            norm = normalise_question(question.label)
            if norm in kept or not _can_keep(question):
                continue
            if self.coverage.resolve(question, company).status == MatchStatus.FILLED:
                continue
            try:
                self.answers.add(NewAnswer(
                    kind="essay" if question.field_type == FieldType.LONG_TEXT else "standing",
                    question=question.label, value=value,
                    value_type=_VALUE_TYPES[question.field_type],
                    category=question.category, company=company, source="needs_answer"))
            except ValueError as e:         # too long, for example
                logger.info("An answer from a form was not kept: %s", type(e).__name__)
                continue
            kept.add(norm)
            saved += 1
        if saved:
            logger.info("Kept %d answers from a submitted application", saved)
            self.bus.publish("answers_changed", {})
        return saved


def _can_keep(question: Question) -> bool:
    if question.field_type not in _VALUE_TYPES or question.field_name in FIELD_KEY_MAP:
        return False
    if _ONE_TIME_CODE.search(f"{question.label} {question.field_name}"):
        return False
    # A choice of one is an attestation, whatever it says.
    if question.field_type == FieldType.SINGLE_SELECT and len(question.options) < 2:
        return False
    return not (_is_acknowledgement(question) or shared.differs_per_job(question)
                or referral.asks_who(question)
                or (LOCATION_QUALIFIER not in question.label and _depends_on_location(question)))
