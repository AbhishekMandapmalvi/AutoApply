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
    "regions": [{"value": "US/New York", "count": 4}, {"value": "US/Oregon", "count": 1}],
    "cities": [{"value": "US/New York/Albany", "count": 3},
               {"value": "US/Oregon/Portland", "count": 1}],
    "levels": [{"value": v, "count": n} for v, n in (
        ("intern", 0), ("entry", 1), ("senior", 2), ("staff", 3), ("director", 0),
        ("unstated", 4))],
    "sponsorship": [{"value": "offered", "count": 1}, {"value": "refused", "count": 2},
                    {"value": "unstated", "count": 7}],
    "limits": [{"value": "citizen", "count": 2}, {"value": "resident", "count": 4},
               {"value": "clearance", "count": 3}],
    "remote": 5, "companies": [{"value": 3, "label": "<b>Acme</b>", "count": 10}],
}


def start(page, postings=None, **kwargs):
    items = [posting(1)] if postings is None else postings
    api = {"GET /api/postings": {"items": items, "total": len(items), "new_count": 0},
           "GET /api/postings/filters": OPTIONS,
           "POST /api/postings/seen": {"updated": 0}}
    calls = open_ui(page, api, **kwargs)
    show_screen(page, "postings")
    page.click(".postings-filters > summary")        # folded at first
    page.wait_for_selector('#postings-filter-country-list input[value="US"]', state="attached")
    return api, calls


def control(page, name):
    return page.locator(f"#postings-filter-{name}")


def pick(page, name, *values):
    """Open one list, tick or untick the values, and close it with the keyboard."""
    control(page, name).click()
    for value in values:
        page.locator(f'#postings-filter-{name}-list input[value="{value}"]').click()
    page.keyboard.press("Escape")


def choices(page, name):
    return [" ".join(text.split()) for text in
            page.locator(f"#postings-filter-{name}-list .multi-select-row").all_text_contents()]


def add_role(page, *names):
    for name in names:
        control(page, "q").fill(name)
        page.keyboard.press("Enter")


def asked(page, calls, path="/api/postings"):
    """The query of the last list request, once the screen is quiet."""
    page.wait_for_timeout(500)
    last = [c[1] for c in calls if urlsplit(c[1]).path == path][-1]
    query = {k: v[0] if len(v) == 1 else v
             for k, v in parse_qs(urlsplit(last).query).items()}
    for name in ("limit", "offset", "decision", "state"):
        query.pop(name, None)
    return query


def test_choices_have_names_and_counts(ui_page):
    start(ui_page)
    assert control(ui_page, "country").inner_text() == "Any"
    control(ui_page, "country").click()
    rows = ui_page.locator("#postings-filter-country-list .multi-select-row")
    assert [" ".join(text.split()) for text in rows.all_inner_texts()] == [
        "United States (7)", "United Kingdom (2)", "Not stated (1)"]
    assert " ".join(ui_page.locator(".postings-filter-hide").inner_text().split()) == (
        "Hide jobs that Say they do not sponsor visas (2) Take only US citizens (2)"
        " Take only US citizens and permanent residents (4) Need a security clearance (3)")
    assert "Senior or lead (2)" in " ".join(
        ui_page.locator(".postings-filter-level").inner_text().split())
    assert choices(ui_page, "company_id") == ["<b>Acme</b>(10)"]
    assert ui_page.locator(".postings-filters b").count() == 0


def test_filters_combine_in_one_request(ui_page):
    _, calls = start(ui_page)
    assert control(ui_page, "region").is_disabled()
    add_role(ui_page, "program manager", "product manager")
    pick(ui_page, "country", "US", "GB")
    pick(ui_page, "region", "US/New York", "US/Oregon")
    pick(ui_page, "city", "US/New York/Albany")
    ui_page.get_by_label("Senior or lead").check()
    ui_page.get_by_label("Entry, associate or junior").check()
    ui_page.get_by_label("Say they do not sponsor visas").check()
    ui_page.locator(".postings-filters").get_by_label("Remote only").check()
    expected = {"matching": "true", "q": ["program manager", "product manager"],
                "country": ["US", "GB"], "region": ["US/New York", "US/Oregon"],
                "city": "US/New York/Albany", "level": "entry,senior",
                "sponsorship": "not_refused", "remote": "true"}
    assert asked(ui_page, calls) == expected
    assert asked(ui_page, calls, "/api/postings/filters") == expected


