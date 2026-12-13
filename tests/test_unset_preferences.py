"""Unanswered mobility preferences stay unselected and do not narrow the search."""

import threading

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from config.settings import SearchCriteria, load_config, save_config
from core.interview import Interview, save_interview
from db.database import Database


def test_new_profile_has_no_mobility_preferences(tmp_path, monkeypatch):
    from routes.assistant import current_config

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    criteria = current_config().search_criteria
    assert criteria.mobility.domestic_relocation is None
    assert criteria.mobility.international_relocation is None
    assert criteria.mobility.remote_enabled
    assert criteria.work_modes == []


def test_legacy_locations_preserve_implicit_domestic_exclusion():
    criteria = SearchCriteria(job_titles=[], locations=["São Paulo, SP, Brasil"])
    assert criteria.mobility.domestic_relocation is False
    assert criteria.mobility.direct_locations == ["São Paulo, SP, Brasil"]


@pytest.mark.parametrize("willing", [True, False])
def test_explicit_legacy_willingness_is_preserved(willing):
    config = SearchCriteria(job_titles=[], locations=[], willing_to_relocate=willing)
    assert config.mobility.domestic_relocation is willing
    assert config.mobility.international_relocation is willing


@pytest.fixture
def application(tmp_path, monkeypatch):
    import app_state
    from app import app

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(app_state, "db", Database(tmp_path / "preferences.db"))
    save_interview(tmp_path, Interview(queue=["work_modes", "locations", "contract_types", "salary"]))

    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()


def test_skipped_preferences_survive_saving_an_unrelated_field_in_chromium(application):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(application)
        for _ in range(4):
            page.locator("#interview-skip").click()
        expect(page.locator("#interview-review")).to_be_visible()
        page.locator('[data-screen="preferences"]').click()

        checked = page.locator("#assistant-work-modes input:checked")
        expect(checked).to_have_count(0)
        expect(page.locator("#mobility-domestic_relocation")).to_have_value("")
        expect(page.locator("#assistant-location-summary")).to_contain_text("Remoto: a confirmar")

        page.locator("#pref-job_titles-new").fill("Analista")

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        config = load_config()
        assert config.search_criteria.work_modes == []
        assert config.search_criteria.mobility.domestic_relocation is None
        assert config.search_criteria.mobility.remote_enabled

        page.locator('#assistant-work-modes input[value="hybrid"]').check()

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        config = load_config()
        assert config.search_criteria.work_modes == ["hybrid"]
        assert not config.search_criteria.mobility.remote_enabled

        page.locator('#assistant-work-modes input[value="hybrid"]').uncheck()

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        page.reload()
        page.locator('[data-screen="preferences"]').click()
        expect(checked).to_have_count(0)
        expect(page.locator("#assistant-location-summary")).to_contain_text("Remoto: a confirmar")
        assert load_config().search_criteria.mobility.remote_enabled
        browser.close()


def test_explicit_legacy_remote_exclusion_survives_unrelated_save_in_chromium(application):
    from routes.assistant import current_config

    config = current_config()
    config.search_criteria.mobility.remote_enabled = False
    save_config(config)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(application)
        page.locator('[data-screen="preferences"]').click()
        expect(page.locator("#assistant-work-modes input:checked")).to_have_count(0)
        expect(page.locator("#assistant-location-summary")).to_contain_text("Remoto: não aceito")
        page.locator("#pref-job_titles-new").fill("Desenvolvedor")

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")

        updated = load_config()
        assert updated.search_criteria.work_modes == []
        assert not updated.search_criteria.mobility.remote_enabled
        browser.close()



def test_autosave_reports_failure_and_retry_writes_latest_input(application):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 320, "height": 740})

        def fail_once(route):
            if route.request.method == "PUT":
                route.fulfill(status=500, content_type="application/json",
                              body='{"error":"Disco de teste indisponível"}')
            else:
                route.continue_()

        page.route("**/api/assistant/config", fail_once)
        page.goto(application)
        page.locator('[data-screen="my-profile"]').click()
        expect(page.locator("#contact-first_name")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.locator("#assistant-save").count() == 0

        page.locator("#contact-first_name").fill("Júlia")
        expect(page.locator("#assistant-save-status")).to_contain_text("Disco de teste indisponível")
        expect(page.locator("#assistant-retry-save")).to_be_visible()
        assert load_config() is None

        page.unroute("**/api/assistant/config", fail_once)
        page.locator("#assistant-retry-save").click()
        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        assert load_config().profile.first_name == "Júlia"
        browser.close()



def test_autosave_keeps_edits_made_during_an_inflight_write(application):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        blocked = []

        def pause_first_write(route):
            if route.request.method == "PUT" and not blocked:
                blocked.append(route)
            else:
                route.continue_()

        page.route("**/api/assistant/config", pause_first_write)
        page.goto(application)
        page.locator('[data-screen="my-profile"]').click()
        page.locator("#contact-first_name").fill("Júlia")
        expect(page.locator("#assistant-save-status")).to_contain_text("Salvando")
        page.locator("#contact-last_name").fill("Silva")
        blocked[0].continue_()
        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        assert load_config().profile.full_name == "Júlia Silva"
        browser.close()
