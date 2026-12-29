"""Coverage: which required questions of a posting the stored information answers.

Every required question ends as filled, as a gap, or as a legal text waiting for
approval (SAD 5.5).
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable, Mapping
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
_SELECTS = (FieldType.SINGLE_SELECT, FieldType.MULTI_SELECT)
# Ashby asks for the whole name in one field; the profile holds its two parts.
_FULL_NAME = "_systemfield_name"

# Held by every writer of coverage from reading the stored answers until the result
# is saved, so that a slower check never saves over a newer answer.
COVERAGE_LOCK = threading.RLock()


# A question about "the country of this role" means something else on each
# posting: its label gets the posting's location, so that an answer is stored and
# reused per location.
LOCATION_QUALIFIER = " (job location: "
_PLACE = r"(?:countr\w+|location\w*|jurisdiction\w*|region|office)"
_HERE = r"(?:appl\w+|this (?:role|job|position)|posted|posting|based|located|selected|listed)"
_UNNAMED_PLACE = re.compile(
    rf"\b{_PLACE}\b.{{0,60}}?\b{_HERE}\b|\b(?:this (?:role|job|position)|where)\b"
    rf".{{0,60}}?\b(?:{_PLACE}|based|located)\b"
)
_MENTIONS_PLACE = re.compile(rf"\b(?:{_PLACE}|this (?:role|job|position)|where)\b")
_WORK_RIGHT = re.compile(
    r"\b(?:authori[sz]\w*|sponsor\w*|visas?|work(?:ing)? permits?|permit to work|right to work"
    r"|immigration|legally|lawfully|eligib\w*|(?:able|permitted|entitled) to work"
    r"|without restrictions?|autorizad[oa]|autorización|patrocinio|visado|permiso de trabajo)\b"
)
# A label that names its country asks the same thing on every posting.
_NAMED_ABBREVIATION = re.compile(r"(?<![\w.])(?:U\.S\.A?\.?|USA?|U\.K\.|UK|EU)(?![\w])")
_NAMED_COUNTRY = re.compile(
    r"\b(?:united states|america|united kingdom|great britain|england|european union|canada"
    r"|mexico|brazil|argentina|colombia|chile|india|china|japan|korea|singapore|australia"
    r"|new zealand|ireland|france|germany|spain|portugal|italy|netherlands|belgium|switzerland"
    r"|austria|sweden|norway|denmark|finland|poland|romania|israel|south africa|nigeria|kenya"
    r"|egypt|turkey|pakistan|bangladesh|philippines|indonesia|vietnam|thailand|malaysia"
    r"|taiwan|hong kong|united arab emirates|saudi arabia|qatar)\b"
)


def _with_options(question: Question) -> str:
    """The description plus option labels: some questions only say what they are
    about in their options."""
    return " ".join([question.description, *(o.label for o in question.options)])


def _classified(question: Question) -> Question:
    category = classify_category(question.label, _with_options(question), question.category)
    return replace(question, category=category)


def _depends_on_location(question: Question) -> bool:
    """Whether a classified question asks about a place it does not name."""
    if question.category == Category.LEGAL:
        if _is_acknowledgement(question):
            return False            # approved by its exact text
    elif question.category != Category.ELIGIBILITY:
        return False
    label = normalise_question(question.label)
    work_right = bool(_WORK_RIGHT.search(
        f"{label} {normalise_question(_with_options(question))}"))
    if question.category == Category.LEGAL and not work_right:
        return False
    if _UNNAMED_PLACE.search(label):
        return True
    if _NAMED_ABBREVIATION.search(question.label) or _NAMED_COUNTRY.search(label):
        return False
    return work_right or bool(_MENTIONS_PLACE.search(label))


def _suffix(posting: Posting) -> str:
    location = " ".join(posting.record.location.split())
    return f"{LOCATION_QUALIFIER}{location or f'unknown location, posting {posting.id}'})"


def _qualified(found: QuestionSet, posting: Posting) -> QuestionSet:
    """The set as saved, matched and listed. Field names do not change."""
    suffix = _suffix(posting)
    return replace(found, questions=tuple(
        replace(q, label=q.label + suffix) if _depends_on_location(_classified(q)) else q
        for q in found.questions))


def _outdated(found: QuestionSet, posting: Posting) -> bool:
    """Saved for a location the posting no longer has."""
    suffix = _suffix(posting)
    return any(LOCATION_QUALIFIER in q.label and not q.label.endswith(suffix)
               for q in found.questions)


def _unqualified(question: Question) -> Question:
    return replace(question, label=question.label.split(LOCATION_QUALIFIER)[0])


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
            found = self._read(posting)          # may use the network: outside the lock
            with COVERAGE_LOCK:
                return self._save(self._compute(posting, found))
        except (GuardError, FeedError) as e:
            logger.warning("Questions of posting %s not read: %s", posting.id, e.code)
            return self._save(Coverage(posting_id=posting.id, status="error", error_code=e.code))
        except Exception:
            logger.exception("Coverage of posting %s failed", posting.id)
            return self._save(Coverage(posting_id=posting.id, status="error",
                                       error_code="internal_error"))

    def _save(self, coverage: Coverage) -> Coverage:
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
        """classify_category, then match against the current store. Legal
        acknowledgements are filled only through approvals. A question about an
        unnamed place is filled only once its label says which place."""
        question = _classified(question)
        if _is_acknowledgement(question):
            if self.legal.is_approved(company, _legal_text(question)):
                value = (True if question.field_type == FieldType.BOOLEAN
                         else question.options[0].value)
                return MatchResult(MatchStatus.FILLED, "exact", 1.0, value)
            return MatchResult(MatchStatus.NEEDS_ANSWER, "protected")
        if LOCATION_QUALIFIER not in question.label and _depends_on_location(question):
            return MatchResult(MatchStatus.NEEDS_ANSWER, "protected")
        answers = self.answers.list_all()
        if question.category == Category.LEGAL and question.field_type in _SELECTS:
            # A legal choice counts for the company it was answered for, no other.
            here = normalise_question(company)
            answers = [a for a in answers
                       if a.company and normalise_question(a.company) == here]
        result = self.matcher.match(question, answers, company=company)
        if question.field_name == _FULL_NAME and result.status != MatchStatus.FILLED:
            return self._full_name(answers, company) or result
        return result

    def _full_name(self, answers, company: str) -> MatchResult | None:
        """The stored first and last name, only if both are there."""
        parts = [
            self.matcher.match(
                Question(name, label, FieldType.TEXT, True), answers, company=company)
            for name, label in (("first_name", "First name"), ("last_name", "Last name"))
        ]
        if any(p.status != MatchStatus.FILLED for p in parts):
            return None
        return MatchResult(MatchStatus.FILLED, "field_map", 1.0,
                           " ".join(str(p.value) for p in parts))

    def record_discovered(self, posting_id: int, questions: Iterable[Question]) -> None:
        """Save questions a preparer read from the open form, for a platform that has
        no question reader, and recompute the posting's coverage so that the owner can
        answer them. They replace earlier ones of the same field. NotFound passes
        through."""
        posting = self.postings.get(posting_id)
        record = posting.record
        if record.platform in self.question_readers:
            return          # the reader's list is the authority
        found = {q.field_name: q for q in questions}
        if not found:
            return
        version = record.updated_at or posting.first_seen_at
        cached = self.store.get_questions(posting.id, version)
        merged = {q.field_name: q for q in cached.questions} if cached else {}
        merged.update(found)
        saved = QuestionSet(str(record.platform), record.board_id, record.posting_id,
                            tuple(_unqualified(q) for q in merged.values()))
        self.store.save_questions(posting.id, version, _qualified(saved, posting))
        self.refresh_posting(posting.id)
        self.bus.publish("coverage_updated", {"postings": 1})

    def _page_questions(self, posting: Posting) -> QuestionSet | None:
        """What record_discovered saved, moved to the posting's current location."""
        version = posting.record.updated_at or posting.first_seen_at
        cached: QuestionSet | None = self.store.get_questions(posting.id, version)
        if cached is None or not _outdated(cached, posting):
            return cached
        moved = _qualified(replace(cached, questions=tuple(
            _unqualified(q) for q in cached.questions)), posting)
        self.store.save_questions(posting.id, version, moved)
        return moved

    def _questions(self, posting: Posting, reader: QuestionReader) -> QuestionSet:
        record = posting.record
        version = record.updated_at or posting.first_seen_at
        cached: QuestionSet | None = self.store.get_questions(posting.id, version)
        if cached is not None and not _outdated(cached, posting):
            return cached
        questions = _qualified(reader.fetch(record.board_id, record.posting_id), posting)
        self.store.save_questions(posting.id, version, questions)
        return questions

    def _read(self, posting: Posting) -> QuestionSet | None:
        reader = self.question_readers.get(posting.record.platform)
        if reader is None:
            return self._page_questions(posting)
        return self._questions(posting, reader)

    def _compute(self, posting: Posting, found: QuestionSet | None) -> Coverage:
        if found is None or (not found.questions and not found.legal_texts):
            # No reader and no saved form, or an empty list that says nothing about
            # the form: never call it complete.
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