def test_unticking_a_place_drops_what_lies_in_it(ui_page):
    _, calls = start(ui_page)
    pick(ui_page, "country", "US", "GB")
    pick(ui_page, "region", "US/New York", "US/Oregon")
    pick(ui_page, "city", "US/New York/Albany", "US/Oregon/Portland")
    pick(ui_page, "region", "US/Oregon")
    assert asked(ui_page, calls)["city"] == "US/New York/Albany"
    pick(ui_page, "country", "US")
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
    pick(ui_page, "country", "GB")
    ui_page.reload()
    ui_page.wait_for_selector("html[data-screens-ready]")
    show_screen(ui_page, "postings")
    assert ui_page.inner_text(".postings-filters > summary").split() == ["Filters", "on"]
    ui_page.click(".postings-filters > summary")
    assert asked(ui_page, calls) == {"matching": "true", "country": "GB"}
    assert control(ui_page, "country").inner_text() == "United Kingdom"


@pytest.mark.parametrize("saved", ["{", "null", "[1]", '{"q": 5, "level": "x", "scope": "y"}'])
def test_unusable_saved_filters_are_ignored(ui_page, saved):
    ui_page.add_init_script(
        f"localStorage.setItem('autoapply_postings_filters', {json.dumps(saved)});")
    _, calls = start(ui_page)
    assert asked(ui_page, calls) == {"matching": "true"}


def test_nothing_fits(ui_page):
    api, _ = start(ui_page, [])
    assert "No matching jobs" in ui_page.inner_text(".postings-empty")
    pick(ui_page, "country", "GB")
    ui_page.wait_for_function(
        "document.querySelector('.postings-empty').textContent.includes('fit these filters')")


def test_new_only_asks_which_of_the_new_ones_fit(ui_page):
    _, calls = start(ui_page, [posting(1, state="new"), posting(2, state="new")])
    pick(ui_page, "country", "US")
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
    pick(ui_page, "country", "US")
    assert asked(ui_page, calls) == {"matching": "true", "country": "US"}
    assert ui_page.locator(".postings-item").count() == 1


def test_every_control_has_a_name_in_spanish(ui_page):
    start(ui_page, locale="es")
    panel = ui_page.locator(".postings-filters")
    assert panel.locator("summary").inner_text() == "Filtros"
    assert panel.get_by_label("Nombres de puesto", exact=True).count() == 1
    for name in ("País", "Estado o región", "Ciudad", "Empresa"):
        assert panel.get_by_role("button", name=f"{name} Cualquiera").count() == 1
    assert "Estados Unidos(7)" in choices(ui_page, "country")


@pytest.mark.parametrize("locale", ["en", "es"])
def test_every_key_used_exists(locale):
    strings = set(json.loads((ROOT / "static/locales" / locale / "postings-filters.json")
                             .read_text(encoding="utf-8")))
    source = "".join((ROOT / "static/js" / name).read_text(encoding="utf-8")
                     for name in ("postings-filters.js", "multi-select.js"))
    used = set(re.findall(r"'postings-filters\.([a-z_]+)'", source))
    used |= {"title", "clear", "role", "country", "region", "city", "no_sponsorship", "company",
             "scope", "level", "remote", "hint", "notice", "change", "on"}
    used |= {f"level_{v['value']}" for v in OPTIONS["levels"]}
    used |= {"limits"} | {f"limit_{v['value']}" for v in OPTIONS["limits"]}
    assert used == strings


def test_a_role_not_yet_entered_is_kept(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "q").fill("program")
    pick(ui_page, "country", "US")                      # leaves the field without Enter
    assert asked(ui_page, calls) == {"matching": "true", "q": "program", "country": "US"}


def test_roles_can_be_added_and_removed(ui_page):
    _, calls = start(ui_page)
    add_role(ui_page, "designer", "designer")
    control(ui_page, "q").press_sequentially("analyst,<i>x</i>")
    ui_page.keyboard.press("Enter")
    tags = ui_page.locator(".postings-roles .tag span")
    assert tags.all_inner_texts() == ["designer", "analyst", "<i>x</i>"]
    errors = []
    ui_page.on("pageerror", lambda error: errors.append(str(error)))
    ui_page.get_by_role("button", name="Remove analyst").click()
    assert ui_page.evaluate("document.activeElement.id") == "postings-filter-q"
    ui_page.keyboard.press("Backspace")
    assert asked(ui_page, calls) == {"matching": "true", "q": "designer"}
    assert errors == []


