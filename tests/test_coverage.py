"""Coverage per posting (#151), with fakes for the matcher, legal and resume."""

from __future__ import annotations

from types import SimpleNamespace
from typing import NamedTuple

import pytest

from answers.coverage import CoverageService
from answers.matching import Matcher
from answers.models import (
    Answer,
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


class Known(NamedTuple):
    question: str            # normalised
    result: MatchResult
    company: str | None = None


class FakeMatcher:
    """Answers each question it knows with the given MatchResult."""

    def __init__(self) -> None:
        self.asked: list[Question] = []

    def match(self, question, answers, *, company):
        self.asked.append(question)
        return {a.question: a.result for a in answers}.get(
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


def posting(posting_id=1, platform=Platform.GREENHOUSE, updated_at="2026-01-01T00:00:00Z",
            location="Austin, TX", company="Acme"):
    record = PostingRecord(platform, "board", str(posting_id), "Role", "u", "a",
                           location=location, updated_at=updated_at)
    return Posting(posting_id, 1, company, record, "2025-01-01T00:00:00Z",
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
        SimpleNamespace(list_all=lambda: [Known(*item) for item in (answers or {}).items()]),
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
    assert service.resolve(question, "Acme").reason == "protected"    # which country?
    assert service.matcher.asked == []
    placed = q("a", "Do you need sponsorship? (job location: X)", FieldType.BOOLEAN)
    service.answers = SimpleNamespace(list_all=lambda: [
        Known("do you need sponsorship job location x", FILLED)])
    assert service.resolve(placed, "Acme") == FILLED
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


WORK = "Are you legally authorized to work in the country in which you are applying?"


def stored(question, value="Yes", company=None, answer_id=1,
           category=Category.ELIGIBILITY):
    return Answer(answer_id, "standing", None, question, value, "choice", category,
                  company, "needs_answer", (), (), "t", "t")


def real(questions, answers, postings):
    """The real matcher over a mutable list of answers."""
    service, reader, _ = build(questions, postings=Postings(*postings))
    service.matcher = Matcher()
    service.answers = SimpleNamespace(list_all=lambda: list(answers))
    return service, reader


def real_question(board, start):
    data = load_fixture("greenhouse", f"job_questions_{board}")
    return next(x for x in parse_questions(data, board, str(data["id"])).questions
                if x.label.startswith(start))


def test_an_answer_for_one_country_does_not_fill_another():
    question = real_question("databricks", "Are you legally authorized")
    answers = [stored(WORK)]             # saved without a place
    us = posting(1, location="Remote - United States")
    uk = posting(2, location="London, United Kingdom")
    us_too = posting(3, location="Remote - United States")
    service, _ = real([question], answers, [us, uk, us_too])
    first = service.refresh_posting(1)
    assert first.required_filled == 0
    gap = first.gaps[0]
    assert gap.question == f"{WORK} (job location: Remote - United States)"
    assert gap.field_name == question.field_name

    answers.append(stored(gap.question, answer_id=2))
    assert service.refresh_posting(1).status == "complete"
    assert service.refresh_posting(3).status == "complete"
    other = service.refresh_posting(2)
    assert other.status == "gaps"
    assert other.gaps[0].question_key != gap.question_key


@pytest.mark.parametrize(("board", "start"), [
    ("anthropic", "Do you require visa sponsorship?"),
    ("anthropic", "Will you now or will you in the future require employment visa"),
    ("databricks", "Do you now or will you in the future need sponsorship"),
    ("figma", "Are you authorized to work in the country"),
    ("stripe", "Are you authorized to work in the location(s)"),
    ("stripe", "Will you require Stripe to sponsor you"),
])
def test_saved_questions_about_an_unnamed_place_are_qualified(board, start):
    service, _ = real([real_question(board, start)], [], [posting(location="Berlin")])
    assert service.refresh_posting(1).gaps[0].question.endswith(" (job location: Berlin)")


@pytest.mark.parametrize(("label", "qualified"), [
    ("Are you legally authorized to work?", True),
    ("Do you require sponsorship?", True),
    ("Are you authorized to work in the United States?", False),
    ("Do you require sponsorship to work in the U.S.?", False),
    ("Do you have the right to work in the UK?", False),
    ("Are you authorized to work in Canada?", False),
    ("Are you authorized to work in the US or the country where this role is based?", True),
    ("Would you require sponsorship from us?", True),
])
def test_only_a_named_country_is_left_alone(label, qualified):
    service, _ = real([q("a", label, FieldType.SINGLE_SELECT, options=YES_NO)], [],
                      [posting()])
    question = service.refresh_posting(1).gaps[0].question
    assert question == (f"{label} (job location: Austin, TX)" if qualified else label)


def test_a_saved_question_naming_a_country_is_left_alone():
    export = real_question("databricks", "Please confirm whether any of the below")
    service, _ = real([export], [], [posting()])
    assert "(job location" not in service.refresh_posting(1).gaps[0].question


def test_a_posting_without_a_location_is_asked_about_itself():
    service, _ = real([q("a", "Do you require sponsorship?")], [],
                      [posting(5, location="")])
    assert service.refresh_posting(5).gaps[0].question == (
        "Do you require sponsorship? (job location: unknown location, posting 5)")


def test_a_changed_location_is_qualified_again():
    service, reader = real([q("a", "Do you require sponsorship?")], [], [posting()])
    service.refresh_posting(1)
    service.refresh_posting(1)
    assert reader.calls == 1
    service.postings.items[1] = posting(location="Paris")
    assert service.refresh_posting(1).gaps[0].question.endswith("(job location: Paris)")
    assert reader.calls == 2


def test_option_labels_decide_the_category():
    follow_up = q("a", "Which of these applies to you?", FieldType.MULTI_SELECT,
                  options=(Option("U.S. citizen", "1"), Option("None of these", "2")))
    service, _ = real([follow_up], [], [posting()])
    assert service.refresh_posting(1).gaps[0].category == Category.ELIGIBILITY


@pytest.mark.parametrize(("company", "status"), [
    (None, "gaps"), ("Other", "gaps"), ("Acme", "complete"),
])
def test_a_legal_choice_fills_only_from_the_same_company(company, status):
    question = q("a", "Do you agree to the terms?", FieldType.SINGLE_SELECT,
                 options=YES_NO)
    answer = stored(question.label, company=company, category=Category.LEGAL)
    service, _ = real([question], [answer], [posting()])
    assert service.refresh_posting(1).status == status
