"""The answer sheet for applying in the owner's own browser (#203).

The app cannot see that browser. It opens the posting's application page there, lists
what to copy, and records only what the owner says afterwards.

An answer is shown only when ``CoverageService.resolve`` would fill it, so the
location-qualified and legal rules of the app window hold here too. Values are never
logged and never put into events.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import webbrowser
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from answers import shared

# The rules coverage applies, reused so that the sheet cannot drift from them.
from answers.coverage import (
    LOCATION_QUALIFIER,
    _classified,
    _depends_on_location,
    _is_acknowledgement,
    _is_resume,
    _legal_text,
    _outdated,
    _suffixes,
    known_answers,
)
from answers.derived import AGREED, DERIVED, EXCEPTIONS, PER_COMPANY
from answers.models import (
    SENSITIVE_CATEGORIES,
    SENSITIVE_KEYS,
    Answer,
    Category,
    FieldType,
    MatchResult,
    MatchStatus,
    NewAnswer,
    Question,
    QuestionSet,
    normalise_question,
)
from answers.resume_file import ResumeError
from answers.shared import standard_questions
from applyflow.models import ItemState, QueueItem
from applyflow.states import InvalidTransition
from core.i18n import t
from core.job_facets import COUNTRY_CODES, read_places
from db.errors import NotFound
from monitor.models import Posting

logger = logging.getLogger(__name__)

# States in which the owner may still have to send the application themselves.
_OPENABLE = (ItemState.PREPARED, ItemState.READY, ItemState.FAILED, ItemState.UNKNOWN)


class SheetError(Exception):
    """code: invalid_url | browser_not_opened | folder_not_opened"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def reveal_in_folder(path: Path) -> None:
    """Show the file in the system's file manager. OSError."""
    if sys.platform == "win32":
        command = ["explorer", "/select,", str(path)]
    elif sys.platform == "darwin":
        command = ["open", "-R", str(path)]
    else:
        command = ["xdg-open", str(path.parent)]
    subprocess.Popen(command)  # noqa: S603 - fixed program; the path is the saved resume


