"""The filter panel of the Postings screen (#210), against a fake API."""

# ruff: noqa: F401, F811  (file-level: imported fixtures are used as parameters)
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_postings_ui import posting
from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page

ROOT = Path(__file__).resolve().parent.parent
OPTIONS = {
    "countries": [{"value": "US", "count": 7}, {"value": "GB", "count": 2},
                  {"value": "unstated", "count": 1}],
    "regions": [{"value": "New York", "count": 4}], "cities": [{"value": "Albany", "count": 3}],
    "levels": [{"value": v, "count": n} for v, n in (
        ("intern", 0), ("entry", 1), ("senior", 2), ("staff", 3), ("director", 0),
        ("unstated", 4))],
    "sponsorship": [{"value": "offered", "count": 1}, {"value": "refused", "count": 2},
                    {"value": "unstated", "count": 7}],
    "remote": 5, "companies": [{"value": 3, "label": "<b>Acme</b>", "count": 10}],
}


def start(page, postings=None, **kwargs):
    items = [posting(1)] if postings is None else postings
    api = {"GET /api/postings": {"items": items, "total": len(items), "new_count": 0},
           "GET /api/postings/filters": OPTIONS,
           "POST /api/postings/seen": {"updated": 0}}
    calls = open_ui(page, api, **kwargs)
    show_screen(page, "postings")
    page.wait_for_selector('#postings-filter-country option[value="US"]', state="attached")
    return api, calls


def control(page, name):
    return page.locator(f"#postings-filter-{name}")


def asked(page, calls, path="/api/postings"):
    """The query of the last list request, once the screen is quiet."""
    page.wait_for_timeout(500)
    last = [c[1] for c in calls if urlsplit(c[1]).path == path][-1]
    query = {k: v[0] for k, v in parse_qs(urlsplit(last).query).items()}
    for name in ("limit", "offset", "decision", "state"):
        query.pop(name, None)
    return query


def test_choices_have_names_and_counts(ui_page):
    start(ui_page)
    assert control(ui_page, "country").locator("option").all_inner_texts() == [
        "Any", "United States (7)", "United Kingdom (2)", "Not stated (1)"]
    assert "Hide jobs that say no (8)" in control(ui_page, "sponsorship").inner_text()
    assert "Senior or lead (2)" in " ".join(
        ui_page.locator(".postings-filter-levels").inner_text().split())
    assert "<b>Acme</b> (10)" in control(ui_page, "company_id").inner_text()
    assert ui_page.locator(".postings-filters b").count() == 0


def test_filters_combine_in_one_request(ui_page):
    _, calls = start(ui_page)
    assert control(ui_page, "region").is_disabled()
    control(ui_page, "q").type("program manager")
    control(ui_page, "country").select_option("US")
    control(ui_page, "region").select_option("New York")
    control(ui_page, "city").select_option("Albany")
    ui_page.get_by_label("Senior or lead").check()
    ui_page.get_by_label("Entry, associate or junior").check()
    control(ui_page, "sponsorship").select_option("not_refused")
    ui_page.locator(".postings-filters").get_by_label("Remote only").check()
    expected = {"matching": "true", "q": "program manager", "country": "US",
                "region": "New York", "city": "Albany", "level": "entry,senior",
                "sponsorship": "not_refused", "remote": "true"}
    assert asked(ui_page, calls) == expected
    assert asked(ui_page, calls, "/api/postings/filters") == expected


def test_another_country_drops_region_and_city(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "country").select_option("US")
    control(ui_page, "region").select_option("New York")
    control(ui_page, "country").select_option("GB")
    assert asked(ui_page, calls) == {"matching": "true", "country": "GB"}


def test_all_jobs(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "scope").select_option("all")
    assert asked(ui_page, calls) == {}


def test_clear_keeps_the_scope_and_moves_focus(ui_page):
    _, calls = start(ui_page)
    clear = ui_page.get_by_role("button", name="Clear filters")
    assert clear.is_hidden()
    control(ui_page, "scope").select_option("all")
    assert clear.is_hidden()
    ui_page.get_by_label("Staff or principal").focus()
    ui_page.keyboard.press("Space")
    assert asked(ui_page, calls) == {"level": "staff"}
    clear.focus()
    ui_page.keyboard.press("Enter")
    assert asked(ui_page, calls) == {}
    assert ui_page.evaluate("document.activeElement.id") == "postings-filter-q"
    assert not ui_page.get_by_label("Staff or principal").is_checked()


def test_filters_survive_a_reload(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "country").select_option("GB")
    ui_page.reload()
    ui_page.wait_for_selector("html[data-screens-ready]")
    show_screen(ui_page, "postings")
    assert asked(ui_page, calls) == {"matching": "true", "country": "GB"}
    assert control(ui_page, "country").input_value() == "GB"


@pytest.mark.parametrize("saved", ["{", "null", "[1]", '{"q": 5, "level": "x", "scope": "y"}'])
def test_unusable_saved_filters_are_ignored(ui_page, saved):
    ui_page.add_init_script(
        f"localStorage.setItem('autoapply_postings_filters', {json.dumps(saved)});")
    _, calls = start(ui_page)
    assert asked(ui_page, calls) == {"matching": "true"}


def test_nothing_fits(ui_page):
    api, _ = start(ui_page, [])
    assert "No matching postings" in ui_page.inner_text(".postings-empty")
    control(ui_page, "country").select_option("GB")
    ui_page.wait_for_function(
        "document.querySelector('.postings-empty').textContent.includes('fit these filters')")


