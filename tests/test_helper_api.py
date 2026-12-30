"""The helper's endpoints (#254) on the real stores."""
# ruff: noqa: F401, F811

from __future__ import annotations

import pytest

from answers.models import FieldType, Question
from applyflow.helper import EXTENSION_DIR
from applyflow.models import ItemState
from db.connection import connect
from routes.helper import helper_bp
from tests.test_answer_sheet import (
    GREENHOUSE_URL,
    answer,
    fakes,
    item,
    save_questions,
)
from tests.test_answer_sheet import world as sheet_world

NAME = {"id": "first_name", "kind": "text", "label": "First Name", "required": True}
COLOUR = {"id": "question_5", "kind": "text", "label": "Favourite colour", "required": True}
RESUME = {"id": "resume", "kind": "file", "label": "Resume/CV", "required": True}


@pytest.fixture
def world(sheet_world):
    sheet_world.client.application.register_blueprint(helper_bp)
    save_questions(sheet_world, Question("first_name", "First Name", FieldType.TEXT, True),
                   Question("question_5", "Favourite colour", FieldType.TEXT, True))
    answer(sheet_world, "First name", "Jane", kind="profile", key="profile.first_name")
    sheet_world.svc.queue.refresh()
    return sheet_world


def _post(world, path, body=None, platform="greenhouse"):
    return world.client.post(f"/api/queue/{item(world, platform).id}/helper/{path}", json=body)


def test_start_and_answers(world):
    assert world.client.get("/api/helper").get_json() == {"folder": str(EXTENSION_DIR)}
    start = _post(world, "start").get_json()
    assert start["url"] == GREENHOUSE_URL and start["resume"] == "resume.pdf"
    plan = _post(world, "answers",
                 {"url": GREENHOUSE_URL, "fields": [NAME, COLOUR, RESUME]}).get_json()
    assert plan["actions"] == [{"id": "first_name", "do": "text", "value": "Jane"},
                               {"id": "resume", "do": "resume"}]
    assert plan["left"] == [{"id": "question_5", "label": "Favourite colour"}]
    assert plan["keep"] == ["question_5"]
    assert item(world, "greenhouse").state == ItemState.PREPARED     # nothing recorded yet


def test_a_confirmation_is_recorded_with_its_text_and_the_owner_s_answer_is_kept(world):
    target = item(world, "greenhouse")
    _post(world, "answers", {"url": GREENHOUSE_URL, "fields": [RESUME]})
    page = {"url": GREENHOUSE_URL + "/confirmation", "text": "Thank you for applying.",
            "typed": [{"field": COLOUR, "value": "Green"}]}
    # Dismissed meanwhile, for example because a filter changed: the proof still counts.
    world.svc.queue_store.transition(target.id, ItemState.DISMISSED)
    assert _post(world, "finished", page).get_json() == {"applied": True}
    proof = world.svc.evidence.for_queue(target.id)[-1]
    assert (proof.kind, proof.confirmation_text) == ("confirmation", "Thank you for applying.")
    assert proof.screenshot_path is None and proof.url.endswith("/confirmation")
    assert world.svc.applications.is_applied("greenhouse", "figma-1")
    with connect(world.svc.evidence.db_path) as conn:
        assert str(world.resume) in [r[0] for r in conn.execute(
            "SELECT resume_path FROM applications")]
    assert ("Favourite colour", "Green") in [
        (a.question, a.value) for a in world.svc.answers.list_all()]
    assert _post(world, "finished", page).status_code == 409         # only once
    assert _post(world, "start").status_code == 409


def test_other_pages_and_malformed_requests_are_refused(world):
    good = {"url": GREENHOUSE_URL, "fields": [NAME]}
    for path, body in (
        ("answers", None), ("answers", {**good, "url": "https://evil.test/"}),
        ("answers", {**good, "url": 5}), ("answers", {**good, "fields": "x"}),
        ("place", {"field": NAME}), ("place", {"field": NAME, "labels": [1]}),
        ("finished", {"url": GREENHOUSE_URL}),
        ("finished", {"url": "https://evil.test/confirmation", "text": "Thank you for applying."}),
        ("finished", {"url": GREENHOUSE_URL, "text": "x", "typed": [5]}),
        ("finished", {"url": GREENHOUSE_URL, "text": "x", "typed": [{"field": NAME, "value": 5}]}),
    ):
        assert _post(world, path, body).status_code == 400, (path, body)
    assert not world.svc.applications.is_applied("greenhouse", "figma-1")
    assert world.client.post("/api/queue/999/helper/start").status_code == 404
    assert _post(world, "start", platform="ashby").get_json()["code"] == "employer_hosted"


def test_the_place_is_chosen_only_when_it_is_the_only_match(world):
    field = {"id": "candidate-location", "kind": "select", "label": "Location (City)"}
    answer(world, "Location (City)", "Springfield, IL", kind="profile", key="profile.location")
    labels = ["Springfield, Illinois, United States", "Springfield, Missouri, United States"]
    reply = _post(world, "place", {"field": field, "labels": labels}).get_json()
    assert reply == {"label": labels[0]}
    assert _post(world, "place", {"field": field, "labels": labels[1:]}).get_json() == {
        "label": None}


def test_the_company_s_limit_holds_for_the_helper_too(world, monkeypatch):
    target = item(world, "greenhouse")
    monkeypatch.setattr(world.svc.queue, "_holds", lambda: {target.id: object()})
    assert _post(world, "start").get_json()["code"] == "company_limit"
