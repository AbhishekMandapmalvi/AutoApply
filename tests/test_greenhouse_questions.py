"""The Greenhouse question reader (#151) against saved real responses."""

from __future__ import annotations

import copy
import json

import pytest

from answers.models import Category, FieldType, Option
from core.request_guard import ChallengeBlocked, GuardResponse
from monitor.feeds.greenhouse_questions import (
    GreenhouseQuestionReader,
    create_question_reader,
    parse_questions,
)
from monitor.models import FeedFormatError
from tests.real_fixtures import load_fixture

BOARDS = ["anthropic", "databricks", "figma", "stripe"]


class FakeGuard:
    def __init__(self, body: bytes = b"", error: Exception | None = None) -> None:
        self.body = body
        self.error = error
        self.urls: list[str] = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        if self.error:
            raise self.error
        return GuardResponse(200, url, {}, self.body)


def fixture(board):
    return load_fixture("greenhouse", f"job_questions_{board}")


def parsed(data, board="b"):
    return parse_questions(data, board, str(data["id"]))


def raw_entries(data):
    entries = list(data.get("questions") or []) + list(data.get("location_questions") or [])
    for block in data.get("compliance") or []:
        entries += block["questions"]
    return [e for e in entries
            if any(f["type"] != "input_hidden" for f in e["fields"])]


@pytest.mark.parametrize("board", BOARDS)
def test_every_visible_question_of_a_saved_list_is_kept(board):
    data = fixture(board)
    found = parsed(data, board)
    extra = 1 if data.get("education") == "education_required" else 0
    assert len(found.questions) == len(raw_entries(data)) + extra
    assert sum(q.required for q in found.questions) == (
        sum(bool(e["required"]) for e in raw_entries(data)) + extra)
    assert found.platform == "greenhouse"
    assert found.posting_id == str(data["id"])
    assert found.legal_texts == ()
    assert not {"latitude", "longitude"} & {q.field_name for q in found.questions}
    assert all(q.field_type != FieldType.UNSUPPORTED
               for q in found.questions if q.field_name != "education")


def test_field_types_options_sections_and_categories():
    questions = {q.field_name: q for q in parsed(fixture("databricks")).questions}
    assert questions["first_name"].field_type == FieldType.TEXT
    assert questions["resume"].field_type == FieldType.FILE      # not resume_text
    select = questions["question_36863742002"]
    assert select.field_type == FieldType.SINGLE_SELECT
    assert [o.label for o in select.options] == ["Yes", "No"]
    assert all(isinstance(o, Option) and isinstance(o.value, str) for o in select.options)
    assert questions["question_36863745002[]"].field_type == FieldType.MULTI_SELECT
    assert questions["location"].section == "location"
    gender = questions["gender"]
    assert (gender.section, gender.category, gender.required) == (
        "compliance", Category.DEMOGRAPHIC, False)


def test_descriptions_are_plain_text():
    described = [q for q in parsed(fixture("anthropic")).questions if q.description]
    assert described
    for question in described:
        assert "<p" not in question.description and "&lt;" not in question.description


def test_required_education_is_listed_as_unsupported():
    education = [q for q in parsed(fixture("stripe")).questions
                 if q.field_name == "education"]
    assert [(q.field_type, q.required) for q in education] == [(FieldType.UNSUPPORTED, True)]


def test_unknown_field_type_is_kept_as_unsupported():
    data = copy.deepcopy(fixture("figma"))
    data["questions"][0]["fields"][0]["type"] = "input_signature"
    question = parsed(data).questions[0]
    assert (question.field_type, question.required) == (FieldType.UNSUPPORTED, True)


def test_demographic_questions_documented_shape_unverified():
    """No saved real response has demographic questions: this shape follows the
    platform's documentation and is unverified."""
    data = copy.deepcopy(fixture("figma"))
    data["demographic_questions"] = {"header": "h", "questions": [{
        "id": 41, "label": "Gender identity", "required": True,
        "type": "multi_value_multi_select",
        "answer_options": [{"id": 7, "label": "Decline", "free_form": False}],
    }]}
    question = parsed(data).questions[-1]
    assert question.field_name == "41"
    assert question.field_type == FieldType.MULTI_SELECT
    assert question.category == Category.DEMOGRAPHIC
    assert question.section == "demographic"
    assert question.options == (Option("Decline", "7"),)

    data["demographic_questions"]["questions"][0]["type"] = "input_hidden"
    assert all(q.field_name != "41" for q in parsed(data).questions)


def test_null_and_absent_sections_are_allowed():
    data = {"id": 1, "compliance": None, "location_questions": None}
    assert parsed(data).questions == ()


def _broken(mutate):
    data = copy.deepcopy(fixture("figma"))
    mutate(data)
    return data


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(questions="x"),
    lambda d: d["questions"].append("x"),
    lambda d: d["questions"][0].update(fields=[]),
    lambda d: d["questions"][0].update(label=None),
    lambda d: d["questions"][0]["fields"][0].update(name=None),
    lambda d: d["questions"][1]["fields"][0].update(name="first_name"),
    lambda d: d["questions"][5]["fields"][0].update(values=[{"label": "x"}]),
    lambda d: d.update(demographic_questions={"questions": [{"label": "x"}]}),
    lambda d: d.update(id=2),
], ids=["not-a-list", "not-an-object", "no-fields", "no-label", "no-name",
        "duplicate-name", "option-without-value", "demographic-without-id", "other-posting"])
def test_an_incomplete_response_is_rejected_whole(mutate):
    requested = str(fixture("figma")["id"])
    with pytest.raises(FeedFormatError):
        parse_questions(_broken(mutate), "figma", requested)


def test_fetch_goes_through_the_guard():
    data = fixture("figma")
    guard = FakeGuard(json.dumps(data).encode())
    reader = create_question_reader(guard)
    assert isinstance(reader, GreenhouseQuestionReader)
    found = reader.fetch("a board/x", str(data["id"]))
    assert guard.urls == [
        "https://boards-api.greenhouse.io/v1/boards/a%20board%2Fx/jobs/"
        f"{data['id']}?questions=true"]
    assert found.board_id == "a board/x"


def test_fetch_errors():
    with pytest.raises(FeedFormatError):
        GreenhouseQuestionReader(FakeGuard(b"{truncated")).fetch("b", "1")
    with pytest.raises(ChallengeBlocked):
        GreenhouseQuestionReader(FakeGuard(error=ChallengeBlocked("x"))).fetch("b", "1")
