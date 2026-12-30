"""Needs-your-answer API and screen (#152).

The stores, matcher and coverage service belong to other issues, so these tests use
in-memory fakes that follow the SAD-TASK-032 contracts.
"""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from flask import Flask

from answers.models import (
    Answer,
    Category,
    Coverage,
    FieldType,
    Gap,
    MatchResult,
    MatchStatus,
    Option,
    normalise_question,
    question_key,
)
from core.events import EventBus
from db.errors import Duplicate, NotFound
from routes.needs_answer import needs_answer_bp
from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page


class FakeAnswers:
    def __init__(self):
        self.rows: dict[int, Answer] = {}

    def add(self, new):
        if new.key and any(a.key == new.key and a.company == new.company
                           for a in self.rows.values()):
            raise Duplicate(new.key)
        answer = Answer(
            id=len(self.rows) + 1, kind=new.kind, key=new.key, question=new.question,
            value=new.value, value_type=new.value_type, category=new.category,
            company=new.company, source=new.source, aliases=(), rejected=(),
            created_at="", updated_at="")
        self.rows[answer.id] = answer
        return answer

    def list_all(self):
        return list(self.rows.values())

    def get(self, answer_id):
        if answer_id not in self.rows:
            raise NotFound(str(answer_id))
        return self.rows[answer_id]

    def add_alias(self, answer_id, question, accepted):
        answer, norm = self.get(answer_id), normalise_question(question)
        field = "aliases" if accepted else "rejected"
        self.rows[answer_id] = replace(answer, **{field: (*getattr(answer, field), norm)})


class FakeCoverageService:
    """Exact question or accepted alias fills; company answers stay in their company."""

    def __init__(self, answers, store):
        self.answers = answers
        self.store = store

    def recheck(self, posting_id):
        coverage, company = self.store.get(posting_id), self.store.postings[posting_id][0]
        rejected = {r for a in self.answers.rows.values() for r in a.rejected}
        gaps = tuple(replace(g, suggestion_answer_id=None, suggestion_confidence=None)
                     if normalise_question(g.question) in rejected else g
                     for g in coverage.gaps if self.resolve(
            SimpleNamespace(label=g.question), company).status != MatchStatus.FILLED)
        after = replace(
            coverage, gaps=gaps,
            status="gaps" if gaps or coverage.legal_pending else "complete",
            required_filled=coverage.required_filled + len(coverage.gaps) - len(gaps))
        self.store.save(after)
        return after

    def resolve(self, question, company):
        norm = normalise_question(question.label)
        for a in self.answers.rows.values():
            if a.company in (None, company) and (
                    norm == normalise_question(a.question) or norm in a.aliases):
                return MatchResult(MatchStatus.FILLED, "exact", value=a.value, answer_id=a.id)
        return MatchResult(MatchStatus.NEEDS_ANSWER, "none")


class FakeCoverageStore:
    def __init__(self):
        self.postings: dict[int, tuple[str, str]] = {}
        self.coverage: dict[int, Coverage] = {}
        self.forms: dict[str, list[dict]] = {}

    def add(self, posting_id, company, *gaps, legal=()):
        self.postings[posting_id] = (company, f"Role {posting_id}")
        self.coverage[posting_id] = Coverage(
            posting_id=posting_id, status="gaps", required_total=len(gaps),
            gaps=tuple(gaps), legal_pending=legal)

    def get(self, posting_id):
        return self.coverage.get(posting_id)

    def save(self, coverage):
        self.coverage[coverage.posting_id] = coverage

    def asked_by_company(self):
        return self.forms

    def postings_for(self, key):
        return [p for p, c in self.coverage.items() if any(g.question_key == key for g in c.gaps)]

    def open_gaps(self):
        items: dict[str, dict] = {}
        for posting_id, coverage in self.coverage.items():
            company, title = self.postings[posting_id]
            for gap in coverage.gaps:
                item = items.setdefault(gap.question_key, {
                    "question_key": gap.question_key, "question": gap.question,
                    "field_type": str(gap.field_type), "category": str(gap.category),
                    "options": [{"label": o.label, "value": o.value} for o in gap.options],
                    "postings": [], "posting_count": 0,
                    "suggestion_answer_id": gap.suggestion_answer_id,
                    "suggestion_confidence": gap.suggestion_confidence})
                item["postings"].append(
                    {"id": posting_id, "company_name": company, "title": title})
                item["posting_count"] += 1
        return list(items.values())

    def summary(self):
        statuses = [c.status for c in self.coverage.values()]
        return {"postings": len(statuses), "complete": statuses.count("complete"),
                "with_gaps": statuses.count("gaps"), "unknown": statuses.count("unknown")}


