# ruff: noqa: F401, F811  (imported fixtures are used as parameters)
"""UI tests for the stored information screen (#153).

The API is a fake of SAD-TASK-032 6.2; only the field names it defines are used.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path

import pytest

from answers import shared
from answers.models import CANONICAL_KEYS, SENSITIVE_CATEGORIES, SENSITIVE_KEYS
from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

ROOT = Path(__file__).resolve().parent.parent


def answer(answer_id, question, value, *, key=None, value_type="text", category="general",
           kind="standing", company=None, sensitive=None):
    if sensitive is None:
        sensitive = category in SENSITIVE_CATEGORIES or key in SENSITIVE_KEYS
    return {
        "id": answer_id, "kind": kind, "key": key, "question": question, "value": value,
        "value_type": value_type, "category": category, "company": company,
        "sensitive": sensitive, "source": "manual", "aliases": [],
        "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
    }


def sample():
    return [
        answer(1, "First name", "Robin", key="profile.first_name", kind="profile"),
        answer(2, "Will you require visa sponsorship?", False,
               key="standing.requires_sponsorship", value_type="boolean",
               category="eligibility"),
        answer(3, "Salary expectation", "secret-figure", key="standing.salary_expectation"),
        answer(4, "Why this team?", "Because.\nSecond line.", kind="essay"),
        answer(5, "<img src=x onerror=alert(1)>", ["One", "Two"], value_type="multi_choice",
               company="Example Co"),
    ]


def open_screen(page, answers=None, extra=None, locale="en"):
    api = {"GET /api/answers": sample() if answers is None else answers, **(extra or {})}
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "stored-info")
    page.wait_for_selector("#stored-info-root .stored-info-row")
    return calls, api


def row(page, row_id):
    return page.locator(f'.stored-info-row[data-row="{row_id}"]')


def sent(calls, method):
    return [(url, body) for m, url, body in calls if m == method and url.startswith("/api/answers")]


def wait_for_call(page, calls, method, count=1):
    for _ in range(200):
        if len(sent(calls, method)) >= count:
            return sent(calls, method)
        page.wait_for_timeout(25)
    raise AssertionError(f"no {method} request")


def test_grouped_by_category(ui_page):
    open_screen(ui_page)

    def rows_in(category):
        return ui_page.eval_on_selector_all(
            f'.stored-info-section[data-category="{category}"] .stored-info-row',
            "els => els.map(e => e.dataset.row)")

    assert {"a1", "a3", "a4", "a5"} <= set(rows_in("general"))
    assert "a2" in rows_in("eligibility")
    assert "kdemographic.gender" in rows_in("demographic")
    assert rows_in("legal") == []
    # A stored field has no "not set" row; a missing one does.
    assert row(ui_page, "kprofile.first_name").count() == 0
    assert "Not set" in row(ui_page, "kprofile.email").inner_text()
    assert "Only for Example Co" in row(ui_page, "a5").inner_text()
    assert ui_page.locator("#stored-info-root img").count() == 0


def test_every_canonical_key_is_offered(ui_page):
    open_screen(ui_page, answers=[])
    offered = ui_page.eval_on_selector_all(
        ".stored-info-row", "els => els.map(e => e.dataset.row.slice(1))")
    assert sorted(offered) == sorted(CANONICAL_KEYS)


def test_sensitive_values_are_masked_until_revealed(ui_page):
    open_screen(ui_page)
    html = ui_page.inner_html("#stored-info-root")
    assert "secret-figure" not in html
    assert "Robin" in row(ui_page, "a1").inner_text()
    assert "No" not in row(ui_page, "a2").locator(".stored-info-value").inner_text()
    assert row(ui_page, "a1").locator('[data-action="reveal"]').count() == 0

    reveal = row(ui_page, "a3").locator('[data-action="reveal"]')
    assert reveal.get_attribute("aria-pressed") == "false"
    reveal.focus()
    ui_page.keyboard.press("Enter")
    assert "secret-figure" in row(ui_page, "a3").inner_text()
    assert ui_page.evaluate("document.activeElement.dataset.action") == "reveal"
    assert reveal.get_attribute("aria-pressed") == "true"
    ui_page.keyboard.press("Space")
    assert "secret-figure" not in ui_page.inner_html("#stored-info-root")

    ui_page.keyboard.press("Enter")
    show_screen(ui_page, "watchlist")
    show_screen(ui_page, "stored-info")
    assert "secret-figure" not in ui_page.inner_html("#stored-info-root")


def test_editing_a_masked_answer_does_not_expose_or_resend_it(ui_page):
    calls, _ = open_screen(ui_page, extra={"PATCH /api/answers/3": {"id": 3}})
    row(ui_page, "a3").locator('[data-action="edit"]').click()
    assert ui_page.locator("#stored-info-value").count() == 0
    ui_page.fill("#stored-info-company", "Example Co")
    ui_page.click('.stored-info-form button[type="submit"]')
    url, body = wait_for_call(ui_page, calls, "PATCH")[0]
    assert url == "/api/answers/3"
    assert body == {"company": "Example Co"}

    row(ui_page, "a3").locator('[data-action="edit"]').click()
    ui_page.click("#stored-info-reveal-value")
    assert ui_page.input_value("#stored-info-value") == "secret-figure"


def test_add_canonical_field_with_keyboard(ui_page):
    calls, api = open_screen(ui_page)

    def created(body):
        api["GET /api/answers"] = sample() + [
            answer(9, body["question"], body["value"], key=body["key"], kind=body["kind"])]
        return (201, {"id": 9})

    api["POST /api/answers"] = created
    row(ui_page, "kprofile.email").locator('[data-action="add"]').press("Enter")
    ui_page.wait_for_function("document.activeElement.id === 'stored-info-value'")
    ui_page.keyboard.type("robin@example.com")
    ui_page.keyboard.press("Enter")
    url, body = wait_for_call(ui_page, calls, "POST")[0]
    assert url == "/api/answers"
    assert body == {
        "kind": "profile", "key": "profile.email", "question": "Email",
        "value": "robin@example.com", "value_type": "text", "category": "general",
    }
    ui_page.wait_for_selector('.stored-info-row[data-row="a9"]')
    assert row(ui_page, "kprofile.email").count() == 0
    ui_page.wait_for_function(
        "document.activeElement.closest('.stored-info-row')?.dataset.row === 'a9'")


@pytest.mark.parametrize("value_type,entry,expected", [
    ("boolean", "false", False),
    ("number", "4.5", 4.5),
    ("multi_choice", "One\n\n Two ", ["One", "Two"]),
    ("date", "2030-01-02", "2030-01-02"),
])
def test_add_standing_answer_value_types(ui_page, value_type, entry, expected):
    calls, _ = open_screen(ui_page, extra={"POST /api/answers": (201, {"id": 10})})
    ui_page.click("#stored-info-add")
    ui_page.fill("#stored-info-question", "A question")
    ui_page.select_option("#stored-info-category", "legal")
    ui_page.select_option("#stored-info-type", value_type)
    if value_type == "boolean":
        ui_page.select_option("#stored-info-value", entry)
    else:
        ui_page.fill("#stored-info-value", entry)
    ui_page.click('.stored-info-form button[type="submit"]')
    _, body = wait_for_call(ui_page, calls, "POST")[0]
    assert body == {"kind": "standing", "question": "A question", "value": expected,
                    "value_type": value_type, "category": "legal"}


def test_essay_edit_sends_patch_fields(ui_page):
    calls, _ = open_screen(ui_page, extra={"PATCH /api/answers/4": {"id": 4}})
    row(ui_page, "a4").locator('[data-action="edit"]').click()
    assert ui_page.input_value("#stored-info-value") == "Because.\nSecond line."
    ui_page.fill("#stored-info-value", "New essay")
    ui_page.click('.stored-info-form button[type="submit"]')
    _, body = wait_for_call(ui_page, calls, "PATCH")[0]
    assert body == {"question": "Why this team?", "value": "New essay",
                    "value_type": "text", "category": "general"}


def test_form_errors_escape_and_cancel(ui_page):
    calls, _ = open_screen(ui_page, extra={
        "POST /api/answers": (409, {"error": "Already there.", "code": "duplicate_answer"})})
    ui_page.click("#stored-info-add")
    ui_page.select_option("#stored-info-kind", "essay")
    ui_page.fill("#stored-info-question", "   ")
    ui_page.fill("#stored-info-value", "x")
    ui_page.click('.stored-info-form button[type="submit"]')
    assert "Enter the question." in ui_page.inner_text(".stored-info-form")
    assert sent(calls, "POST") == []
    ui_page.fill("#stored-info-question", "Why?")
    ui_page.click('.stored-info-form button[type="submit"]')
    ui_page.wait_for_selector('.stored-info-form [role="alert"]:has-text("Already there.")')
    ui_page.keyboard.press("Escape")
    assert ui_page.locator(".stored-info-form").count() == 0
    assert ui_page.evaluate("document.activeElement.id") == "stored-info-add"


def test_company_cannot_be_cleared(ui_page):
    calls, _ = open_screen(ui_page)
    row(ui_page, "a5").locator('[data-action="edit"]').click()
    ui_page.fill("#stored-info-company", "")
    ui_page.click('.stored-info-form button[type="submit"]')
    assert "delete it and add it again" in ui_page.inner_text(".stored-info-form")
    assert sent(calls, "PATCH") == []


def test_server_event_refreshes_and_keeps_focus(ui_page):
    _, api = open_screen(ui_page)
    row(ui_page, "a4").locator('[data-action="edit"]').focus()
    api["GET /api/answers"] = sample() + [answer(11, "Another one", "yes")]
    emit(ui_page, "answers_changed", {})
    ui_page.wait_for_selector('.stored-info-row[data-row="a11"]')
    assert ui_page.evaluate(
        "document.activeElement.closest('.stored-info-row').dataset.row") == "a4"


def test_delete_and_delete_all_ask_first(ui_page):
    calls, _ = open_screen(ui_page)
    ui_page.click(".stored-info-more summary")
    ui_page.once("dialog", lambda dialog: dialog.dismiss())
    row(ui_page, "a1").locator('[data-action="delete"]').click()
    ui_page.once("dialog", lambda dialog: dialog.dismiss())
    ui_page.click("#stored-info-delete-all")
    assert sent(calls, "DELETE") == []

    ui_page.once("dialog", lambda dialog: dialog.accept())
    row(ui_page, "a1").locator('[data-action="delete"]').click()
    assert wait_for_call(ui_page, calls, "DELETE")[0][0] == "/api/answers/1"
    ui_page.once("dialog", lambda dialog: dialog.accept())
    ui_page.click("#stored-info-delete-all")
    assert wait_for_call(ui_page, calls, "DELETE", 2)[1] == ("/api/answers", {"confirm": "DELETE"})


def test_import_report_and_export(ui_page):
    export = {"version": 1, "answers": sample(), "legal_approvals": []}
    calls, _ = open_screen(ui_page, extra={
        "POST /api/answers/import": {
            "imported": ["Email"], "skipped": [{"question": "Portal login", "reason": "secret"}]},
        "GET /api/answers/export": export,
    })
    ui_page.click(".stored-info-more summary")
    ui_page.click("#stored-info-import")
    ui_page.wait_for_selector(".stored-info-report li")
    assert "Imported: 1. Skipped: 1." in ui_page.inner_text(".stored-info-report")
    assert "Portal login: Looks like a password" in ui_page.inner_text(".stored-info-report")

    with ui_page.expect_download() as download:
        ui_page.click("#stored-info-export")
    assert download.value.suggested_filename == "stored-info.json"
    assert json.loads(Path(download.value.path()).read_text(encoding="utf-8")) == export


def test_load_error_is_shown(ui_page):
    open_ui(ui_page, {"GET /api/answers": (500, {"error": "Broken.", "code": "internal_error"})})
    show_screen(ui_page, "stored-info")
    ui_page.wait_for_selector('#stored-info-root [role="alert"]:has-text("Broken.")')


def test_spanish_and_labelled_controls(ui_page):
    open_screen(ui_page, locale="es")
    text = ui_page.inner_text("#stored-info-root")
    assert "Elegibilidad" in text and "Sin definir" in text
    assert "stored-info." not in ui_page.inner_html("#stored-info-root").replace(
        'data-i18n="stored-info.', "")
    ui_page.click("#stored-info-add")
    unlabelled = ui_page.eval_on_selector_all(
        "#stored-info-root :is(input, select, textarea)",
        "els => els.filter(e => !e.labels.length).length")
    assert unlabelled == 0


def test_locale_files_cover_every_canonical_key():
    for locale in ("en", "es"):
        path = ROOT / "static" / "locales" / locale / "stored-info.json"
        texts = json.loads(path.read_text(encoding="utf-8"))
        core = shared.core_questions(True)
        standard = shared.standard_questions(["US"])
        assert {q.key[5:] for q in core if q.key.startswith("core.")} <= set(texts["core"])
        own = {s.key.split(".")[1] for s in standard if s.key.startswith("shared.")}
        listed = {s.key for s in standard if not s.key.startswith("shared.")}
        assert set(texts["keys"]) == {
            key.replace(".", "_") for key in CANONICAL_KEYS.keys() | listed}
        assert set(texts["standard"]) == own
        slugs = {re.sub("[^a-z0-9]+", "_", o.lower()).strip("_")
                 for s in (*standard, *core) for o in s.options}
        assert set(texts["options"]) == slugs


def known(home="US", countries=("US", "IN")):
    return {"GET /api/answers/standard": {
        "home": home, "questions": [asdict(q) for q in shared.standard_questions(countries)]}}


def test_a_standard_answer_is_chosen_in_the_row(ui_page):
    def store(body):
        saved = answer(9, body["question"], body["value"], key=body["key"], value_type="choice")
        api["GET /api/answers"] = [saved]
        return 201, saved

    calls, api = open_screen(ui_page, [], {**known(), "POST /api/answers": store})
    education = row(ui_page, "kshared.education_level")
    choice = education.get_by_label("Highest education", exact=True)
    education.get_by_role("button", name="Save Highest education").click()
    education.locator(".stored-info-error", has_text="Enter").wait_for()
    assert sent(calls, "POST") == []
    choice.select_option("Master's degree")
    education.get_by_role("button", name="Save Highest education").click()
    row(ui_page, "a9").locator(".stored-info-value", has_text="Master's degree").wait_for()
    assert sent(calls, "POST") == [("/api/answers", {
        "kind": "standing", "key": "shared.education_level",
        "question": "What is your highest level of education?", "value_type": "choice",
        "category": "general", "value": "Master's degree"})]


def test_a_stored_text_becomes_a_choice_when_edited_and_is_kept(ui_page):
    open_screen(ui_page, [answer(1, "Gender", "Own words", key="demographic.gender",
                                 value_type="choice", category="demographic")], known())
    row(ui_page, "a1").locator('[data-action="reveal"]').click()
    row(ui_page, "a1").locator('[data-action="edit"]').click()
    control = ui_page.locator("select#stored-info-value")
    assert control.input_value() == "Own words"
    assert {"Male", "Female", "Non-binary"} <= set(
        control.locator("option").evaluate_all("all => all.map(o => o.value)"))


def test_the_right_to_work_is_offered_once_per_country(ui_page):
    open_screen(ui_page, [answer(1, "Work Authorization", True, value_type="boolean",
                                 key="standing.work_authorization", category="eligibility")],
                known())
    section = ui_page.locator('[data-category="eligibility"]')
    names = section.locator(".stored-info-name").all_text_contents()
    assert sorted(n for n in names if "work in" in n) == [
        "Allowed to work in India", "Allowed to work in United States",
        "Needs visa sponsorship to work in India, now or later",
        "Needs visa sponsorship to work in United States, now or later"]


def test_standard_rows_are_translated(ui_page):
    open_screen(ui_page, [], known(), locale="es")
    ui_page.get_by_label("Nivel de estudios más alto", exact=True).wait_for()
    assert "Máster" in row(ui_page, "kshared.education_level").inner_text()


def test_answers_show_even_if_the_standard_questions_fail(ui_page):
    open_screen(ui_page, extra={"GET /api/answers/standard": (
        500, {"error": "Broken.", "code": "internal_error"})})
    assert "Robin" in row(ui_page, "a1").inner_text()


def test_save_all_stores_every_entered_row_and_keeps_a_failed_one(ui_page):
    stored = []

    def store(body):
        if body["key"] == "shared.over_18":
            return 400, {"error": "Not now.", "code": "invalid_value"}
        stored.append(answer(20 + len(stored), body["question"], body["value"], key=body["key"],
                             value_type=body["value_type"]))
        api["GET /api/answers"] = list(stored)
        return 201, stored[-1]

    calls, api = open_screen(ui_page, [], {**known(), "POST /api/answers": store})
    save_all = ui_page.locator("#stored-info-save-all")
    assert not save_all.is_visible()
    row(ui_page, "kshared.relocation_help").locator("select").select_option("No")
    row(ui_page, "kshared.years_software").locator("input").fill("4.5")
    row(ui_page, "kshared.over_18").locator("select").select_option("Yes")
    ui_page.get_by_text("Entered but not saved: 3").wait_for()
    emit(ui_page, "answers_changed", {})                       # a refresh keeps what was entered
    save_all.click()
    ui_page.get_by_text("Entered but not saved: 1").wait_for()
    assert [(b["key"], b["value"]) for _, b in sent(calls, "POST")] == [
        ("shared.relocation_help", "No"), ("shared.years_software", 4.5),
        ("shared.over_18", "Yes")]
    failed = row(ui_page, "kshared.over_18")
    failed.locator(".stored-info-error", has_text="Not now.").wait_for()
    assert failed.locator("select").input_value() == "Yes"


def facts(follows=None, per_company=()):
    """The reply of the real endpoint's parts, as routes/answers.py builds it."""
    core = shared.core_questions(True)
    keys = {q.key for q in core}
    return {"GET /api/answers/standard": {
        "home": "US", "countries": {"IN": "India", "CA": "Canada", "US": "United States"},
        "core": [asdict(q) for q in core], "derived": {}, "per_company": list(per_company),
        "questions": [{**asdict(q), "derived": (follows or {}).get(q.key)}
                      for q in shared.standard_questions(["US"]) if q.key not in keys]}}


