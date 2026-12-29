# ruff: noqa: F811  (imported fixtures are used as parameters)
"""Sign-in panel (#165): headless UI against a fake sign-in API (SAD 13.5, 13.7)."""

from __future__ import annotations

import json

import pytest

from tests.ui_harness import ROOT, emit, open_ui, show_screen, ui_browser, ui_page  # noqa: F401


def item(company_id: int = 3, name: str = "Example", **over) -> dict:
    data = {
        "company_id": company_id, "name": name, "platform": "workday",
        "status": "no_session", "first_seen_at": None, "expired_at": None,
        "checked_at": None, "available": True,
        "careers_url": "https://example.wd1.myworkdayjobs.com/careers", "reason": None,
    }
    data.update(over)
    return data


def open_screen(page, items, *, locale: str = "en", **extra):
    """Open the sign-in screen. `items` is the fake server's live list."""
    api = {
        "GET /api/signin": lambda _: {"items": items, "total": len(items)},
        **extra,
    }
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "signin")
    return api, calls


def rows(page):
    return page.locator("#signin-panel-root .signin-item")


def region(page):
    return page.locator("#screen-signin-status")


def wait_text(locator, text: str) -> None:
    locator.filter(has_text=text).wait_for()


def posts(calls):
    return [c for c in calls if c[0] == "POST" and c[1].startswith("/api/signin")]


def test_row_shows_name_status_last_checked_and_button(ui_page):
    open_screen(ui_page, [item(), item(4, "Other", status="signed_in",
                                       checked_at="2030-01-02T10:00:00Z")])
    rows(ui_page).nth(1).wait_for()
    first, second = rows(ui_page).nth(0), rows(ui_page).nth(1)
    assert first.locator(".signin-name").inner_text() == "Example"
    assert first.locator(".signin-status").inner_text() == "Not signed in"
    assert first.locator(".signin-checked").inner_text() == "Never"
    assert second.locator(".signin-status").inner_text() == "Signed in"
    assert "2030" in second.locator(".signin-checked").inner_text()
    button = first.get_by_role("button", name="Sign in")
    assert button.get_attribute("aria-describedby") == "signin-company-3"
    assert not first.locator(".signin-link").is_visible()


def test_note_says_the_owner_signs_in_and_the_password_is_never_seen(ui_page):
    open_screen(ui_page, [item()])
    note = ui_page.locator(".signin-note").inner_text()
    assert "on the employer's own page" in note
    assert "never sees or stores your password" in note
    assert "create it yourself" in note
    assert ui_page.locator("#signin-panel-root input").count() == 0


def test_keyboard_sign_in_then_status_updates_and_is_announced(ui_page):
    items = [item()]
    _, calls = open_screen(ui_page, items, **{
        "POST /api/signin/3/open": (202, {"success": True})})
    button = rows(ui_page).get_by_role("button", name="Sign in")
    button.focus()
    ui_page.keyboard.press("Enter")
    wait_text(region(ui_page), "Opening the sign-in page for Example.")
    ui_page.locator(".signin-notice").wait_for()
    assert [c[:2] for c in posts(calls)] == [("POST", "/api/signin/3/open")]

    items[0] = item(status="signed_in", checked_at="2030-01-02T10:00:00Z")
    emit(ui_page, "signin_updated", {"company_id": 3, "status": "signed_in"})
    wait_text(rows(ui_page).locator(".signin-status"), "Signed in")
    wait_text(region(ui_page), "Example: Signed in.")
    assert not ui_page.locator(".signin-notice").is_visible()
    # The row was updated in place, so the focus is still on its button.
    assert ui_page.evaluate("document.activeElement.textContent") == "Sign in"


def test_status_updates_by_polling_without_an_event(ui_page):
    ui_page.clock.install()
    items = [item()]
    open_screen(ui_page, items)
    rows(ui_page).first.wait_for()
    items[0] = item(status="expired")
    ui_page.clock.run_for(11_000)
    wait_text(rows(ui_page).locator(".signin-status"), "Sign-in expired")


def test_watchlist_event_adds_and_removes_rows(ui_page):
    items = [item()]
    open_screen(ui_page, items)
    rows(ui_page).first.wait_for()
    items.append(item(4, "Other"))
    emit(ui_page, "watchlist_updated", {"company_id": 4, "status": "supported"})
    rows(ui_page).nth(1).wait_for()
    del items[:]
    emit(ui_page, "watchlist_updated", {"company_id": 4, "status": "supported"})
    ui_page.locator(".signin-empty").wait_for()
    assert rows(ui_page).count() == 0


