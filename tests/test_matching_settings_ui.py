"""The matching settings on the settings screen (#204)."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import os

import pytest

from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page

CONFIG = {
    "profile": {}, "search_criteria": {"keywords_include": ["python"]},
    "bot": {"min_match_score": 60}, "monitor": {"polls_per_day": 6},
    "company_blacklist": ["Example, Inc."],
}


def open_settings(page, *, locale="en", put=None):
    api = {"GET /api/config": CONFIG, "PUT /api/config": put or {"success": True}}
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "settings")
    page.wait_for_function("document.getElementById('set-min-score').value === '60'")
    return calls


def puts(calls):
    return [body for method, path, body in calls if method == "PUT" and path == "/api/config"]


def test_shows_and_saves_by_keyboard(ui_page):
    calls = open_settings(ui_page)
    assert ui_page.input_value("#set-polls-per-day") == "6"
    assert ui_page.get_by_label("Minimum Match Score").input_value() == "60"
    assert ui_page.get_by_label("Checks per Day").count() == 1

    field = ui_page.get_by_role("textbox", name="Companies to Skip")
    field.focus()
    ui_page.keyboard.type("Other, Ltd")
    ui_page.keyboard.press("Enter")
    ui_page.fill("#set-min-score", "55")
    ui_page.focus("[data-i18n='button.save_settings']")
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_selector("#settings-saved-msg:not(.hidden)")

    body = puts(calls)[0]
    assert body["company_blacklist"] == ["Example, Inc.", "Other, Ltd"]
    assert body["bot"] == {"min_match_score": 55}
    assert body["monitor"] == {"polls_per_day": 6}
    assert body["search_criteria"]["keywords_include"] == ["python"]
    for name in ("Keywords to Include", "Keywords to Exclude"):
        assert ui_page.get_by_role("textbox", name=name).count() == 1
    if os.environ.get("SHOT"):
        ui_page.locator("#set-blacklist-label").scroll_into_view_if_needed()
        ui_page.screenshot(path=os.environ["SHOT"])


def test_a_location_with_a_comma_stays_one_entry(ui_page):
    calls = open_settings(ui_page)
    ui_page.locator("#set-locations-tags input").focus()
    ui_page.keyboard.type("New York, NY")
    ui_page.keyboard.press("Enter")
    ui_page.click("[data-i18n='button.save_settings']")
    ui_page.wait_for_selector("#settings-saved-msg:not(.hidden)")
    assert puts(calls)[0]["search_criteria"]["locations"] == ["New York, NY"]


@pytest.mark.parametrize("field,value,message", [
    ("#set-min-score", "101", "from 0 to 100"),
    ("#set-min-score", "", "from 0 to 100"),
    ("#set-polls-per-day", "0", "from 1 to 24"),
])
def test_invalid_value_is_not_sent(ui_page, field, value, message):
    calls = open_settings(ui_page)
    ui_page.fill(field, value)
    ui_page.click("[data-i18n='button.save_settings']")
    assert message in ui_page.inner_text("#settings-error-msg")
    assert ui_page.get_attribute(field, "aria-invalid") == "true"
    assert puts(calls) == []


def test_server_refusal_is_shown(ui_page):
    open_settings(ui_page, put=(400, {"error": "Refused."}))
    ui_page.click("[data-i18n='button.save_settings']")
    ui_page.wait_for_function(
        "document.getElementById('settings-error-msg').textContent === 'Refused.'")
    assert ui_page.locator("#settings-saved-msg.hidden").count() == 1


def test_spanish(ui_page):
    open_settings(ui_page, locale="es")
    assert ui_page.get_by_label("Puntuación Mínima de Coincidencia").count() == 1
    assert ui_page.get_by_role("textbox", name="Empresas a Omitir").count() == 1
