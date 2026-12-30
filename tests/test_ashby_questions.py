"""Coverage of Ashby postings (#178), whose questions no reader fetches."""

from __future__ import annotations

from dataclasses import replace

from answers.coverage import CoverageService
from answers.matching import Matcher
from answers.models import Answer, Category, FieldType, MatchStatus, Option, Question
from core.events import EventBus
from monitor.models import Platform
from tests.test_coverage import Legal, Postings, Store, posting

PLACE = "Are you authorized to work in the country in which this role is located?"
IN = "Are you legally authorized to work in "


class Answers:
    def __init__(self, **values) -> None:
        self.items = [
            Answer(id=i, kind="profile", key=f"profile.{key}", question=key, value=value,
                   value_type="text", category=Category.GENERAL, company=None,
                   source="import", aliases=(), rejected=(), created_at="", updated_at="")
            for i, (key, value) in enumerate(values.items(), 1)
        ]

    def add(self, question: str, value: str, key: str) -> None:
        self.items.append(Answer(
            id=len(self.items) + 1, kind="standing", key=key, question=question,
            value=value, value_type="choice", category=Category.ELIGIBILITY, company=None,
            source="needs_answer", aliases=(), rejected=(), created_at="", updated_at=""))

    def list_all(self):
        return self.items


def ashby_posting(location="Austin, TX"):
    return posting(platform=Platform.ASHBY, updated_at=None, location=location)


def service(answers, readers=None):
    postings = Postings(ashby_posting())
    return CoverageService(postings, Store(), readers or {}, answers, Matcher(), Legal(),
                           None, EventBus()), postings


# As Ashby words them: the place is not named, and a consent box carries its legal text.
FORM = (
    Question("_systemfield_name", "Name", FieldType.TEXT, True),
    Question("w", PLACE, FieldType.SINGLE_SELECT, True,
             options=(Option("Yes", "Yes"), Option("No", "No"))),
    Question("c", "Consent", FieldType.BOOLEAN, True, description="I agree.",
             category=Category.LEGAL),
)


def test_coverage_is_unknown_until_the_form_has_been_read():
    coverage, _ = service(Answers(first_name="Jane", last_name="Doe"))
    assert coverage.refresh_posting(1).status == "unknown"

    coverage.record_discovered(1, FORM)
    found = coverage.store.saved[1]

    assert (found.status, found.required_total, found.required_filled) == ("gaps", 3, 1)
    assert [g.question for g in found.gaps] == [IN + "the United States?"]
    assert len(found.legal_pending) == 1
    assert coverage.legal.queued == [("Acme", "Consent\nI agree.")]


def test_location_answer_follows_the_posting():
    answers = Answers()
    coverage, postings = service(answers)
    coverage.record_discovered(1, FORM)
    here = IN + "the United States?"
    answers.add(here, "Yes", "shared.work_authorization.US")
    assert here not in [g.question for g in coverage.refresh_posting(1).gaps]

    moved = ashby_posting("London")
    postings.items[1] = replace(moved, record=replace(moved.record, location="London"))
    assert IN + "the United Kingdom?" in [
        g.question for g in coverage.refresh_posting(1).gaps]

    unqualified = Question("w", PLACE, FieldType.SINGLE_SELECT, True)
    assert coverage.resolve(unqualified, "Acme").status == MatchStatus.NEEDS_ANSWER


def test_full_name_needs_both_stored_parts():
    asked = Question("_systemfield_name", "Name", FieldType.TEXT, True)
    both, _ = service(Answers(first_name="Jane", last_name="Doe"))
    one, _ = service(Answers(first_name="Jane"))
    assert both.resolve(asked, "Acme").value == "Jane Doe"
    assert one.resolve(asked, "Acme").status == MatchStatus.NEEDS_ANSWER


def test_a_platform_with_a_reader_is_not_overwritten():
    coverage, _ = service(Answers(), readers={Platform.ASHBY: object()})
    coverage.record_discovered(1, [Question("a", "A", FieldType.TEXT, True)])
    assert coverage.store.questions == {}
