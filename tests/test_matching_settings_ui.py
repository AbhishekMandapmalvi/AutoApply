"""Which jobs match, on the Postings screen, and the app's own settings (#204, #231)."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import os

import pytest

from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page

CONFIG = {
    "profile": {"bio": "About me"}, "search_criteria": {"keywords_include": ["python"]},
    "bot": {"min_match_score": 60}, "monitor": {"polls_per_day": 6},
    "company_blacklist": ["Example, Inc."],
}


def open_postings(page, *, locale="en", put=None):
    api = {"GET /api/config": CONFIG, "PUT /api/config": put or {"success": True}}
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "postings")
    page.wait_for_function("document.getElementById('set-min-score').value === '60'")
    assert not page.locator("#set-min-score").is_visible()          # folded at first
    page.locator("#job-preferences summary").click()
    return calls


def open_settings(page, *, put=None):
    api = {"GET /api/config": CONFIG, "PUT /api/config": put or {"success": True}}
    calls = open_ui(page, api)
    show_screen(page, "settings")
    page.wait_for_function("document.getElementById('set-polls-per-day').value === '6'")
    return calls


def puts(calls):
    return [body for method, path, body in calls if method == "PUT" and path == "/api/config"]


def message(page, text):
    page.wait_for_function(
        "text => document.getElementById('job-preferences-message').textContent.includes(text)",
        arg=text)


def test_shows_and_saves_by_keyboard(ui_page):
    calls = open_postings(ui_page)
    assert ui_page.get_by_label("Minimum Match Score").input_value() == "60"

    ui_page.get_by_role("textbox", name="Companies to Skip").focus()
    ui_page.keyboard.type("Other, Ltd")
    ui_page.keyboard.press("Enter")
    ui_page.fill("#set-min-score", "55")
    ui_page.focus("#job-preferences-save")
    ui_page.keyboard.press("Enter")
    message(ui_page, "Saved")

    body = puts(calls)[0]
    assert set(body) == {"search_criteria", "bot", "company_blacklist"}
    assert body["company_blacklist"] == ["Example, Inc.", "Other, Ltd"]
    assert body["bot"] == {"min_match_score": 55}
    assert body["search_criteria"]["keywords_include"] == ["python"]
    assert "experience_levels" not in body["search_criteria"]
    for name in ("Keywords to Include", "Keywords to Exclude"):
        assert ui_page.get_by_role("textbox", name=name).count() == 1
    if os.environ.get("SHOT"):
        ui_page.screenshot(path=os.environ["SHOT"], full_page=True)


def test_a_location_with_a_comma_stays_one_entry(ui_page):
    calls = open_postings(ui_page)
    ui_page.locator("#set-locations-tags input").focus()
    ui_page.keyboard.type("New York, NY")
    ui_page.keyboard.press("Enter")
    ui_page.click("#job-preferences-save")
    message(ui_page, "Saved")
    assert puts(calls)[0]["search_criteria"]["locations"] == ["New York, NY"]


@pytest.mark.parametrize("value", ["101", ""])
def test_an_invalid_score_is_not_sent(ui_page, value):
    calls = open_postings(ui_page)
    ui_page.fill("#set-min-score", value)
    ui_page.click("#job-preferences-save")
    message(ui_page, "from 0 to 100")
    assert ui_page.get_attribute("#set-min-score", "aria-invalid") == "true"
    assert puts(calls) == []


def test_a_refusal_is_shown_next_to_the_button(ui_page):
    open_postings(ui_page, put=(400, {"error": "Refused."}))
    ui_page.click("#job-preferences-save")
    message(ui_page, "Refused.")


def test_spanish(ui_page):
    open_postings(ui_page, locale="es")
    assert ui_page.get_by_label("Puntuación Mínima de Coincidencia").count() == 1
    assert ui_page.get_by_role("textbox", name="Empresas a Omitir").count() == 1


def test_settings_hold_only_the_app_s_own_settings(ui_page):
    calls = open_settings(ui_page)
    assert ui_page.input_value("#set-bio") == "About me"
    ui_page.get_by_label("Checks per Day").fill("8")
    ui_page.click("[data-i18n='button.save_settings']")
    ui_page.wait_for_selector("#settings-saved-msg:not(.hidden)")
    body = puts(calls)[0]
    assert set(body) == {"profile", "llm", "monitor"}
    assert body["profile"] == {"bio": "About me"} and body["monitor"] == {"polls_per_day": 8}


def test_invalid_settings_are_not_sent(ui_page):
    calls = open_settings(ui_page)
    ui_page.fill("#set-polls-per-day", "0")
    ui_page.click("[data-i18n='button.save_settings']")
    assert "from 1 to 24" in ui_page.inner_text("#settings-error-msg")
    assert puts(calls) == []


def test_a_refusal_on_settings_is_shown(ui_page):
    open_settings(ui_page, put=(400, {"error": "Refused."}))
    ui_page.click("[data-i18n='button.save_settings']")
    ui_page.wait_for_function(
        "document.getElementById('settings-error-msg').textContent === 'Refused.'")