def gap(label, field_type=FieldType.TEXT, *, field="q1", options=(),
        category=Category.GENERAL, suggestion=None):
    opts = tuple(Option(*o) for o in options)
    return Gap(
        question_key=question_key(label, field_type, opts), field_name=field, question=label,
        field_type=field_type, category=category, options=opts,
        suggestion_answer_id=suggestion, suggestion_confidence=0.9 if suggestion else None)


@pytest.fixture
def world():
    answers = FakeAnswers()
    store = FakeCoverageStore()
    return SimpleNamespace(answers=answers, coverage_store=store,
                           coverage=FakeCoverageService(answers, store), bus=EventBus())


@pytest.fixture
def client(world):
    app = Flask(__name__)
    app.register_blueprint(needs_answer_bp)
    app.extensions["autoapply"] = world
    return app.test_client()


def listing(client):
    return client.get("/api/needs-answer").get_json()


def answer(client, g, value, **extra):
    return client.post("/api/needs-answer/answer",
                       json={"question_key": g.question_key, "value": value, **extra})


def confirm(client, g, answer_id, accept):
    return client.post("/api/needs-answer/confirm", json={
        "question_key": g.question_key, "answer_id": answer_id, "accept": accept})


def stored_answer(world, question, value, category=Category.GENERAL):
    return world.answers.add(SimpleNamespace(
        kind="standing", key=None, question=question, value=value, value_type="text",
        category=category, company=None, source="manual"))


def test_question_asked_by_several_postings_appears_once(client, world):
    shared = gap("Preferred office?")
    for posting_id in (1, 2, 3):
        world.coverage_store.add(posting_id, "Acme", shared)
    world.coverage_store.add(4, "Globex", gap("Notice period?"), shared)

    data = listing(client)

    assert data["total"] == 2
    assert data["items"][0]["question"] == "Preferred office?"
    assert data["items"][0]["posting_count"] == 4
    assert data["items"][0]["suggestion"] is None
    assert data["coverage"] == {"postings": 4, "complete": 0, "with_gaps": 4, "unknown": 0}


def test_list_is_paged(client, world):
    world.coverage_store.add(1, "Acme", gap("A?"), gap("B?", field="q2"))
    data = client.get("/api/needs-answer?limit=1&offset=1").get_json()
    assert (len(data["items"]), data["total"]) == (1, 2)


def test_answer_updates_coverage_for_all_affected_postings(client, world):
    shared, other = gap("Preferred office?"), gap("Notice period?", field="q2")
    world.coverage_store.add(1, "Acme", shared)
    world.coverage_store.add(2, "Globex", shared, other)
    world.coverage_store.add(3, "Initech", shared, legal=(7,))

    res = answer(client, shared, "Berlin")

    assert res.get_json() == {"answer_id": 1, "cleared_postings": 3}
    coverage = world.coverage_store.coverage
    assert [coverage[i].status for i in (1, 2, 3)] == ["complete", "gaps", "gaps"]
    assert coverage[1].required_filled == 1
    assert coverage[2].gaps == (other,)
    assert [i["question"] for i in listing(client)["items"]] == ["Notice period?"]
    stored = world.answers.rows[1]
    assert (stored.kind, stored.value, stored.source) == ("standing", "Berlin", "needs_answer")
    assert ("answers_changed", {}) in world.bus.drain()