def test_only_the_facts_are_open_at_first(ui_page):
    open_screen(ui_page, [], facts())
    core = ui_page.locator('[data-category="core"] .stored-info-row')
    core.first.wait_for()       # the page's own rows show before the facts arrive
    assert core.count() == 9
    general = ui_page.locator('[data-category="general"]')
    assert not row(ui_page, "kshared.relatives").is_visible()
    general.locator("summary").click()
    row(ui_page, "kshared.relatives").wait_for()


def test_facts_are_entered_with_lists_and_ticks(ui_page):
    calls, _ = open_screen(ui_page, [], {**facts(), "POST /api/answers": (201, {"id": 5})})
    citizenship = row(ui_page, "kcore.citizenship")
    citizenship.locator("select").select_option("India")
    citizenship.get_by_role("button", name="Add a country").click()
    citizenship.locator("select").nth(1).select_option("Canada")
    row(ui_page, "kcore.companies").locator("textarea").fill("Example\nAcme")
    ticks = row(ui_page, "kcore.exceptions")
    ticks.get_by_label("None of these").check()
    ticks.get_by_label("I need relocation help from the employer").check()
    assert not ticks.get_by_label("None of these").is_checked()
    ui_page.locator("#stored-info-save-all").click()
    wait_for_call(ui_page, calls, "POST", 3)
    assert {b["key"]: b["value"] for _, b in sent(calls, "POST")} == {
        "core.citizenship": ["India", "Canada"], "core.companies": ["Example", "Acme"],
        "core.exceptions": ["I need relocation help from the employer"]}


def test_a_worked_out_answer_is_shown_and_can_be_changed(ui_page):
    calls, _ = open_screen(ui_page, [], {
        **facts({"shared.relatives": "No", "shared.us_person": "No", "shared.years_leading": 0},
                ["shared.worked_before"]), "POST /api/answers": (201, {"id": 5})})
    relatives = row(ui_page, "kshared.relatives")
    assert "Worked out" in relatives.inner_text() and "No" in relatives.inner_text()
    assert "0" in row(ui_page, "kshared.years_leading").inner_text()
    assert "list of companies" in row(ui_page, "kshared.worked_before").inner_text()
    person = row(ui_page, "kshared.us_person")
    assert "••••••" in person.inner_text()
    person.locator('[data-action="reveal"]').click()
    assert person.locator(".stored-info-value").inner_text() == "No"
    relatives.locator('[data-action="change"]').click()
    relatives.locator("select").select_option("Yes")
    relatives.locator('[data-action="save"]').click()
    wait_for_call(ui_page, calls, "POST")
    assert sent(calls, "POST")[0][1]["value"] == "Yes"
