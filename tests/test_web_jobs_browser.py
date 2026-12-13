"""Integrate web sources with the browser, the legacy ATS history and pasted analysis."""

import json
import threading
from unittest.mock import Mock

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from config.settings import AppConfig, save_config
from core.assisted_matching import evaluate
from core.assisted_workflow import list_jobs, persist_job, search_web_jobs
from core.job_discovery import normalize_job

WEB_URL = "https://careers.exemplo.com/vagas/analista-10?utm_source=web"
ATS_URL = "https://job-boards.greenhouse.io/acme/jobs/42"
DESCRIPTION = "Requisitos: conhecimento em Python e experiência profissional no Brasil."


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only-key")
    monkeypatch.setattr("config.settings._check_keyring", lambda: False)
    cfg = AppConfig(
        profile=dict(first_name="Lia", last_name="Teste", email="lia@example.invalid",
                     phone="", city="Curitiba", state="PR", country="Brasil", bio=""),
        search_criteria=dict(job_titles=["Analista"], locations=["Curitiba, PR, Brasil"]),
        llm=dict(provider="openai", protocol="responses"),
        bot=dict(min_match_score=0),
    )
    save_config(cfg)
    return cfg


def test_web_search_to_history_and_paste_in_chromium(config, monkeypatch, tmp_path):
    import app_state
    from app import app
    from db.database import Database

    db = Database(tmp_path / "app.db")
    monkeypatch.setattr(app_state, "db", db)
    archived = normalize_job("greenhouse", "archive", {
        "id": 10, "title": "Vaga já encerrada", "absolute_url": "https://job-boards.greenhouse.io/archive/jobs/10",
        "content": "Uma vaga de uma busca anterior.",
    })
    archived["availability"] = "closed"
    persist_job(db, archived, evaluate(config.profile, config.search_criteria, archived))
    provider = Mock(return_value=(json.dumps({"jobs": [
        {"title": "Analista remoto", "company": "Empresa Brasil", "url": WEB_URL,
         "location_hint": "Brasil", "work_mode_hint": "remote"},
        {"title": "Analista em Curitiba", "company": "ACME", "url": ATS_URL,
         "location_hint": "Curitiba", "work_mode_hint": ""},
        {"title": "Analista inventado", "company": "Sem fonte",
         "url": "https://out.example.org/vagas/999", "location_hint": "", "work_mode_hint": ""},
    ]}), {WEB_URL, ATS_URL}))
    monkeypatch.setattr("core.web_job_discovery.invoke_web_search", provider)
    verified = Mock(return_value={
        "description": DESCRIPTION, "description_status": "full", "location": "Curitiba, PR, Brasil",
        "country": "Brasil", "work_mode": "on-site", "required": ["Python"],
        "availability": "listed", "url_status": "verified", "url_message": "Confirmada na API oficial.",
    })
    monkeypatch.setattr("core.web_job_discovery.resolve_web_source", verified)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 320, "height": 740})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.locator('[data-screen="assistant"]').click()
            page.locator("#assistant-web-search").click()
            expect(page.locator("#assistant-message")).to_contain_text("autorização")
            provider.assert_not_called()
            assert page.request.put(
                f"http://127.0.0.1:{server.server_port}/api/assistant/config", data={"ai_consent": {"web_search": True}}
            ).ok
            page.reload()
            page.locator('[data-screen="assistant"]').click()
            page.locator("#assistant-web-search").click()
            expect(page.locator("#assistant-message")).to_contain_text("2 vagas no resultado")
            expect(page.locator("#assistant-list-title")).to_have_text("Resultados da busca")
            expect(page.locator("#assistant-list-title")).to_be_focused()
            position = page.locator("#assistant-list-title").bounding_box()
            navbar_height = page.locator("#navbar").bounding_box()["height"]
            assert position["y"] >= navbar_height
            assert page.locator("#job-navigation").bounding_box()["y"] >= navbar_height
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            cards = page.locator(".assistant-job")
            expect(cards).to_have_count(2)
            page.screenshot(path=str(tmp_path / "job-results-mobile.png"))
            # The sticky bar can become taller after text wrapping or larger browser fonts.
            taller_navbar = page.add_style_tag(content="#navbar { padding-bottom: 56px; }")
            page.locator('[data-job-view="results"]').press("Enter")
            expect(page.locator("#assistant-list-title")).to_be_focused()
            assert (
                page.locator("#job-navigation").bounding_box()["y"]
                >= page.locator("#navbar").bounding_box()["height"]
            )
            taller_navbar.evaluate("style => style.remove()")
            page.set_viewport_size({"width": 1280, "height": 900})
            page.locator('[data-job-view="results"]').click()
            page.screenshot(path=str(tmp_path / "job-results-desktop.png"))
            expect(cards.first).to_contain_text("Analista em Curitiba")
            expect(cards.first).to_contain_text("Listada na fonte")
            partial = cards.filter(has_text="Analista remoto")
            expect(partial).to_contain_text("Disponibilidade não confirmada")
            expect(partial).to_contain_text("cole o texto")
            expect(partial.locator('[data-generate]')).to_have_count(0)
            expect(partial.get_by_role("link", name="Abrir vaga")).to_have_attribute("href", WEB_URL)
            partial.get_by_role("button", name="Colar descrição completa").click()
            expect(page.locator("#pasted-title")).to_have_value("Analista remoto")
            expect(page.locator("#pasted-url")).to_have_value(WEB_URL)
            expect(page.locator("#pasted-description")).to_have_value("")
            expect(page.locator("#pasted-description")).to_be_focused()
            page.locator('[data-job-view="results"]').click()
            cards.first.get_by_role("button", name="Analisar vaga e preparar currículo").click()
            expect(page.locator("#pasted-description")).to_have_value(DESCRIPTION)
            expect(page.locator("#pasted-settings")).to_be_visible()
            page.locator('[data-job-view="history"]').click()
            expect(page.locator("#assistant-list-title")).to_have_text("Histórico de vagas")
            expect(cards).to_have_count(3)
            expect(cards.filter(has_text="Vaga já encerrada")).to_contain_text("Encerrada")
            assert not errors
            browser.close()
    finally:
        server.shutdown()
    verified.assert_called_once()
    provider.assert_called_once()
    assert "lia@example.invalid" not in provider.call_args.args[1]
    assert len(list_jobs(db)) == 3