def test_answer_for_one_company_leaves_the_others_waiting(client, world):
    shared = gap("Why us?", FieldType.LONG_TEXT)
    world.coverage_store.add(1, "Acme", shared)
    world.coverage_store.add(2, "Globex", shared)

    res = answer(client, shared, "Because.", company="Acme")

    assert res.get_json()["cleared_postings"] == 1
    assert (world.answers.rows[1].company, world.answers.rows[1].kind) == ("Acme", "essay")
    assert listing(client)["items"][0]["postings"][0]["company_name"] == "Globex"


@pytest.mark.parametrize("field_type, sent, stored, value_type", [
    (FieldType.SINGLE_SELECT, "11", "Yes", "choice"),
    (FieldType.MULTI_SELECT, ["11", "12"], ["Yes", "No"], "multi_choice"),
    (FieldType.BOOLEAN, True, True, "boolean"),
    (FieldType.NUMBER, "4", 4, "number"),
    (FieldType.NUMBER, 2.5, 2.5, "number"),
    (FieldType.DATE, "2027-01-31", "2027-01-31", "date"),
])
def test_value_is_converted_by_field_type(client, world, field_type, sent, stored, value_type):
    options = (("Yes", "11"), ("No", "12")) if "select" in field_type else ()
    g = gap("Question?", field_type, options=options)
    world.coverage_store.add(1, "Acme", g)

    assert answer(client, g, sent).status_code == 200
    assert (world.answers.rows[1].value, world.answers.rows[1].value_type) == (stored, value_type)


@pytest.mark.parametrize("field_type, value", [
    (FieldType.TEXT, "  "), (FieldType.TEXT, "x" * 10_001), (FieldType.TEXT, 5),
    (FieldType.SINGLE_SELECT, "99"), (FieldType.MULTI_SELECT, []),
    (FieldType.MULTI_SELECT, "11"), (FieldType.BOOLEAN, "yes"), (FieldType.NUMBER, True),
    (FieldType.NUMBER, "nan"), (FieldType.NUMBER, None), (FieldType.DATE, "31/01/2027"),
    (FieldType.FILE, "cv.pdf"), (FieldType.UNSUPPORTED, "x"),
])
def test_values_that_do_not_fit_are_refused(client, world, field_type, value):
    g = gap("Question?", field_type, options=(("Yes", "11"),) if "select" in field_type else ())
    world.coverage_store.add(1, "Acme", g)

    res = answer(client, g, value)

    assert (res.status_code, res.get_json()["code"]) == (400, "invalid_value")
    assert not world.answers.rows


def test_answer_errors(client, world):
    g = gap("Question?")
    world.coverage_store.add(1, "Acme", g)
    assert client.post("/api/needs-answer/answer", data="x").status_code == 400
    assert answer(client, gap("Unknown?"), "a").status_code == 404
    assert answer(client, g, "a", company=5).status_code == 400
    assert answer(client, g, "a", company="c" * 201).status_code == 400


@pytest.mark.parametrize("error, status, code", [
    (Duplicate("x"), 409, "duplicate_answer"),
    (ValueError("invalid_category"), 400, "invalid_category"),
    (ValueError("something else"), 400, "invalid_value"),
])
def test_store_errors_are_reported(client, world, error, status, code):
    g = gap("Question?")
    world.coverage_store.add(1, "Acme", g)

    def fail(new):
        raise error

    world.answers.add = fail
    res = answer(client, g, "a")
    assert (res.status_code, res.get_json()["code"]) == (status, code)


def test_platform_field_is_stored_under_its_profile_key(client, world):
    g = gap("First name", field="first_name")
    world.coverage_store.add(1, "Acme", g)
    assert answer(client, g, "Sam").status_code == 200
    assert world.answers.rows[1].key == "profile.first_name"


def test_existing_profile_value_is_not_overwritten(client, world):
    world.answers.add(SimpleNamespace(
        kind="profile", key="profile.location", question="Where", value="Here",
        value_type="text", category=Category.GENERAL, company=None, source="manual"))
    g = gap("Office location", FieldType.SINGLE_SELECT, field="location",
            options=(("North", "1"),))
    world.coverage_store.add(1, "Acme", g)

    assert answer(client, g, "1").status_code == 200
    assert world.answers.rows[1].value == "Here"
    assert (world.answers.rows[2].key, world.answers.rows[2].value) == (None, "North")


