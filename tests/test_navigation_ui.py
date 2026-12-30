# ruff: noqa: F401, F811  (imported fixtures are used as parameters)
"""The six tabs, their second views and the settings button (#244)."""

from __future__ import annotations

import pytest

from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

TABS = {
    "en": ["Home", "Jobs", "Questions", "Apply", "Applied", "My info"],
    "es": ["Inicio", "Ofertas", "Preguntas", "Solicitar", "Enviadas", "Mis datos"],
}
SCREENS = ["dashboard", "postings", "watchlist", "needs-answer", "queue", "applications",
           "stored-info", "resume", "settings"]


def selected(page, where: str) -> list[str]:
    return page.eval_on_selector_all(
        f"{where} [role=tab][aria-selected=true]", "tabs => tabs.map(t => t.dataset.screen)")


def visible_screens(page) -> list[str]:
    return page.eval_on_selector_all(
        ".screen:not(.hidden)", "nodes => nodes.map(n => n.id.replace('screen-', ''))")


def focused(page) -> str:
    return page.evaluate("document.activeElement.dataset.screen")


@pytest.mark.parametrize("locale", ["en", "es"])
def test_tabs_follow_the_order_of_work(ui_page, locale):
    open_ui(ui_page, {}, locale=locale)
    assert ui_page.locator("#navbar .nav-tabs [role=tab]").all_inner_texts() == TABS[locale]
    assert ui_page.locator("#navbar [data-screen]").count() == 7        # and settings
    assert visible_screens(ui_page) == ["dashboard"]
    assert not ui_page.is_visible("#view-switch")


def test_every_screen_opens_by_click(ui_page):
    open_ui(ui_page, {})
    for screen in SCREENS:
        show_screen(ui_page, screen)
        assert visible_screens(ui_page) == [screen]
        assert ui_page.locator(f"#screen-{screen} > h2").inner_text()
    settings = ui_page.locator("#nav-settings")
    assert settings.get_attribute("aria-current") == "page"
    assert selected(ui_page, "#navbar") == []
    assert ui_page.locator("#navbar [role=tab][tabindex='0']").count() == 1
    show_screen(ui_page, "queue")
    assert settings.get_attribute("aria-current") is None


@pytest.mark.parametrize(("screen", "tab", "views"), [
    ("watchlist", "postings", ["Jobs", "Companies"]),
    ("resume", "stored-info", ["My details", "Resume"]),
])
def test_opening_a_second_view_selects_its_tab(ui_page, screen, tab, views):
    open_ui(ui_page, {})
    ui_page.evaluate("name => window.switchScreen(name)", screen)
    assert visible_screens(ui_page) == [screen]
    assert selected(ui_page, "#navbar") == [tab]
    assert selected(ui_page, "#view-switch") == [screen]
    assert ui_page.locator("#view-switch [role=tab]").all_inner_texts() == views
    labelled = ui_page.get_by_role(
        "tablist", name=ui_page.inner_text(f'#navbar [data-screen="{tab}"]'), exact=True)
    assert labelled.count() == 1
    ui_page.click(f'#navbar [data-screen="{tab}"]')                    # back to the first view
    assert visible_screens(ui_page) == [tab]


def test_navigation_by_keyboard(ui_page):
    open_ui(ui_page, {})
    ui_page.focus('#navbar [data-screen="dashboard"]')
    ui_page.keyboard.press("ArrowRight")
    assert (focused(ui_page), visible_screens(ui_page)) == ("postings", ["postings"])
    ui_page.keyboard.press("Tab")                                      # the settings button
    assert focused(ui_page) == "settings"
    ui_page.keyboard.press("Tab")                                      # then the switch
    assert focused(ui_page) == "postings"
    ui_page.keyboard.press("ArrowRight")
    assert (focused(ui_page), visible_screens(ui_page)) == ("watchlist", ["watchlist"])
    assert selected(ui_page, "#navbar") == ["postings"]
    ui_page.keyboard.press("Home")
    assert (focused(ui_page), visible_screens(ui_page)) == ("postings", ["postings"])
    ui_page.focus('#navbar [data-screen="postings"]')
    ui_page.keyboard.press("End")
    assert visible_screens(ui_page) == ["stored-info"]
    ui_page.focus("#nav-settings")
    ui_page.keyboard.press("Enter")
    assert visible_screens(ui_page) == ["settings"]


def test_only_the_open_view_is_refreshed(ui_page):
    calls = open_ui(ui_page, {"GET /api/watchlist": []})
    show_screen(ui_page, "watchlist")
    ui_page.locator(".watchlist-empty").wait_for()

    def asked(path):
        return sum(1 for method, url, _ in calls if method == "GET" and url.startswith(path))

    before = asked("/api/postings?"), asked("/api/watchlist")
    emit(ui_page, "watchlist_updated", {})
    emit(ui_page, "postings_updated", {})
    ui_page.wait_for_timeout(300)
    assert (asked("/api/postings?"), asked("/api/watchlist")) == (before[0], before[1] + 1)


def test_the_switch_follows_a_language_change(ui_page):
    open_ui(ui_page, {})
    show_screen(ui_page, "watchlist")
    ui_page.evaluate("window.setLocale('es')")
    ui_page.wait_for_function(
        "document.querySelector('#view-switch').textContent === 'OfertasEmpresas'")


@pytest.mark.parametrize(("width", "locale"), [(1280, "en"), (1280, "es"), (480, "en"), (480, "es")])
def test_no_screen_scrolls_sideways(ui_page, width, locale):
    ui_page.set_viewport_size({"width": width, "height": 800})
    open_ui(ui_page, {}, locale=locale)
    tops = [ui_page.locator(s).bounding_box()["y"] for s in
            ("#navbar .nav-tabs li:first-child", "#navbar .nav-tabs li:last-child")]
    assert abs(tops[0] - tops[1]) < 10                                 # one row of tabs
    for screen in SCREENS:
        show_screen(ui_page, screen)
        assert ui_page.evaluate("document.documentElement.scrollWidth") <= width, screen