def test_a_list_works_with_the_keyboard_and_keeps_its_place(ui_page):
    api, calls = start(ui_page)
    country = control(ui_page, "country")
    country.focus()
    ui_page.keyboard.press("ArrowDown")
    ui_page.keyboard.press("ArrowDown")                 # to the second country
    assert country.get_attribute("aria-expanded") == "true"
    api["GET /api/postings/filters"] = {
        **OPTIONS, "countries": [{"value": "GB", "count": 5}, {"value": "US", "count": 1}]}
    ui_page.keyboard.press("Space")
    assert asked(ui_page, calls) == {"matching": "true", "country": "GB"}
    # New counts, but the same order and the focus where it was, while it is open.
    assert choices(ui_page, "country")[:2] == ["United States(1)", "United Kingdom(5)"]
    assert ui_page.evaluate("document.activeElement.value") == "GB"
    ui_page.keyboard.press("Escape")
    assert country.get_attribute("aria-expanded") == "false"
    assert ui_page.evaluate("document.activeElement.id") == "postings-filter-country"
    country.click()
    assert choices(ui_page, "country")[0] == "United Kingdom(5)"     # chosen ones first
    ui_page.locator("#screen-postings-title").click()
    assert country.get_attribute("aria-expanded") == "false"


def test_a_long_list_can_be_searched(ui_page):
    cities = [{"value": f"US/Texas/City {n}", "count": 1} for n in range(30)]
    api, _ = start(ui_page)
    api["GET /api/postings/filters"] = {
        **OPTIONS, "cities": [*cities, {"value": "BR//S\u00e3o Paulo", "count": 1}]}
    pick(ui_page, "country", "US")
    ui_page.wait_for_function(
        "document.querySelectorAll('#postings-filter-city-list .multi-select-row').length > 30")
    control(ui_page, "city").click()
    box = ui_page.locator("#postings-filter-city-list input[type=search]")
    box.fill("sao")
    rows = ui_page.locator("#postings-filter-city-list .multi-select-row:visible")
    assert rows.count() == 1
    box.fill("nowhere")
    assert rows.count() == 0
    assert "Nothing to choose" in ui_page.inner_text("#postings-filter-city-list")


def test_the_button_says_what_is_chosen(ui_page):
    api, _ = start(ui_page)
    api["GET /api/postings/filters"] = (500, {"error": "x"})     # names do not wait for it
    pick(ui_page, "country", "US", "GB")
    assert control(ui_page, "country").inner_text() == "United States · United Kingdom"
    assert choices(ui_page, "region")[0] == "New York, United States(4)"
    pick(ui_page, "country", "unstated")
    assert control(ui_page, "country").inner_text() == "United States and 2 more"


SAVED = "/api/postings/saved-filter"
US = {"q": [], "country": ["US"], "region": [], "city": [], "level": ["senior"],
      "sponsorship": "", "remote": False, "company_id": [], "hide": []}


def puts(calls):
    return [c[2] for c in calls if c[:2] == ("PUT", SAVED)]


def test_every_change_is_given_to_the_app(ui_page):
    _, calls = start(ui_page)
    pick(ui_page, "country", "US")
    ui_page.get_by_label("Senior or lead").check()
    pick(ui_page, "company_id", "3")
    asked(ui_page, calls)
    assert puts(calls)[-1] == {**US, "company_id": [3]}
    ui_page.get_by_role("button", name="Clear filters").click()
    asked(ui_page, calls)
    assert puts(calls)[-1] == {**US, "country": [], "level": []}


def test_showing_all_jobs_does_not_change_the_filter(ui_page):
    _, calls = start(ui_page)
    control(ui_page, "scope").select_option("all")
    asked(ui_page, calls)
    assert puts(calls) == []


def test_the_app_s_filter_wins_over_the_browser_s_copy(ui_page):
    ui_page.add_init_script("localStorage.setItem('autoapply_postings_filters',"
                            " JSON.stringify({country: ['GB'], q: ['old']}));")
    api = {"GET /api/postings": {"items": [], "total": 0},
           "GET /api/postings/filters": OPTIONS, f"GET {SAVED}": {"filter": US}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "postings")
    assert asked(ui_page, calls) == {"matching": "true", "country": "US", "level": "senior"}
    assert puts(calls) == []