def test_legal_choice_is_saved_for_one_named_company_at_a_time(client, world):
    g = gap("Do you accept arbitration?", FieldType.SINGLE_SELECT, category=Category.LEGAL,
            options=(("I accept", "1"), ("I decline", "2")))
    world.coverage_store.add(1, "Acme", g)
    world.coverage_store.add(2, "Globex", g)

    assert answer(client, g, "1").status_code == 400
    assert answer(client, g, "1", company="Initech").status_code == 400
    assert not world.answers.rows

    assert answer(client, g, "1", company="Acme").get_json()["cleared_postings"] == 1
    assert (world.answers.rows[1].company, world.answers.rows[1].value) == ("Acme", "I accept")
    assert [p["company_name"] for p in listing(client)["items"][0]["postings"]] == ["Globex"]


def test_job_location_label_is_kept_and_not_stored_as_a_profile_value(client, world):
    label = "Current location (job location: Berlin)"
    g = gap(label, field="location")
    world.coverage_store.add(1, "Acme", g)

    assert listing(client)["items"][0]["question"] == label
    assert answer(client, g, "Berlin").status_code == 200
    assert (world.answers.rows[1].question, world.answers.rows[1].key) == (label, None)


@pytest.mark.parametrize("accept", [True, False])
def test_near_match_decision_is_stored_and_not_asked_again(client, world, accept):
    old = stored_answer(world, "Do you have a car?", "Yes")
    g = gap("Do you own a car?", suggestion=old.id)
    world.coverage_store.add(1, "Acme", g)
    world.coverage_store.add(2, "Globex", g)
    offered = listing(client)["items"][0]["suggestion"]
    assert offered == {"answer_id": old.id, "question": "Do you have a car?",
                       "value": "Yes", "confidence": 0.9}

    res = confirm(client, g, old.id, accept)

    assert res.get_json() == {"accepted": accept, "cleared_postings": 2 if accept else 0}
    decided = world.answers.rows[old.id]
    assert normalise_question(g.question) in (decided.aliases if accept else decided.rejected)
    items = listing(client)["items"]
    assert not items if accept else items[0]["suggestion"] is None
    assert confirm(client, g, old.id, accept).status_code == 404


def test_protected_questions_never_get_a_suggestion(client, world):
    old = stored_answer(world, "Are you authorised to work?", "Yes", Category.ELIGIBILITY)
    g = gap("Are you authorised to work here?", category=Category.ELIGIBILITY,
            suggestion=old.id)
    world.coverage_store.add(1, "Acme", g)

    assert listing(client)["items"][0]["suggestion"] is None
    res = confirm(client, g, old.id, True)
    assert (res.status_code, res.get_json()["code"]) == (409, "protected_question")
    assert not world.answers.rows[old.id].aliases


def test_deleted_suggestion_is_dropped_and_confirm_errors(client, world):
    g = gap("Question?", suggestion=42)
    world.coverage_store.add(1, "Acme", g)
    assert listing(client)["items"][0]["suggestion"] is None
    assert confirm(client, g, 42, True).status_code == 404
    assert confirm(client, g, 41, True).status_code == 404
    assert confirm(client, gap("Other?"), 42, True).status_code == 404
    assert confirm(client, g, "42", True).status_code == 400
    assert confirm(client, g, 42, "yes").status_code == 400
    assert client.post("/api/needs-answer/confirm", data="x").status_code == 400


def test_question_says_whether_it_suits_every_company(client, world):
    several, one = gap("Preferred office?"), gap("Why us?", field="q2")
    known = gap("Are you legally authorized to work in the United States?",
                FieldType.SINGLE_SELECT, field="q3", options=(("Yes", "1"), ("No", "0")),
                category=Category.ELIGIBILITY)
    world.coverage_store.add(1, "Acme", several, one, known)
    world.coverage_store.add(2, "Globex", several)

    common = {i["question"]: i["common"] for i in listing(client)["items"]}

    assert common == {several.question: True, one.question: False, known.question: True}


