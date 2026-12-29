"""Coverage per posting (#151), with fakes for the matcher, legal and resume."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import answers.coverage as coverage_module
from answers.coverage import CoverageService
from answers.models import (
    Category,
    FieldType,
    LegalText,
    MatchResult,
    MatchStatus,
    Option,
    Question,
    QuestionSet,
    normalise_question,
)
from core.events import EventBus
from core.request_guard import RequestFailed
from db.errors import NotFound
from monitor.feeds.greenhouse_questions import parse_questions
from monitor.models import Platform, Posting, PostingRecord
from tests.real_fixtures import load_fixture


def fake_classify(label, description, declared):
    text = f"{label} {description}".casefold()
    if declared != Category.GENERAL:
        return declared
    if "sponsorship" in text or "authorized" in text:
        return Category.ELIGIBILITY
    if "agree" in text or "acknowledge" in text:
        return Category.LEGAL
    return declared


@pytest.fixture(autouse=True)
def _classify(monkeypatch):
    monkeypatch.setattr(coverage_module, "classify_category", fake_classify)


class FakeMatcher:
    """`answers` maps a normalised question to a MatchResult."""

    def __init__(self) -> None:
        self.asked: list[Question] = []

    def match(self, question, answers, *, company):
        self.asked.append(question)
        return dict(answers).get(
            normalise_question(question.label),
            MatchResult(MatchStatus.NEEDS_ANSWER, "none"))


class Store:
    def __init__(self) -> None:
        self.questions: dict = {}
        self.saved: dict = {}

    def get_questions(self, posting_id, version):
        return self.questions.get((posting_id, version))

    def save_questions(self, posting_id, version, questions):
        self.questions[(posting_id, version)] = questions

    def save(self, coverage):
        self.saved[coverage.posting_id] = coverage


class Legal:
    def __init__(self) -> None:
        self.approved: set = set()
        self.queued: list = []

    def is_approved(self, employer, text):
        return (employer, text) in self.approved

    def require(self, employer, text):
        if (employer, text) not in self.queued:
            self.queued.append((employer, text))
        return SimpleNamespace(id=self.queued.index((employer, text)) + 1)


class Reader:
    platform = "greenhouse"

    def __init__(self, result) -> None:
        self.result = result
        self.calls = 0

    def fetch(self, board_id, posting_id):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def posting(posting_id=1, platform=Platform.GREENHOUSE, updated_at="2026-01-01T00:00:00Z"):
    record = PostingRecord(platform, "board", str(posting_id), "Role", "u", "a",
                           updated_at=updated_at)
    return Posting(posting_id, 1, "Acme", record, "2025-01-01T00:00:00Z",
                   "2026-01-01T00:00:00Z", None, "new", "none", 80, True, None)


class Postings:
    def __init__(self, *items) -> None:
        self.items = {p.id: p for p in items}
        self.listed = list(items)

    def get(self, posting_id):
        if posting_id not in self.items:
            raise NotFound()
        return self.items[posting_id]

    def list_actionable(self):
        return self.listed


def build(questions=(), *, legal_texts=(), postings=None, answers=None, resume=True,
          result=None, platform="greenhouse"):
    found = result or QuestionSet("greenhouse", "board", "1", tuple(questions),
                                  tuple(legal_texts))
    reader, bus = Reader(found), EventBus()
    service = CoverageService(
        postings or Postings(posting()), Store(), {platform: reader},
        SimpleNamespace(list_all=lambda: list((answers or {}).items())),
        FakeMatcher(), Legal(), SimpleNamespace(available=lambda: resume), bus)
    return service, reader, bus


def q(name, label, field_type=FieldType.TEXT, required=True, options=(), **kwargs):
    return Question(name, label, field_type, required, options=tuple(options), **kwargs)


FILLED = MatchResult(MatchStatus.FILLED, "exact", 1.0, "x")
YES_NO = (Option("Yes", "1"), Option("No", "0"))
ONE = (Option("I agree", "9"),)


def accounted(result):
    return result.required_filled + len(result.gaps) + len(result.legal_pending)


def test_filled_and_gaps_count_only_required_questions():
    near = MatchResult(MatchStatus.CONFIRM, "near", 0.9, answer_id=7)
    service, _, _ = build(
        [q("a", "Name"), q("b", "City"), q("c", "Town you live in"),
         q("d", "Optional", required=False)],
        answers={"name": FILLED, "town you live in": near})
    result = service.refresh_posting(1)
    assert (result.status, result.required_total, result.required_filled) == ("gaps", 3, 1)
    assert [g.field_name for g in result.gaps] == ["b", "c"]
    assert (result.gaps[0].suggestion_answer_id, result.gaps[1].suggestion_answer_id) == (None, 7)
    assert result.gaps[1].suggestion_confidence == 0.9
    assert service.store.saved[1] == result


def test_all_answered_is_complete():
    service, _, _ = build([q("a", "Name")], answers={"name": FILLED})
    assert service.refresh_posting(1).status == "complete"


@pytest.mark.parametrize(("name", "label", "resume", "filled"), [
    ("resume", "Resume/CV", True, 1),
    ("resume", "Resume/CV", False, 0),
    ("_systemfield_resume", "Upload", True, 1),
    ("question_1", "Your CV", True, 1),
    ("cover_letter", "Cover Letter", True, 0),
    ("question_2", "Transcript", True, 0),
])
def test_only_a_resume_file_is_filled_by_the_resume(name, label, resume, filled):
    service, _, _ = build([q(name, label, FieldType.FILE)], resume=resume)
    result = service.refresh_posting(1)
    assert result.required_filled == filled
    assert accounted(result) == 1
    assert service.matcher.asked == []


def test_unsupported_is_a_gap_even_with_a_matching_answer():
    service, _, _ = build([q("a", "Name", FieldType.UNSUPPORTED)], answers={"name": FILLED})
    result = service.refresh_posting(1)
    assert [g.field_type for g in result.gaps] == [FieldType.UNSUPPORTED]


@pytest.mark.parametrize("question", [
    q("a", "Do you agree?", FieldType.BOOLEAN),
    q("a", "Arbitration", FieldType.SINGLE_SELECT, options=ONE, description="Please agree"),
])
def test_legal_acknowledgement_is_filled_only_by_approval(question):
    answered = {normalise_question(question.label): FILLED}
    service, _, _ = build([question, q("b", question.label, question.field_type,
                                       options=question.options,
                                       description=question.description)],
                          answers=answered)
    result = service.refresh_posting(1)
    assert result.status == "gaps"
    assert result.gaps == ()
    assert result.legal_pending == (1,)            # one text, listed once
    assert service.matcher.asked == []

    text = service.legal.queued[0][1]
    assert question.label in text and all(o.label in text for o in question.options)
    service.legal.approved.add(("Acme", text))
    again = service.refresh_posting(1)
    assert (again.status, again.required_filled, again.legal_pending) == ("complete", 2, ())


def test_legal_select_with_several_options_is_an_ordinary_gap():
    service, _, _ = build([q("a", "Do you agree?", FieldType.SINGLE_SELECT, options=YES_NO)])
    result = service.refresh_posting(1)
    assert [g.category for g in result.gaps] == [Category.LEGAL]
    assert result.legal_pending == ()


def test_required_legal_texts_count():
    service, _, _ = build(legal_texts=[LegalText("c", "Consent text", True),
                                       LegalText("d", "Optional text", False)])
    result = service.refresh_posting(1)
    assert (result.required_total, result.legal_pending) == (1, (1,))
    service.legal.approved.add(("Acme", "Consent text"))
    assert service.refresh_posting(1).status == "complete"


def test_resolve_uses_the_classified_category():
    service, _, _ = build(answers={"do you need sponsorship": FILLED})
    question = q("a", "Do you need sponsorship?", FieldType.BOOLEAN)
    assert service.resolve(question, "Acme") == FILLED
    assert service.matcher.asked[0].category == Category.ELIGIBILITY

    ack = q("b", "I agree", FieldType.SINGLE_SELECT, options=ONE)
    assert service.resolve(ack, "Acme").reason == "protected"
    service.legal.approved.add(("Acme", "I agree\n\nI agree"))
    assert service.resolve(ack, "Acme").value == "9"
    box = q("c", "I agree", FieldType.BOOLEAN)
    service.legal.approved.add(("Acme", "I agree\n"))
    assert service.resolve(box, "Acme").value is True


def test_questions_are_cached_until_the_posting_changes():
    service, reader, _ = build([q("a", "Name")])
    service.refresh_posting(1)
    service.refresh_posting(1)
    assert reader.calls == 1
    service.postings.items[1] = posting(updated_at="2026-02-01T00:00:00Z")
    service.refresh_posting(1)
    assert reader.calls == 2
    service.postings.items[1] = posting(updated_at=None)     # first_seen_at instead
    service.refresh_posting(1)
    service.refresh_posting(1)
    assert reader.calls == 3
    assert (1, "2025-01-01T00:00:00Z") in service.store.questions


def test_platform_without_a_reader_is_unknown():
    service, reader, _ = build([q("a", "Name")], postings=Postings(posting(1, Platform.LEVER)))
    assert service.refresh_posting(1).status == "unknown"
    assert reader.calls == 0


def test_an_empty_question_list_is_never_complete():
    service, _, _ = build([])
    assert service.refresh_posting(1).status == "unknown"


@pytest.mark.parametrize(("error", "code"), [
    (RequestFailed("x", status=404), "request_failed"),
    (RuntimeError("boom"), "internal_error"),
])
def test_a_failed_check_is_saved_as_error(error, code):
    service, _, _ = build(result=error)
    result = service.refresh_posting(1)
    assert (result.status, result.error_code) == ("error", code)
    assert service.store.saved[1] == result
    assert service.store.questions == {}


def test_refresh_all_isolates_postings_and_publishes_once():
    postings = Postings(posting(1), posting(2), posting(3))
    del postings.items[2]                                    # removed meanwhile
    service, _, bus = build([q("a", "Name")], postings=postings)
    save = service.store.save

    def failing(result):
        if result.posting_id == 3:
            raise OSError("disk")
        save(result)

    service.store.save = failing
    assert service.refresh_all() == 1
    assert list(service.store.saved) == [1]
    assert bus.drain() == [("coverage_updated", {"postings": 1})]


def test_an_unknown_posting_raises():
    service, _, _ = build()
    with pytest.raises(NotFound):
        service.refresh_posting(99)


@pytest.mark.parametrize("board", ["anthropic", "databricks", "figma", "stripe"])
def test_every_required_question_of_a_saved_list_is_accounted_for(board):
    data = load_fixture("greenhouse", f"job_questions_{board}")
    found = parse_questions(data, board, str(data["id"]))
    answers = {"first name": FILLED, "last name": FILLED, "email": FILLED}
    service, _, _ = build(result=found, answers=answers)
    result = service.refresh_posting(1)
    required = [x for x in found.questions if x.required]
    assert result.required_total == len(required)
    assert accounted(result) <= result.required_total
    listed = {g.field_name for g in result.gaps}
    pending_texts = [text for _, text in service.legal.queued]
    for question in required:
        answered = (normalise_question(question.label) in answers
                    or question.field_name == "resume")
        legal = any(text.startswith(question.label + "\n") for text in pending_texts)
        assert answered or legal or question.field_name in listed, question.label
    assert result.status == "gaps"