def web_url(url: str) -> str | None:
    """`url` if it is a plain http(s) address, else None."""
    if not url or any(c <= " " or c == "\x7f" for c in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        logger.info("A posting address could not be parsed")
        return None
    return url if parts.scheme in ("http", "https") and host else None


class AnswerSheetService:
    def __init__(
        self, *, store, postings, coverage_store, coverage, legal, resume, answers,
        applications, referrals=None, open_url: Callable[[str], bool] | None = None,
        reveal: Callable[[Path], None] = reveal_in_folder,
    ) -> None:
        self.store = store
        self.postings = postings
        self.coverage_store = coverage_store
        self.coverage = coverage
        self.legal = legal
        self.resume = resume
        self.answers = answers
        self.applications = applications
        self.referrals = referrals      # a referral link and the referrer's name (#256)
        self.open_url = open_url
        self.reveal = reveal

    def open_in_browser(self, item_id: int) -> QueueItem:
        """Open the item's own application page in the default browser. Call only on
        the owner's action. NotFound, InvalidTransition, SheetError."""
        item: QueueItem = self.store.get(item_id)
        if (item.state not in _OPENABLE
                or self.applications.is_applied(item.platform, item.external_id)):
            raise InvalidTransition(f"{item.state}: nothing to apply to")
        referred = self.referrals.link(item_id) if self.referrals is not None else None
        url = web_url(referred or item.apply_url)
        if url is None:
            raise SheetError("invalid_url")
        try:
            opened = (self.open_url or webbrowser.open)(url)
        except (OSError, webbrowser.Error) as e:
            logger.warning("No browser for queue item %s: %s", item_id, type(e).__name__)
            opened = False
        if not opened:
            raise SheetError("browser_not_opened")
        logger.info("Opened the application page of queue item %s", item_id)
        return item

    def show_resume(self) -> None:
        """ResumeError, SheetError."""
        path = self.resume.path()
        try:
            self.reveal(path)
        except OSError as e:
            logger.warning("Folder not opened: %s", type(e).__name__)
            raise SheetError("folder_not_opened") from e

    def build(self, item_id: int) -> dict:
        """What to copy into the form of this item. NotFound."""
        item = self.store.get(item_id)
        posting = self._posting(item)
        found = self._questions(posting)
        resume = self._resume()
        if found is None:
            entries = self._stored_entries(item, posting)
            texts: list[dict] = []
        else:
            entries = [self._question_entry(q, item, resume, found.questions)
                       for q in found.questions]
            texts = [self._legal_entry(item.company, x.text, x.required)
                     for x in found.legal_texts]
        return {
            "item_id": item.id,
            "apply_url": web_url(item.apply_url),
            "questions_known": found is not None,
            "entries": entries,
            "legal_texts": texts,
            "resume": resume,
        }

    def question(self, item_id: int, field_name: str) -> Question | None:
        """The question of this item's form, if its answer can be stored. NotFound."""
        found = self._questions(self._posting(self.store.get(item_id)))
        question = next((q for q in found.questions if q.field_name == field_name),
                        None) if found else None
        return question if question and _can_store(_classified(question)) else None

    def remember(self, item_id: int, question: Question, value: object,
                 value_type: str) -> dict:
        """Store the owner's answer for this item's company and return its entry. An
        answer of that company to the same question is changed. NotFound, ValueError."""
        item = self.store.get(item_id)
        posting = self._posting(item)
        question = _classified(question)
        if not _can_store(question):
            raise ValueError("invalid_value")
        if LOCATION_QUALIFIER not in question.label and _depends_on_location(question):
            here = _suffixes(posting) if posting else ()
            if not here:
                raise ValueError("invalid_value")       # the answer holds for one place
            question = replace(question, label=question.label + here[0])
        norm, company = normalise_question(question.label), normalise_question(item.company)
        old = next((a for a in self.answers.list_all()
                    if a.company and normalise_question(a.company) == company
                    and normalise_question(a.question) == norm), None)
        if old is not None:
            self.answers.update(old.id, value=value, value_type=value_type)
        else:
            # An unread form shows standing answers only, so an essay is kept as one there.
            essay = question.field_name and question.field_type == FieldType.LONG_TEXT
            self.answers.add(NewAnswer(
                kind="essay" if essay else "standing", question=question.label, value=value,
                value_type=value_type, category=question.category, company=item.company,
                source="needs_answer"))
        shown = [value] if not isinstance(value, list) else value
        text = _display(question, value) if isinstance(value, bool) else ", ".join(map(str, shown))
        return _entry(question.label, text, required=question.required,
                      sensitive=question.category in SENSITIVE_CATEGORIES)

    # -- helpers --------------------------------------------------------------

    def _posting(self, item: QueueItem) -> Posting | None:
        if item.posting_id is None:
            return None
        try:
            posting: Posting = self.postings.get(item.posting_id)
            return posting
        except NotFound:
            logger.info("Posting of queue item %s no longer exists", item.id)
            return None

    def _questions(self, posting: Posting | None) -> QuestionSet | None:
        """The saved question set, unless it was saved for another location."""
        if posting is None:
            return None
        version = posting.record.updated_at or posting.first_seen_at
        found = self.coverage_store.get_questions(posting.id, version)
        if found is None or _outdated(found, posting):
            return None
        return found if found.questions or found.legal_texts else None

    def _resume(self) -> dict | None:
        try:
            path = self.resume.path()
        except ResumeError as e:
            logger.info("No resume for the answer sheet: %s", e.code)
            return None
        return {"path": str(path), "name": path.name}

    def _question_entry(self, question: Question, item: QueueItem, resume: dict | None,
                        form: tuple[Question, ...]) -> dict:
        question, company = _classified(question), item.company
        value = None
        sensitive = question.category in SENSITIVE_CATEGORIES
        if question.field_type == FieldType.FILE:
            if resume and _is_resume(question):
                value = resume["name"]
        elif question.field_type != FieldType.UNSUPPORTED:
            result = (self.referrals.resolve(item, question, form) if self.referrals is not None
                      else self.coverage.resolve(question, company, form))
            if result.status == MatchStatus.FILLED:
                value = _display(question, result.value)
                sensitive = sensitive or self._sensitive_answer(result)
        entry = _entry(question.label, value, required=question.required, sensitive=sensitive)
        if _is_acknowledgement(question):
            record = self._legal_entry(company, _legal_text(question), question.required)
            entry.update(approval=record["status"], text=record["text"])
        elif value is None and _can_store(question):
            entry.update(field_name=question.field_name, field_type=str(question.field_type),
                         options=[{"label": o.label, "value": o.value}
                                  for o in question.options])
        return entry

    def _legal_entry(self, company: str, text: str, required: bool) -> dict:
        if self.legal.is_approved(company, text):
            status = "approved"
        elif required:
            status = self.legal.require(company, text).status    # queued for approval
        else:
            status = "pending"
        return {"text": text, "required": required, "status": status}

    def _sensitive_answer(self, result: MatchResult) -> bool:
        if result.answer_id is None:
            return False
        try:
            return _is_sensitive(self.answers.get(result.answer_id))
        except NotFound:
            logger.info("Answer %s was deleted meanwhile", result.answer_id)
            return True

    def _stored_entries(self, item: QueueItem, posting: Posting | None) -> list[dict]:
        """For a form that could not be read ahead: the stored profile and standing
        answers, each put to resolve() as if the form asked it."""
        here = _suffixes(posting) if posting else ()
        company = normalise_question(item.company)
        entries: dict[str, dict] = {}
        # What follows from the owner's facts, in the wording of the shared questions.
        places = read_places(posting.record.location) if posting else []
        wordings = {q.key: q.question for q in standard_questions(
            sorted({p.country for p in places if p.country in COUNTRY_CODES}))}
        for answer in self.answers.list_all():
            # Legal choices belong to the form that asks them; essays are not facts.
            if (answer.key in (AGREED, EXCEPTIONS)       # lists of ticks, not facts to copy
                    or answer.kind not in ("profile", "standing")
                    or answer.category == Category.LEGAL
                    or (answer.company and normalise_question(answer.company) != company)):
                continue
            label = answer.question
            if LOCATION_QUALIFIER in label and not (here and label.endswith(here)):
                continue                      # answered for another location
            key = normalise_question(label)
            if key in entries:
                continue
            question = Question(field_name="", label=label, field_type=FieldType.TEXT,
                                required=False, category=answer.category)
            result = self.coverage.resolve(question, item.company)
            value = (_display(question, result.value)
                     if result.status == MatchStatus.FILLED else None)
            entries[key] = _entry(label, value, required=False,
                                  sensitive=_is_sensitive(answer))
        for key, answer in known_answers(self.answers.list_all(), item.company).items():
            wording = wordings.get(key)
            if wording and answer.source in (DERIVED, PER_COMPANY):
                value = _yes_no(answer.value)
                entries.setdefault(normalise_question(wording), _entry(
                    wording, value, required=False, sensitive=_is_sensitive(answer)))
        return list(entries.values())


def _can_store(question: Question) -> bool:
    return (question.field_type not in (FieldType.FILE, FieldType.UNSUPPORTED)
            and not _is_acknowledgement(question) and not shared.differs_per_job(question))


def _yes_no(value) -> str:
    return ("Yes" if value else "No") if isinstance(value, bool) else str(value)


def _is_sensitive(answer: Answer) -> bool:
    return answer.category in SENSITIVE_CATEGORIES or answer.key in SENSITIVE_KEYS


def _entry(label: str, value: str | None, *, required: bool, sensitive: bool) -> dict:
    return {"label": label, "value": value, "answered": value is not None,
            "required": required, "sensitive": sensitive}


def _display(question: Question, value: object) -> str:
    """The text the owner reads on the form: option labels, not option values."""
    if isinstance(value, bool):
        return t("ready-queue.sheet.tick" if value else "ready-queue.sheet.no_tick")
    labels = {o.value: o.label for o in question.options}
    values = value if isinstance(value, list) else [value]
    return ", ".join(labels.get(str(v), str(v)) for v in values)
