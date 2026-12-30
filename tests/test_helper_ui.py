"""The helper on the Apply page when the extension is not there (#254)."""
# ruff: noqa: F401, F811

from __future__ import annotations

from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page

_ITEM = {"id": 7, "company": "Example", "title": "Engineer", "state": "prepared",
         "platform": "greenhouse", "app_can_fill": True, "helper_can_fill": True, "unfilled": [], "hold": None,
         "reason": None, "reason_code": None, "human_check": None, "apply_url": "https://x.example/1"}


def _start(page, method, item=_ITEM):
    api = {"GET /api/queue": {"items": [item], "total": 1, "counts": {"prepared": 1}},
           "GET /api/apply-method": {"method": method, "explained": True},
           "PUT /api/apply-method": lambda body: {"method": body["method"], "explained": True},
           "GET /api/helper": {"folder": "C:/AutoApply/extension"}}
    calls = open_ui(page, api)
    show_screen(page, "queue")
    page.wait_for_selector(".ready-queue-item")
    return api, calls


def test_opening_a_form_without_the_extension_shows_how_to_add_it(ui_page):
    _, calls = _start(ui_page, "helper")
    ui_page.click('[data-action="helper"]')
    ui_page.wait_for_selector(".helper-view-steps")
    assert "C:/AutoApply/extension" in ui_page.locator(".helper-view").inner_text()
    assert ui_page.locator(".helper-view iframe").count() == 0
    assert not [c for c in calls if "/helper/start" in c[1]]
    ui_page.click(".helper-view button:has-text('Close')")
    assert ui_page.locator(".helper-view").is_hidden()


def test_choosing_the_helper_shows_the_steps_and_open_next_uses_it(ui_page):
    api, calls = _start(ui_page, "app_browser")
    api["GET /api/apply-method"] = {"method": "helper", "explained": True}
    ui_page.select_option("#apply-method", "helper")
    ui_page.wait_for_selector(".helper-view-steps")
    assert ui_page.locator("#apply-method-helper").is_visible()
    ui_page.wait_for_selector('[data-action="helper"]')
    ui_page.click('[data-action="open-next"]')
    ui_page.wait_for_timeout(1200)
    assert not [c for c in calls if c[1].endswith("open-next")]


def test_a_form_on_the_employers_site_has_no_helper_button(ui_page):
    _start(ui_page, "helper", {**_ITEM, "app_can_fill": False, "helper_can_fill": False})
    assert ui_page.locator('[data-action="helper"]').count() == 0
    assert ui_page.locator('[data-action="own"]').is_visible()