def test_event_error_is_shown_until_the_next_attempt(ui_page):
    open_screen(ui_page, [item()], **{"POST /api/signin/3/open": (202, {"success": True})})
    rows(ui_page).first.wait_for()
    emit(ui_page, "signin_updated",
         {"company_id": 3, "status": "no_session", "error": "challenge_page"})
    error = rows(ui_page).locator(".signin-error")
    wait_text(error, "The site asked for a human check")
    wait_text(region(ui_page), "Example: The site asked for a human check")
    # A later ordinary refresh keeps it.
    emit(ui_page, "watchlist_updated", {"company_id": 3, "status": "supported"})
    ui_page.wait_for_timeout(200)
    assert error.is_visible()
    rows(ui_page).get_by_role("button", name="Sign in").click()
    error.wait_for(state="hidden")


@pytest.mark.parametrize("code", ["browser_unavailable", "disallowed_by_rules"])
def test_refused_open_shows_the_server_message(ui_page, code):
    message = f"refused {code}"
    open_screen(ui_page, [item()], **{
        "POST /api/signin/3/open": (409, {"error": message, "code": code})})
    button = rows(ui_page).get_by_role("button", name="Sign in")
    button.click()
    wait_text(rows(ui_page).locator(".signin-error"), message)
    wait_text(region(ui_page), f"Example: {message}")
    assert not ui_page.locator(".signin-notice").is_visible()
    assert button.get_attribute("aria-disabled") is None


def test_unavailable_company_has_reason_and_safe_link_instead_of_button(ui_page):
    open_screen(ui_page, [
        item(available=False, reason="The site asked for a human check."),
        item(4, "Odd", available=False, careers_url="javascript:alert(1)"),
    ])
    rows(ui_page).nth(1).wait_for()
    first, second = rows(ui_page).nth(0), rows(ui_page).nth(1)
    assert not first.get_by_role("button", name="Sign in").is_visible()
    assert first.locator(".signin-reason").inner_text() == "The site asked for a human check."
    link = first.get_by_role("link", name="Open careers page")
    assert link.get_attribute("href").startswith("https://")
    assert link.get_attribute("rel") == "noopener noreferrer"
    assert not second.locator(".signin-link").is_visible()
    assert second.locator(".signin-link").get_attribute("href") is None
    assert second.locator(".signin-reason").inner_text() == "AutoApply cannot open this site."


def test_company_names_are_text_not_markup(ui_page):
    open_screen(ui_page, [item(name="<img src=x onerror=alert(1)>")])
    rows(ui_page).first.wait_for()
    assert rows(ui_page).locator("img").count() == 0


def test_empty_state_leads_to_the_companies_screen(ui_page):
    open_screen(ui_page, [])
    ui_page.get_by_role("button", name="Go to Companies").click()
    ui_page.locator("#screen-watchlist").wait_for()


def test_load_error_and_retry(ui_page):
    error = (500, {"error": "Internal server error.", "code": "internal_error"})
    api = {"GET /api/signin": error}
    open_ui(ui_page, api)
    show_screen(ui_page, "signin")
    wait_text(ui_page.locator(".signin-load-error"), "Could not load sign-ins")
    api["GET /api/signin"] = {"items": [item()], "total": 1}
    ui_page.get_by_role("button", name="Try again").click()
    rows(ui_page).first.wait_for()
    assert not ui_page.locator(".signin-load-error").is_visible()


def test_every_page_of_companies_is_listed(ui_page):
    everything = [item(i, f"Company {i}") for i in range(1, 4)]
    open_ui(ui_page, {
        "GET /api/signin?limit=200&offset=0": {"items": everything[:2], "total": 3},
        "GET /api/signin?limit=200&offset=2": {"items": everything[2:], "total": 3},
    })
    show_screen(ui_page, "signin")
    rows(ui_page).nth(2).wait_for()


def test_spanish(ui_page):
    open_screen(ui_page, [item(status="expired")], locale="es")
    row = rows(ui_page).first
    row.wait_for()
    assert row.locator(".signin-status").inner_text() == "Sesión caducada"
    assert row.get_by_role("button", name="Iniciar sesión").is_visible()
    assert "nunca ve ni guarda su contraseña" in ui_page.locator(".signin-note").inner_text()


def test_waiting_keys_for_the_queue_screen_match_the_sad():
    expected = {
        "en": ("Waiting for sign-in", "Sign in", "I have signed in", "Dismiss",
               "{count} applications are waiting for sign-in."),
        "es": ("Esperando inicio de sesión", "Iniciar sesión", "Ya inicié sesión",
               "Descartar", "{count} solicitudes esperan inicio de sesión."),
    }
    for locale, values in expected.items():
        path = ROOT / "static" / "locales" / locale / "signin.json"
        waiting = json.loads(path.read_text(encoding="utf-8"))["waiting"]
        assert tuple(waiting[k] for k in
                     ("title", "sign_in", "resume", "dismiss", "announce")) == values
