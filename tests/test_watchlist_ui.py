# ruff: noqa: F811  (imported fixtures are used as parameters)
"""Watchlist screen (#143): headless UI against a fake watchlist API."""

from __future__ import annotations

import json
import re

import pytest

from tests.ui_harness import ROOT, emit, open_ui, show_screen, ui_browser, ui_page  # noqa: F401


def company(company_id: int = 1, name: str = "Acme", **over) -> dict:
    data = {
        "id": company_id, "name": name,
        "careers_url": "https://boards.greenhouse.io/acme",
        "platform": "greenhouse", "board_id": "acme", "status": "supported",
        "reason_code": None, "reason": None, "needs_sign_in": False, "enabled": True,
        "unattended_submit": False, "last_polled_at": None, "last_poll_ok": None,
        "last_error_code": None, "created_at": "2030-01-01T00:00:00Z",
        "updated_at": "2030-01-01T00:00:00Z",
    }
    data.update(over)
    return data


def open_screen(page, companies, locale: str = "en", **extra):
    """Open the watchlist screen. `companies` is the fake server's live list."""
    api = {"GET /api/watchlist": lambda _: companies, **extra}
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "watchlist")
    return api, calls


def items(page):
    return page.locator("#watchlist-root .watchlist-item")


def status_region(page):
    return page.locator("#screen-watchlist-status")


def writes(calls):
    return [c for c in calls if c[0] != "GET" and c[1].startswith("/api/watchlist")]


def focused_id(page) -> str:
    return page.evaluate("document.activeElement.id")


def wait_text(locator, text: str) -> None:
    locator.filter(has_text=text).wait_for()


def test_empty_state(ui_page):
    open_screen(ui_page, [])
    ui_page.locator(".watchlist-empty").wait_for()
    assert items(ui_page).count() == 0
    assert not ui_page.locator(".watchlist-loading").is_visible()


def test_loading_state_shows_until_the_list_arrives(ui_page):
    held = []
    open_ui(ui_page, {})
    ui_page.route("**/api/watchlist", lambda route: held.append(route))
    show_screen(ui_page, "watchlist")
    ui_page.locator(".watchlist-loading").wait_for()
    assert not ui_page.locator(".watchlist-empty").is_visible()
    for _ in range(100):
        if held:
            break
        ui_page.wait_for_timeout(20)
    held[0].fulfill(status=200, body="[]", content_type="application/json")
    ui_page.locator(".watchlist-empty").wait_for()
    assert not ui_page.locator(".watchlist-loading").is_visible()


def test_error_state_and_retry(ui_page):
    error = (500, {"error": "Internal server error.", "code": "internal_error"})
    api = {"GET /api/watchlist": error}
    open_ui(ui_page, api)
    show_screen(ui_page, "watchlist")
    failed = ui_page.locator(".watchlist-load-error")
    failed.wait_for()
    assert "Internal server error." in failed.inner_text()
    assert "Internal server error." in status_region(ui_page).text_content()
    assert not ui_page.locator(".watchlist-empty").is_visible()

    api["GET /api/watchlist"] = [company()]
    failed.get_by_role("button", name="Try again").press("Enter")
    items(ui_page).first.wait_for()
    assert not failed.is_visible()
    assert focused_id(ui_page) == "watchlist-add-name"


def test_shows_platform_status_and_reason(ui_page):
    companies = [
        company(1, "Acme", last_polled_at="2030-01-02T03:04:05Z", last_poll_ok=False,
                last_error_code="board_not_found"),
        company(2, "Globex", platform="workday", status="not_yet_supported",
                needs_sign_in=True, enabled=False, reason_code="workday_from_m6",
                reason="Workday support is planned for a later release."),
        company(3, "<img src=x onerror=alert(1)>", platform=None, status="resolving",
                careers_url="javascript:alert(1)"),
    ]
    open_screen(ui_page, companies)
    items(ui_page).nth(2).wait_for()
    first, second, third = (items(ui_page).nth(i) for i in range(3))

    assert first.locator(".watchlist-platform").text_content() == "Greenhouse"
    assert first.locator(".watchlist-status").text_content() == "Supported"
    assert "No job board was found" in first.locator(".watchlist-checked").text_content()
    link = first.locator(".watchlist-url a")
    assert link.get_attribute("href") == "https://boards.greenhouse.io/acme"
    assert link.get_attribute("rel") == "noopener noreferrer"
    assert not first.locator(".watchlist-signin").is_visible()
    assert not first.locator(".watchlist-paused").is_visible()

    assert second.locator(".watchlist-status").text_content() == "Not yet supported"
    assert "planned for a later release" in second.locator(".watchlist-reason").inner_text()
    assert second.locator(".watchlist-signin").is_visible()
    assert second.locator(".watchlist-paused").is_visible()

    assert third.locator(".watchlist-platform").text_content() == "Unknown"
    assert third.locator(".watchlist-checked").text_content() == "Never"
    assert third.locator(".watchlist-name").text_content() == "<img src=x onerror=alert(1)>"
    assert third.locator("img").count() == 0
    assert third.locator("a[href]").count() == 0