def test_ats_aliases_deduplicate_and_keep_complete_description(config, monkeypatch, tmp_path):
    from db.database import Database

    db = Database(tmp_path / "app.db")
    legacy = normalize_job("lever", "acme", {
        "id": "abc-1",
        "text": "Analista",
        "hostedUrl": "https://jobs.lever.co/acme/abc-1",
        "applyUrl": "https://jobs.lever.co/acme/abc-1/apply",
        "descriptionPlain": DESCRIPTION,
        "categories": {"location": "Curitiba, Brasil"},
    }, "ACME")
    analysis = evaluate(config.profile, config.search_criteria, legacy)
    known_id = persist_job(db, legacy, analysis)
    hosted = "https://jobs.lever.co/acme/abc-1?utm_source=search"
    candidate = {
        **legacy, "source": "web", "origin": "web", "external_id": "web-hosted",
        "original_url": hosted, "apply_url": hosted,
        "canonical_url": "https://jobs.lever.co/acme/abc-1",
        "fingerprint": "unique-web", "description": "", "description_status": "missing",
        "availability": "unknown", "url_status": "unverified", "url_message": "Confira.",
    }
    discover = Mock(return_value=([candidate], []))
    monkeypatch.setattr("core.web_job_discovery.discover_web", discover)
    result = search_web_jobs(db, config)
    assert result["job_ids"] == [known_id]
    stored, = list_jobs(db)
    assert stored["description"] == DESCRIPTION
    assert stored["web_original_url"] == hosted

    candidate.update(availability="closed", url_status="closed", url_message="Encerrada.")
    assert search_web_jobs(db, config)["job_ids"] == []
    stored, = list_jobs(db)
    assert stored["id"] == known_id
    assert stored["availability"] == "closed"