def test_saved_answers_are_listed_by_company(client, world):
    def field(label, *options):
        return {"label": label, "field_type": "single_select" if options else "text",
                "options": [{"label": o, "value": o} for o in options]}

    world.coverage_store.forms = {
        "Acme": [field("Team?", "Red", "Blue"), field("Preferred office?")],
        "Globex": [field("Preferred office?"), field("Gender?")]}
    stored_answer(world, "team?", "Red")                       # only Acme asks it
    stored_answer(world, "Preferred office?", "Berlin")        # two companies ask it
    stored_answer(world, "Never asked", "x")
    world.answers.add(SimpleNamespace(
        kind="standing", key=None, question="Gender?", value="x", value_type="text",
        category=Category.DEMOGRAPHIC, company="Globex", source="manual"))
    world.answers.add(SimpleNamespace(
        kind="essay", key=None, question="Why us?", value="Because", value_type="text",
        category=Category.GENERAL, company="Initech", source="manual"))

    companies = client.get("/api/needs-answer/saved").get_json()["companies"]

    assert [(c["company"], [a["question"] for a in c["answers"]]) for c in companies] == [
        ("Acme", ["team?"]), ("Globex", ["Gender?"]), ("Initech", ["Why us?"])]
    acme, globex, initech = (c["answers"][0] for c in companies)
    assert (acme["options"], acme["field_type"], acme["sensitive"]) == (
        ["Red", "Blue"], "single_select", False)
    assert globex["sensitive"] is True
    assert (initech["field_type"], initech["options"]) == (None, [])     # its form is gone


# ---------------------------------------------------------------------------
# Screen
# ---------------------------------------------------------------------------

def item(key, question, field_type="text", count=2, **extra):
    return {"question_key": key, "question": question, "field_type": field_type,
            "category": "general", "options": [], "posting_count": count, "suggestion": None,
            "postings": [{"id": i, "company_name": "Acme", "title": f"Role {i}"}
                         for i in range(count)], **extra}


def payload(*items):
    return {"items": list(items), "total": len(items),
            "coverage": {"postings": 2, "complete": 0, "with_gaps": 2, "unknown": 0}}


def test_screen_is_labelled_keyboard_operable_and_keeps_typed_text(ui_page):
    first = item("a", "Preferred office?")
    second = item("b", "Which days?", "multi_select",
                  options=[{"label": "Monday", "value": "1"}, {"label": "Friday", "value": "5"}])
    api = {"GET /api/needs-answer": payload(first, second),
           "POST /api/needs-answer/answer": {"answer_id": 1, "cleared_postings": 2}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "needs-answer")

    field = ui_page.get_by_label("Preferred office?")
    field.fill("Berl")
    emit(ui_page, "coverage_updated", {"postings": 2})
    ui_page.wait_for_timeout(300)
    assert field.input_value() == "Berl"
    assert field.evaluate("e => e === document.activeElement")
    assert ui_page.get_by_role("group", name="Which days?").get_by_label("Friday").count() == 1

    ui_page.keyboard.type("in")
    api["GET /api/needs-answer"] = payload(second)
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_selector("text=Preferred office?", state="detached")

    # Only Acme asks it, so the answer is kept for Acme unless the owner says otherwise.
    body = {"question_key": "a", "value": "Berlin", "company": "Acme"}
    assert ("POST", "/api/needs-answer/answer", body) in calls
    status = ui_page.locator("#screen-needs-answer-status")
    assert "Answer saved" in status.text_content()
    # focus moved to the next question, not lost
    assert ui_page.evaluate("() => document.activeElement.value") == "1"

    ui_page.keyboard.press("Space")
    ui_page.get_by_label("Use this answer only for Acme").uncheck()
    ui_page.get_by_role("button", name="Save answer").click()
    ui_page.wait_for_timeout(300)
    body = {"question_key": "b", "value": ["1"]}
    assert ("POST", "/api/needs-answer/answer", body) in calls