def test_unattended_switch_is_shown_but_disabled(ui_page):
    open_screen(ui_page, [company(unattended_submit=False)])
    ui_page.click(".watchlist-more summary")
    switch = items(ui_page).get_by_role("switch", name="Submit unattended")
    switch.wait_for()
    assert switch.is_disabled()
    assert not switch.is_checked()
    assert "later version" in items(ui_page).locator(".watchlist-unattended").inner_text()


def test_add_company_with_the_keyboard(ui_page):
    companies: list[dict] = []

    def add(body):
        companies.append(company(7, body["name"], status="resolving", platform=None,
                                 careers_url=None))
        return 201, companies[-1]

    _, calls = open_screen(ui_page, companies, **{"POST /api/watchlist": add})
    name = ui_page.locator("#watchlist-add").get_by_label("Company name")
    name.fill("  Initech ")
    name.press("Enter")
    items(ui_page).first.wait_for()

    assert writes(calls) == [("POST", "/api/watchlist", {"name": "Initech"})]
    assert name.input_value() == ""
    assert focused_id(ui_page) == "watchlist-add-name"
    assert status_region(ui_page).text_content() == "Added Initech."
    assert items(ui_page).locator(".watchlist-status").text_content() == "Looking up…"


def test_add_requires_a_name_or_address(ui_page):
    _, calls = open_screen(ui_page, [])
    ui_page.get_by_role("button", name="Add company").click()
    wait_text(ui_page.locator("#watchlist-add-error"), "Enter a company name or careers page")
    assert writes(calls) == []


def test_add_shows_the_server_error_and_keeps_the_input(ui_page):
    error = (409, {"error": "This company is already on your list.", "code": "duplicate_company"})
    _, calls = open_screen(ui_page, [company()], **{"POST /api/watchlist": error})
    url = ui_page.locator("#watchlist-add-url")
    url.fill("https://boards.greenhouse.io/acme")
    url.press("Enter")
    wait_text(ui_page.locator("#watchlist-add-error"), "already on your list")
    assert url.input_value() == "https://boards.greenhouse.io/acme"
    assert writes(calls)[0][2] == {"careers_url": "https://boards.greenhouse.io/acme"}


def test_load_starting_list(ui_page):
    companies: list[dict] = []

    def load_starting(_):
        companies.append(company())
        return {"added": 1, "skipped": 2}

    _, calls = open_screen(ui_page, companies,
                           **{"POST /api/watchlist/load-starting": load_starting})
    ui_page.get_by_role("button", name="Load starting list").press("Enter")
    items(ui_page).first.wait_for()
    wait_text(status_region(ui_page), "1 added, 2 already listed")


def test_edit_sends_only_changed_fields(ui_page):
    companies = [company()]

    def patch(body):
        companies[0].update(body)
        return companies[0]

    _, calls = open_screen(ui_page, companies, **{"PATCH /api/watchlist/1": patch})
    edit = items(ui_page).get_by_role("button", name="Edit")
    edit.press("Enter")
    assert focused_id(ui_page) == "watchlist-company-1-name"
    ui_page.get_by_label("Monitor this company").press("Space")
    items(ui_page).get_by_role("button", name="Save").press("Enter")
    items(ui_page).locator(".watchlist-paused").wait_for()

    assert writes(calls) == [("PATCH", "/api/watchlist/1", {"enabled": False})]
    assert edit.evaluate("el => el === document.activeElement")
    assert status_region(ui_page).text_content() == "Saved Acme."


def test_edit_cancel_and_unchanged_save_send_nothing(ui_page):
    _, calls = open_screen(ui_page, [company()])
    edit = items(ui_page).get_by_role("button", name="Edit")
    form = items(ui_page).locator(".watchlist-edit")

    edit.click()
    form.get_by_label("Company name").fill("Other")
    form.get_by_label("Company name").press("Escape")
    assert not form.is_visible()
    assert edit.evaluate("el => el === document.activeElement")

    edit.click()
    assert form.get_by_label("Company name").input_value() == "Acme"
    form.get_by_role("button", name="Save").click()
    assert not form.is_visible()
    assert writes(calls) == []


