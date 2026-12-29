"""Coverage: which required questions of a posting the stored information answers.

Every required question ends as filled, as a gap, or as a legal text waiting for
approval (SAD 5.5).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace

from answers.matching import Matcher, classify_category
from answers.models import (
    Category,
    Coverage,
    FieldType,
    Gap,
    MatchResult,
    MatchStatus,
    Question,
    QuestionSet,
    normalise_question,
    question_key,
)
from answers.protocols import QuestionReader
from core.events import EventBus
from core.request_guard import GuardError
from db.errors import NotFound
from monitor.models import FeedError, Posting

logger = logging.getLogger(__name__)

_RESUME_WORDS = frozenset({"resume", "résumé", "cv"})


def _classified(question: Question) -> Question:
    category = classify_category(question.label, question.description, question.category)
    return replace(question, category=category)


def _is_acknowledgement(question: Question) -> bool:
    """A legal checkbox, or a legal select with exactly one option."""
    if question.category != Category.LEGAL:
        return False
    if question.field_type == FieldType.BOOLEAN:
        return True
    return question.field_type == FieldType.SINGLE_SELECT and len(question.options) == 1


def _legal_text(question: Question) -> str:
    return "\n".join([question.label, question.description,
                      *(o.label for o in question.options)])


def _is_resume(question: Question) -> bool:
    name = question.field_name.casefold()
    words = set(normalise_question(question.label).split())
    if "cover" in name or "cover" in words:
        return False
    return "resume" in name or bool(words & _RESUME_WORDS)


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
        """Compute and save the coverage of one posting. NotFound passes through;
        any other failure is saved as status 'error', so that an older 'complete'
        result never outlives a failed check."""
        posting = self.postings.get(posting_id)
        try:
            coverage = self._compute(posting)
        except (GuardError, FeedError) as e:
            logger.warning("Questions of posting %s not read: %s", posting.id, e.code)
            coverage = Coverage(posting_id=posting.id, status="error", error_code=e.code)
        except Exception:
            logger.exception("Coverage of posting %s failed", posting.id)
            coverage = Coverage(posting_id=posting.id, status="error",
                                error_code="internal_error")
        self.store.save(coverage)
        return coverage

    def refresh_all(self) -> int:
        """Every actionable posting. Refetch questions only when the posting version
        (updated_at, else first_seen_at) changed. Publishes coverage_updated."""
        done = 0
        for posting in self.postings.list_actionable():
            try:
                self.refresh_posting(posting.id)
                done += 1
            except NotFound:
                logger.debug("Posting %s was removed during the refresh", posting.id)
            except Exception:
                logger.exception("Coverage of posting %s not saved", posting.id)
        logger.info("Coverage refreshed for %d postings", done)
        self.bus.publish("coverage_updated", {"postings": done})
        return done

    def resolve(self, question: Question, company: str) -> MatchResult:
        """classify_category, then match against the current store. Legal questions
        are filled only through approvals."""
        question = _classified(question)
        if _is_acknowledgement(question):
            if self.legal.is_approved(company, _legal_text(question)):
                value = (True if question.field_type == FieldType.BOOLEAN
                         else question.options[0].value)
                return MatchResult(MatchStatus.FILLED, "exact", 1.0, value)
            return MatchResult(MatchStatus.NEEDS_ANSWER, "protected")
        return self.matcher.match(question, self.answers.list_all(), company=company)

    def _questions(self, posting: Posting, reader: QuestionReader) -> QuestionSet:
        record = posting.record
        version = record.updated_at or posting.first_seen_at
        cached: QuestionSet | None = self.store.get_questions(posting.id, version)
        if cached is not None:
            return cached
        questions = reader.fetch(record.board_id, record.posting_id)
        self.store.save_questions(posting.id, version, questions)
        return questions

    def _compute(self, posting: Posting) -> Coverage:
        reader = self.question_readers.get(posting.record.platform)
        if reader is None:
            return Coverage(posting_id=posting.id, status="unknown")
        found = self._questions(posting, reader)
        if not found.questions and not found.legal_texts:
            # An empty list says nothing about the form: never call it complete.
            return Coverage(posting_id=posting.id, status="unknown")

        company = posting.company_name
        total = filled = 0
        gaps: list[Gap] = []
        pending: dict[int, None] = {}       # ordered, without repeats

        for question in found.questions:
            if not question.required:
                continue
            total += 1
            question = _classified(question)
            suggestion: MatchResult | None = None
            if question.field_type == FieldType.FILE:
                if _is_resume(question) and self.resume.available():
                    filled += 1
                    continue
            elif question.field_type != FieldType.UNSUPPORTED:
                result = self.resolve(question, company)
                if result.status == MatchStatus.FILLED:
                    filled += 1
                    continue
                if _is_acknowledgement(question):
                    pending[self.legal.require(company, _legal_text(question)).id] = None
                    continue
                if result.status == MatchStatus.CONFIRM:
                    suggestion = result
            gaps.append(Gap(
                question_key=question_key(question.label, question.field_type,
                                          question.options),
                field_name=question.field_name,
                question=question.label,
                field_type=question.field_type,
                category=question.category,
                options=question.options,
                suggestion_answer_id=suggestion.answer_id if suggestion else None,
                suggestion_confidence=suggestion.confidence if suggestion else None,
            ))

        for legal_text in found.legal_texts:
            if not legal_text.required:
                continue
            total += 1
            if self.legal.is_approved(company, legal_text.text):
                filled += 1
            else:
                pending[self.legal.require(company, legal_text.text).id] = None

        return Coverage(
            posting_id=posting.id,
            status="gaps" if filled < total else "complete",
            required_total=total,
            required_filled=filled,
            gaps=tuple(gaps),
            legal_pending=tuple(pending),
        )