def test_new_only_asks_which_of_the_new_ones_fit(ui_page):
    _, calls = start(ui_page, [posting(1, state="new"), posting(2, state="new")])
    control(ui_page, "country").select_option("US")
    ui_page.get_by_label("New only").check()
    assert asked(ui_page, calls) == {"matching": "true", "ids": "1,2", "country": "US"}


def test_sponsorship_is_shown_only_where_stated(ui_page):
    start(ui_page, [posting(1, sponsorship="refused"), posting(2)])
    assert ui_page.locator(".postings-visa:visible").all_inner_texts() == [
        "Says it does not sponsor visas"]


def test_choices_are_not_read_again_without_a_change(ui_page):
    ui_page.clock.install()
    _, calls = start(ui_page)
    ui_page.clock.run_for(35_000)
    assert len([c for c in calls if c[1].startswith("/api/postings/filters")]) == 1


def test_list_works_when_choices_fail(ui_page):
    api, calls = start(ui_page)
    api["GET /api/postings/filters"] = (500, {"error": "x", "code": "x"})
    control(ui_page, "country").select_option("US")
    assert asked(ui_page, calls) == {"matching": "true", "country": "US"}
    assert ui_page.locator(".postings-item").count() == 1


def test_every_control_has_a_name_in_spanish(ui_page):
    start(ui_page, locale="es")
    panel = ui_page.get_by_role("region", name="Filtros")
    for name in ("Nombre del puesto", "País", "Estado o región", "Ciudad", "Empresa"):
        assert panel.get_by_label(name, exact=True).count() == 1
    assert "Estados Unidos (7)" in control(ui_page, "country").inner_text()


@pytest.mark.parametrize("locale", ["en", "es"])
def test_every_key_used_exists(locale):
    strings = set(json.loads((ROOT / "static/locales" / locale / "postings-filters.json")
                             .read_text(encoding="utf-8")))
    source = (ROOT / "static/js/postings-filters.js").read_text(encoding="utf-8")
    used = set(re.findall(r"'postings-filters\.([a-z_]+)'", source))
    used |= {"title", "clear", "role", "country", "region", "city", "sponsorship", "company",
             "scope", "level", "remote", "hint", "notice", "change"}
    used |= {f"level_{v['value']}" for v in OPTIONS["levels"]}
    assert used == strings


def test_text_typed_just_before_another_choice_is_kept(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "q").fill("program")
    control(ui_page, "country").select_option("US")     # before the typing pause ends
    assert control(ui_page, "q").input_value() == "program"
    assert asked(ui_page, calls) == {"matching": "true", "q": "program", "country": "US"}


SAVED = "/api/postings/saved-filter"
US = {"q": "", "country": "US", "region": "", "city": "", "level": ["senior"],
      "sponsorship": "", "remote": False, "company_id": None}


def puts(calls):
    return [c[2] for c in calls if c[:2] == ("PUT", SAVED)]


def test_every_change_is_given_to_the_app(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "country").select_option("US")
    ui_page.get_by_label("Senior or lead").check()
    control(ui_page, "company_id").select_option("3")
    asked(ui_page, calls)
    assert puts(calls)[-1] == {**US, "company_id": 3}
    ui_page.get_by_role("button", name="Clear filters").click()
    asked(ui_page, calls)
    assert puts(calls)[-1] == {**US, "country": "", "level": []}


def test_showing_all_jobs_does_not_change_the_filter(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "scope").select_option("all")
    asked(ui_page, calls)
    assert puts(calls) == []


def test_the_app_s_filter_wins_over_the_browser_s_copy(ui_page):
    ui_page.add_init_script("localStorage.setItem('autoapply_postings_filters',"
                            " JSON.stringify({country: 'GB', q: 'old'}));")
    api = {"GET /api/postings": {"items": [], "total": 0},
           "GET /api/postings/filters": OPTIONS, f"GET {SAVED}": {"filter": US}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "postings")
    assert asked(ui_page, calls) == {"matching": "true", "country": "US", "level": "senior"}
    assert puts(calls) == []


def test_a_filter_only_this_browser_knows_is_given_to_the_app(ui_page):
    ui_page.add_init_script("localStorage.setItem('autoapply_postings_filters',"
                            " JSON.stringify({country: 'US', level: ['senior']}));")
    calls = open_ui(ui_page, {f"GET {SAVED}": {"filter": None}})     # no screen opened yet
    ui_page.wait_for_timeout(500)
    assert puts(calls) == [US]


def test_a_failed_save_is_tried_again(ui_page):
    ui_page.clock.install()
    api, calls = start(ui_page)
    api[f"PUT {SAVED}"] = (429, {"error": "Too many requests", "code": "too_many_requests"})
    control(ui_page, "country").select_option("US")
    ui_page.clock.run_for(1_000)
    api[f"PUT {SAVED}"] = {}
    ui_page.clock.run_for(6_000)
    ui_page.clock.run_for(20_000)
    assert [p["country"] for p in puts(calls)] == ["US", "US"]


@pytest.mark.parametrize("screen", ["needs-answer", "queue"])
def test_other_screens_say_that_a_filter_is_on(ui_page, screen):
    start(ui_page)
    notice = ui_page.locator(f"#screen-{screen} .postings-filter-notice")
    show_screen(ui_page, screen)
    assert notice.is_hidden()
    show_screen(ui_page, "postings")
    control(ui_page, "country").select_option("US")
    show_screen(ui_page, screen)
    assert "Only jobs that fit your filters" in notice.inner_text()
    notice.get_by_role("button", name="Change filters").click()
    assert control(ui_page, "country").is_visible()