def test_edit_error_keeps_the_form_open(ui_page):
    error = (400, {"error": "Enter a valid public web address.", "code": "invalid_url"})
    open_screen(ui_page, [company()], **{"PATCH /api/watchlist/1": error})
    items(ui_page).get_by_role("button", name="Edit").click()
    form = items(ui_page).locator(".watchlist-edit")
    form.get_by_label("Careers page").fill("http://localhost")
    form.get_by_role("button", name="Save").click()
    wait_text(items(ui_page).locator(".watchlist-error"), "valid public web address")
    assert form.is_visible()


def test_refresh_keeps_focus_and_the_open_form(ui_page):
    companies = [company(1, "Acme"), company(2, "Globex")]
    open_screen(ui_page, companies)
    items(ui_page).nth(1).get_by_role("button", name="Edit").click()
    name = ui_page.locator("#watchlist-company-2-name")
    name.fill("Typed but not saved")

    companies[1].update(status="not_monitored_rules")
    companies.insert(0, company(3, "Aardvark"))
    emit(ui_page, "watchlist_updated", {"company_id": 2, "status": "not_monitored_rules"})
    wait_text(items(ui_page).nth(2).locator(".watchlist-status"), "Not monitored")

    assert name.input_value() == "Typed but not saved"
    assert focused_id(ui_page) == "watchlist-company-2-name"


@pytest.mark.parametrize("accept", [False, True])
def test_remove_asks_first(ui_page, accept):
    companies = [company(1, "Acme"), company(2, "Globex")]

    def delete(_):
        del companies[0]
        return {"success": True}

    _, calls = open_screen(ui_page, companies, **{"DELETE /api/watchlist/1": delete})
    messages = []

    def answer(dialog):
        messages.append(dialog.message)
        dialog.accept() if accept else dialog.dismiss()

    ui_page.on("dialog", answer)
    items(ui_page).first.get_by_role("button", name="Remove").press("Enter")

    assert "Remove Acme" in messages[0]
    if accept:
        wait_text(status_region(ui_page), "Removed Acme.")
        assert items(ui_page).count() == 1
        assert writes(calls) == [("DELETE", "/api/watchlist/1", None)]
        assert ui_page.evaluate("document.activeElement.textContent") == "Edit"
    else:
        assert items(ui_page).count() == 2
        assert writes(calls) == []


def test_spanish(ui_page):
    open_screen(ui_page, [company()], locale="es")
    ui_page.click(".watchlist-more summary")
    text = ui_page.locator("#watchlist-root").inner_text()
    assert "Añadir empresa" in text
    assert "Compatible" in text
    assert "Enviar sin supervisión" in text
    assert "watchlist." not in text


def test_locale_files_cover_every_key_used():
    catalogs = {
        lang: json.loads((ROOT / "static" / "locales" / lang / "watchlist.json")
                         .read_text(encoding="utf-8"))
        for lang in ("en", "es")
    }

    def flat(data, prefix=""):
        for key, value in data.items():
            if isinstance(value, dict):
                yield from flat(value, f"{prefix}{key}.")
            else:
                yield prefix + key

    keys = set(flat(catalogs["en"]))
    assert keys == set(flat(catalogs["es"]))
    source = (ROOT / "static" / "js" / "watchlist.js").read_text(encoding="utf-8")
    used = set(re.findall(r"'watchlist\.([a-z_.]+)'", source))
    assert used <= keys


@pytest.mark.parametrize("locale", ["en", "es"])
def test_guessed_board_is_marked_until_confirmed(ui_page, locale):
    companies = [company(board_unconfirmed=True,
                         board_url="https://boards.greenhouse.io/acme")]

    def confirm(body):
        assert "acme" in str(body)
        companies[0] = company(board_unconfirmed=False)
        return companies[0]

    _, calls = open_screen(ui_page, companies, locale=locale,
                           **{"POST /api/watchlist/1/confirm-board": confirm})
    guess = items(ui_page).locator(".watchlist-guess")
    guess.wait_for()
    assert guess.locator("a").get_attribute("href") == "https://boards.greenhouse.io/acme"
    assert "watchlist." not in guess.inner_text()
    guess.locator("button").click()
    guess.wait_for(state="hidden")
    assert [c[:2] for c in writes(calls)] == [("POST", "/api/watchlist/1/confirm-board")]
