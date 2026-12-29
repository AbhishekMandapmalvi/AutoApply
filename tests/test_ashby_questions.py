"""Ashby questions and coverage (#178): one DOM-to-Question function, no fetching reader.

The pages are WRITTEN FOR THE TESTS from Ashby's documented class hooks
(``tests/ashby_pages.py``); no rendered Ashby form has been saved.
"""

# ruff: noqa: F811  (imported fixtures are used as parameters)

from __future__ import annotations

import importlib.util
from dataclasses import replace

import pytest

from answers.coverage import CoverageService
from answers.matching import Matcher
from answers.models import Answer, Category, FieldType, MatchStatus, Question
from applyflow.evidence import ConfirmationDetector
from applyflow.models import PageSignal, PrepareOutcome, PrepareResult
from applyflow.preparers.ashby import read_fields
from core.events import EventBus
from monitor.models import Platform
from tests.ashby_pages import choices, entry, page, text_input
from tests.real_fixtures import load_fixture
from tests.test_coverage import Legal, Postings, Store, posting
from tests.test_queue_service import build
from tests.ui_harness import ui_browser, ui_page  # noqa: F401

PLACE = "Are you authorized to work in the country in which this role is located?"
IN = "Are you legally authorized to work in "


def read(browser_page, body, known=None):
    browser_page.set_content(body)
    return [f.question for f in read_fields(browser_page.main_frame, known or {})]


def test_dom_yields_the_question_contract(ui_page):
    survey = entry("Gender", choices("g", ["Woman", "Man", "Decline"]), required=False)
    found = read(ui_page, page(
        entry("Name", text_input("_systemfield_name")),
        entry("Email", text_input("_systemfield_email", "email")),
        entry("Essay", "<textarea id='e'></textarea>", required=False,
              description="Keep it short."),
        entry("Score", "<div>1 2 3</div>"),
        survey=survey,
    ))

    assert [(q.field_name, q.field_type, q.required) for q in found] == [
        ("_systemfield_name", FieldType.TEXT, True),
        ("email", FieldType.TEXT, True),
        ("e", FieldType.LONG_TEXT, False),
        ("score", FieldType.UNSUPPORTED, True),
        ("g", FieldType.SINGLE_SELECT, False),
    ]
    assert found[2].description == "Keep it short."
    assert found[4].category == Category.DEMOGRAPHIC
    assert [o.label for o in found[4].options] == ["Woman", "Man", "Decline"]


def test_without_any_recognised_required_mark_everything_is_required(ui_page):
    found = read(ui_page, page(entry("A", text_input("a"), required=False),
                               entry("B", text_input("b"), required=False)))
    assert all(q.required for q in found)


def test_a_saved_real_response_holds_no_questions(ui_page):
    ui_page.route("**/*", lambda route: route.abort())
    assert read(ui_page, load_fixture("ashby", "application_page_linear")) == []


def test_no_fetching_question_reader_exists():
    assert importlib.util.find_spec("monitor.feeds.ashby_questions") is None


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


def page_questions(ui_page):
    return read(ui_page, page(
        entry("Name", text_input("_systemfield_name")),
        entry(PLACE, choices("w", ["Yes", "No"]), path="w"),
        entry("Consent", "<input type='checkbox' id='c'><label for='c'>I agree.</label>"),
    ))


def test_coverage_is_unknown_until_the_form_has_been_read(ui_page):
    coverage, _ = service(Answers(first_name="Jane", last_name="Doe"))
    assert coverage.refresh_posting(1).status == "unknown"

    coverage.record_discovered(1, page_questions(ui_page))
    found = coverage.store.saved[1]

    assert (found.status, found.required_total, found.required_filled) == ("gaps", 3, 1)
    assert [g.question for g in found.gaps] == [IN + "the United States?"]
    assert len(found.legal_pending) == 1
    assert coverage.legal.queued == [("Acme", "Consent\nI agree.")]


def test_location_answer_follows_the_posting(ui_page):
    answers = Answers()
    coverage, postings = service(answers)
    coverage.record_discovered(1, page_questions(ui_page))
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


@pytest.mark.parametrize("fails", [False, True])
def test_the_queue_saves_what_the_preparer_read(tmp_path, fails):
    asked = Question("a", "A", FieldType.TEXT, True)
    saved: list = []

    class Preparer:
        def form_urls(self, item):
            return ["https://example.com/form"]

        def prepare(self, browser_page, request):
            return PrepareResult(PrepareOutcome.READY, discovered=(asked,))

    def record(posting_id, questions):
        if fails:
            raise RuntimeError("database")
        saved.append((posting_id, questions))

    queue = build(tmp_path, preparers={"greenhouse": Preparer()}, coverage=type(
        "Coverage", (), {"resolve": None, "record_discovered": staticmethod(record)})())
    queue.refresh()
    item = queue.open_next(auto_advance=False)
    queue.run_once()

    assert str(queue.store.get(item.id).state) == "ready"
    assert saved == ([] if fails else [(item.posting_id, (asked,))])


@pytest.mark.parametrize(("body", "signal"), [
    ("<div class='ashby-application-form-success-container'>"
     "Your application was successfully submitted.</div>", PageSignal.CONFIRMED),
    (page(entry("A", text_input("a"))), PageSignal.FORM_OPEN),
    (page(entry("A", text_input("a")),
          after="<div class='ashby-application-form-failure-container'>Flagged</div>"),
     PageSignal.VALIDATION_ERROR),
])
def test_confirmation_patterns(ui_page, body, signal):
    url = "https://jobs.ashbyhq.com/example/abc/application"
    ui_page.route("**/*", lambda route: route.abort())
    ui_page.route(url, lambda route: route.fulfill(body=body, content_type="text/html"))
    ui_page.goto(url)
    assert ConfirmationDetector().classify(ui_page, "ashby").signal == signal