def test_screen_asks_for_near_match_confirmation(ui_page):
    near = item("a", "Do you own a car?", suggestion={
        "answer_id": 3, "question": "Do you have a car?", "value": "Yes", "confidence": 0.9})
    api = {"GET /api/needs-answer": payload(near),
           "POST /api/needs-answer/confirm": {"accepted": False, "cleared_postings": 0}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "needs-answer")
    ui_page.get_by_text("Do you have a car?").wait_for()

    api["GET /api/needs-answer"] = payload(item("a", "Do you own a car?"))
    ui_page.get_by_role("button", name="No, it is different").press("Enter")
    ui_page.wait_for_selector(".needs-answer-suggestion", state="hidden")

    body = {"question_key": "a", "answer_id": 3, "accept": False}
    assert ("POST", "/api/needs-answer/confirm", body) in calls


def test_screen_controls_errors_and_empty_state(ui_page):
    api = {
        "GET /api/needs-answer": payload(
            item("a", "Ready?", "boolean", count=1),
            item("b", "Start date?", "date"),
            item("c", "Cover letter", "file")),
        "POST /api/needs-answer/answer": (400, {"error": "Invalid value.",
                                                "code": "invalid_value"}),
    }
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "needs-answer")

    ui_page.get_by_label("Ready?").wait_for()
    assert ui_page.locator("p:visible", has_text="Complete it by hand").count() == 1
    ui_page.get_by_role("button", name="Save answer").first.click()
    ui_page.get_by_text("Enter an answer first.").first.wait_for()
    assert not [c for c in calls if c[0] == "POST"]

    ui_page.get_by_label("Ready?").select_option("true")
    ui_page.get_by_role("button", name="Save answer").first.click()
    ui_page.locator(".needs-answer-error", has_text="Invalid value.").wait_for()
    assert ("POST", "/api/needs-answer/answer", {"question_key": "a", "value": True, "company": "Acme"}) in calls

    api["GET /api/needs-answer"] = payload()
    emit(ui_page, "answers_changed", {})
    ui_page.get_by_text("No questions are waiting for an answer. Jobs you can apply to are under Apply.").wait_for()


def test_screen_asks_which_company_a_legal_answer_is_for(ui_page):
    label = "Do you accept arbitration? (job location: Berlin)"
    legal = item("a", label, "boolean", category="legal", postings=[
        {"id": 1, "company_name": "Acme", "title": "Role 1"},
        {"id": 2, "company_name": "Globex", "title": "Role 2"}])
    api = {"GET /api/needs-answer": payload(legal),
           "POST /api/needs-answer/answer": {"answer_id": 1, "cleared_postings": 1}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "needs-answer")

    ui_page.get_by_label(label).select_option("true")
    ui_page.get_by_role("button", name="Save answer").click()
    ui_page.locator(".needs-answer-error", has_text="Choose the company").wait_for()
    assert not [c for c in calls if c[0] == "POST"]

    ui_page.get_by_label("This legal answer is saved for").select_option("Globex")
    ui_page.get_by_role("button", name="Save answer").click()
    ui_page.locator(".needs-answer-notice", has_text="Answer saved").wait_for()
    body = {"question_key": "a", "value": True, "company": "Globex"}
    assert ("POST", "/api/needs-answer/answer", body) in calls


def test_screen_is_translated(ui_page):
    open_ui(ui_page, {"GET /api/needs-answer": payload(item("a", "Office?"))}, locale="es")
    show_screen(ui_page, "needs-answer")
    ui_page.get_by_text("Preguntas de los formularios").wait_for()
    assert ui_page.get_by_role("button", name="Guardar respuesta").count() == 1


def at(company, entry, *ids, common=False):
    return {**entry, "common": common, "posting_count": len(ids),
            "postings": [{"id": i, "company_name": company, "title": f"Role {i}"} for i in ids]}


def saved(answer_id, question, value, **extra):
    return {"id": answer_id, "question": question, "value": value, "value_type": "text",
            "category": "general", "sensitive": False, "field_type": "text", "options": [],
            **extra}


