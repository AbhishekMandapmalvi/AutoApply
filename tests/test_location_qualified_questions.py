"""The form preparer and coverage together: an answer about the right to work in one
place must reach the form there, and must never fill a posting somewhere else."""

from __future__ import annotations

from dataclasses import replace

import pytest

from answers.coverage import CoverageService
from answers.matching import Matcher
from answers.models import Answer, Category, FieldType, MatchStatus, Option, Question, QuestionSet
from applyflow.preparers.greenhouse import create_preparer
from core.events import EventBus
from tests.test_coverage import Legal, Postings, Reader, Store, posting

PAGE_LABEL = "Are you legally authorized to work in the country in which this role is located?"
FIELD = "question_1"


class Answers:
    def __init__(self) -> None:
        self.items: list[Answer] = []

    def list_all(self):
        return self.items


def at(location, posting_id):
    found = posting(posting_id)
    return replace(found, record=replace(found.record, location=location))


def ask_on_form(service, store_questions):
    """What the preparer asks when the page shows its own wording."""
    known = {q.field_name: q for q in store_questions.questions}
    dom = {"id": FIELD, "kind": "select", "label": PAGE_LABEL, "description": "",
           "required": True, "demographic": False, "options": []}
    preparer = create_preparer()
    question = preparer._with_options(
        preparer._question(dom, known), ["Yes", "No"], known[FIELD])
    return service.resolve(question, "Acme")


@pytest.fixture
def setup():
    question = Question(field_name=FIELD, label=PAGE_LABEL, required=True,
                        field_type=FieldType.SINGLE_SELECT,
                        options=(Option("Yes", "1"), Option("No", "0")))
    postings = [at("Austin, TX, United States", 1), at("London, United Kingdom", 2)]
    store, answers = Store(), Answers()
    service = CoverageService(
        Postings(*postings), store,
        {"greenhouse": Reader(QuestionSet("greenhouse", "acme", "1", (question,)))},
        answers, Matcher(), Legal(), None, EventBus())
    saved = {p.id: service._questions(p, service.question_readers["greenhouse"])
             for p in postings}
    return service, answers, saved


def test_answer_for_one_location_fills_only_there(setup):
    service, answers, saved = setup
    assert ask_on_form(service, saved[1]).status == MatchStatus.NEEDS_ANSWER

    answers.items.append(Answer(
        id=1, kind="standing", key=None, question=saved[1].questions[0].label, value="Yes",
        value_type="choice", category=Category.ELIGIBILITY, company=None,
        source="needs_answer", aliases=(), rejected=(), created_at="", updated_at=""))

    here = ask_on_form(service, saved[1])
    assert (here.status, here.value) == (MatchStatus.FILLED, "1")
    assert ask_on_form(service, saved[2]).status == MatchStatus.NEEDS_ANSWER


def test_general_answer_never_fills_a_place_question(setup):
    service, answers, saved = setup
    answers.items.append(Answer(
        id=1, kind="standing", key="standing.work_authorization", question=PAGE_LABEL,
        value=True, value_type="boolean", category=Category.ELIGIBILITY, company=None,
        source="import", aliases=(), rejected=(), created_at="", updated_at=""))
    for posting_id in (1, 2):
        assert ask_on_form(service, saved[posting_id]).status == MatchStatus.NEEDS_ANSWER