def test_a_filter_only_this_browser_knows_is_given_to_the_app(ui_page):
    ui_page.add_init_script("localStorage.setItem('autoapply_postings_filters',"
                            " JSON.stringify({country: ['US'], level: ['senior']}));")
    calls = open_ui(ui_page, {f"GET {SAVED}": {"filter": None}})     # no screen opened yet
    ui_page.wait_for_timeout(500)
    assert puts(calls) == [US]


def test_a_failed_save_is_tried_again(ui_page):
    ui_page.clock.install()
    api, calls = start(ui_page)
    api[f"PUT {SAVED}"] = (429, {"error": "Too many requests", "code": "too_many_requests"})
    pick(ui_page, "country", "US")
    ui_page.clock.run_for(1_000)
    api[f"PUT {SAVED}"] = {}
    ui_page.clock.run_for(6_000)
    ui_page.clock.run_for(20_000)
    assert [p["country"] for p in puts(calls)] == [["US"], ["US"]]


@pytest.mark.parametrize("screen", ["needs-answer", "queue"])
def test_other_screens_say_that_a_filter_is_on(ui_page, screen):
    start(ui_page)
    notice = ui_page.locator(f"#screen-{screen} .postings-filter-notice")
    show_screen(ui_page, screen)
    assert notice.is_hidden()
    show_screen(ui_page, "postings")
    pick(ui_page, "country", "US")
    show_screen(ui_page, screen)
    assert "Only jobs that fit your filters" in notice.inner_text()
    notice.get_by_role("button", name="Change filters").click()
    assert control(ui_page, "country").is_visible()


def test_jobs_open_only_to_some_can_be_hidden(ui_page):
    limited = {**posting(1), "limited_to": ["citizen", "clearance"]}
    _, calls = start(ui_page, postings=[limited, posting(2)])
    row = ui_page.locator(".postings-filter-hide")
    texts = [t for t in ui_page.locator(".postings-visa").all_inner_texts() if t]
    assert texts == ["Open only to US citizens. Needs a security clearance, or that you can get one"]
    row.get_by_label("Need a security clearance").check()
    row.locator('input[value="citizen"]').check()
    assert asked(ui_page, calls) == {"matching": "true", "hide": "citizen,clearance"}
    assert puts(calls)[-1]["hide"] == ["citizen", "clearance"]
    ui_page.get_by_role("button", name="Clear filters").click()
    assert puts(calls)[-1]["hide"] == []


@pytest.mark.parametrize(("saved", "ticked"), [("not_refused", True), ("offered", False),
                                               ("refused", False)])
def test_a_saved_sponsorship_choice_carries_over_or_is_cleared(ui_page, saved, ticked):
    api = {"GET /api/postings": {"items": [], "total": 0}, "GET /api/postings/filters": OPTIONS,
           f"GET {SAVED}": {"filter": {**US, "sponsorship": saved}}}
    calls = open_ui(ui_page, api)
    show_screen(ui_page, "postings")
    query = asked(ui_page, calls)
    box = ui_page.get_by_label("Say they do not sponsor visas")
    assert box.is_checked() is ticked
    assert query.get("sponsorship") == ("not_refused" if ticked else None)
    # What the panel cannot show does not go on filtering in the app either.
    assert puts(calls) == ([] if ticked else [US])
    if ticked:
        ui_page.click(".postings-filters > summary")
        box.uncheck()
        ui_page.wait_for_timeout(300)
        assert puts(calls) == [US]


def test_a_saved_filter_does_not_mark_jobs_seen_from_another_screen(ui_page):
    saved = {"role": ["Engineer"], "country": [], "region": [], "city": [], "level": [],
             "sponsorship": "", "company_id": [], "remote": False, "limited_to": []}
    job = {"id": 1, "title": "Engineer", "company_name": "Example", "state": "new",
           "decision": "none", "score": 90, "first_seen_at": "2026-01-01T00:00:00Z"}
    calls = open_ui(ui_page, {
        "GET /api/postings/saved-filter": {"filter": saved},
        "GET /api/postings": {"items": [job], "total": 1, "new_count": 1},
        "POST /api/postings/seen": {"updated": 1}})
    ui_page.wait_for_timeout(800)
    paths = [c[1].split("?")[0] for c in calls]
    assert "/api/postings/saved-filter" in paths
    assert "/api/postings" not in paths and "/api/postings/seen" not in paths
    with ui_page.expect_request("**/api/postings/seen"):
        show_screen(ui_page, "postings")