def test_screen_has_a_section_per_company_and_saves_it_at_once(ui_page):
    api = {"GET /api/needs-answer": payload(
               at("Globex", item("g", "Why Globex?"), 9),
               at("Acme", item("a", "Why Acme?"), 1, 2), at("Acme", item("b", "Team?"), 2, 3),
               at("Acme", item("c", "Pets?"), 1),
               at("Acme", item("z", "Preferred office?"), 1, common=True)),
           "GET /api/needs-answer/saved": {"companies": [
               {"company": "Initech", "answers": [saved(5, "Shift?", "Day")]}]},
           "POST /api/needs-answer/answer": {"answer_id": 1, "cleared_postings": 1}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "needs-answer")
    ui_page.locator(".needs-answer-group").nth(3).wait_for()

    heads = ui_page.locator(".needs-answer-group > summary").all_inner_texts()
    assert [h.split(" ")[0] for h in heads] == ["For", "Acme", "Globex", "Initech"]
    assert "Open: 3. Jobs waiting: 3. Saved: 0." in heads[1]
    assert "Nothing open. Saved: 1." in heads[3]

    acme = ui_page.locator('.needs-answer-group[data-company="Acme"]')
    acme.locator("summary").first.click()
    ui_page.get_by_label("Why Acme?").fill("Rockets")
    ui_page.get_by_label("Team?").fill("Red")
    acme.get_by_role("button", name="Save all answers of this section").click()
    ui_page.wait_for_function(
        "document.getElementById('screen-needs-answer-status').textContent.includes('2')")

    posts = [body for method, _, body in calls if method == "POST"]
    assert posts == [{"question_key": "a", "value": "Rockets", "company": "Acme"},
                     {"question_key": "b", "value": "Red", "company": "Acme"}]


def test_saved_answers_can_be_revealed_changed_and_deleted(ui_page):
    api = {"GET /api/needs-answer": payload(),
           "GET /api/needs-answer/saved": {"companies": [{"company": "Acme", "answers": [
               saved(1, "Team?", "Red", value_type="choice", field_type="single_select",
                     options=["Red", "Blue"]),
               saved(2, "Secret?", "hush", sensitive=True)]}]},
           "PATCH /api/answers/1": {}, "DELETE /api/answers/2": {"success": True}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "needs-answer")
    secret = ui_page.locator('[data-answer="2"]')
    secret.wait_for()

    assert "hush" not in ui_page.locator("#needs-answer-root").inner_text()
    secret.get_by_role("button", name="Reveal").click()
    assert "hush" in secret.inner_text()

    ui_page.locator('[data-answer="1"]').get_by_role("button", name="Change").click()
    field = ui_page.get_by_label("Team?")
    assert field.input_value() == "Red"
    emit(ui_page, "coverage_updated", {"postings": 1})      # a refresh leaves the form open
    ui_page.wait_for_timeout(300)
    field.select_option("Blue")
    ui_page.locator('[data-answer="1"]').get_by_role("button", name="Save answer").click()
    ui_page.locator('[data-answer="1"]').get_by_role("button", name="Change").wait_for()
    assert ("PATCH", "/api/answers/1", {"value": "Blue"}) in calls

    ui_page.on("dialog", lambda d: d.accept())
    secret.get_by_role("button", name="Delete").click()
    ui_page.wait_for_function("document.getElementById('screen-needs-answer-status')"
                              ".textContent === 'Answer deleted.'")
    assert ("DELETE", "/api/answers/2", None) in calls


def test_a_first_application_can_be_started_from_the_company(ui_page):
    api = {"GET /api/needs-answer": payload(at("Acme", item("a", "Why Acme?"), 1)),
           "GET /api/needs-answer/saved": {"companies": []},
           "POST /api/queue/first-application": {"id": 4, "title": "Role 1", "company": "Acme"}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "needs-answer")
    ui_page.get_by_role("button", name="Fill in the rest on one application").click()
    ui_page.get_by_text("is now under Apply").wait_for()
    assert ("POST", "/api/queue/first-application", {"company": "Acme"}) in calls
