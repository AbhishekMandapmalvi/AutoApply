"""A review must change actual form fields, never merely produce valid JSON."""

import threading
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from config.settings import AppConfig, CareerEntry, load_config, save_config

FIXTURE = Path(__file__).parent / "fixtures" / "structured_career.md"


@pytest.fixture
def application(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMP", str(tmp_path))
    monkeypatch.setattr("config.settings._check_keyring", lambda: False)
    import app_state
    from app import app
    from db.database import Database

    monkeypatch.setattr(app_state, "db", Database(tmp_path / "app.db"))
    save_config(
        AppConfig(
            profile=dict(
                first_name="",
                last_name="",
                email="",
                phone="",
                city="",
                state="",
                country="Brasil",
                bio="",
            ),
            search_criteria=dict(job_titles=[], locations=[]),
        )
    )
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()


def open_import(page, url):
    page.goto(url)
    page.locator('[data-screen="my-profile"]').click()
    expect(page.locator("#contact-first_name")).to_be_visible()
    page.get_by_text("Importar ou recuperar informações", exact=True).click()


def test_review_cancel_edit_delete_confirm_and_actual_fields(application):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        open_import(page, application)
        page.locator("#assistant-import").set_input_files(FIXTURE)
        expect(page.locator("#assistant-import-review")).to_be_visible()
        expect(page.locator("#contact-first_name")).to_have_value("")
        page.locator("#assistant-import-cancel").click()
        expect(page.locator("#assistant-facts .assistant-fact")).to_have_count(0)
        page.locator("#assistant-import").set_input_files(FIXTURE)
        expect(page.locator('[data-review-category="experience"]')).to_have_count(2)
        expect(page.locator('[data-review-category="project"]')).to_have_count(7)
        page.locator('[data-import-contact="email"]').fill("reviewed@example.invalid")
        page.locator('[data-import-index="0"][data-import-field="title"]').fill(
            "Desenvolvimento revisado"
        )
        page.locator("[data-confirm-fact]").first.check()
        page.locator('[data-delete-import="3"]').click()
        page.locator("#assistant-import-apply").click()
        expect(page.locator("#contact-email")).to_have_value("reviewed@example.invalid")
        expect(page.locator("#assistant-facts .assistant-fact")).to_have_count(16)
        expect(page.locator('#assistant-facts input[id$="-confirmed"]:checked')).to_have_count(1)
        expect(page.locator("#fact-0-title")).to_have_value("Desenvolvimento revisado")
        expect(page.locator("#contact-location-reference")).to_be_checked()

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        profile = load_config().profile
        assert profile.email == "reviewed@example.invalid" and profile.generation_constraints
        assert len(profile.career_entries[0].activities) == 2
        page.reload()
        page.locator('[data-screen="my-profile"]').click()
        expect(page.locator("#contact-email")).to_have_value("reviewed@example.invalid")
        expect(page.locator("#assistant-facts .assistant-fact")).to_have_count(16)
        assert not errors
        browser.close()


def test_dedup_unsaved_import_and_explicit_basic_mode(application):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        open_import(page, application)
        page.locator("#assistant-import-mode").select_option("basic")
        with page.expect_response(lambda r: r.url.endswith("/api/assistant/import")):
            page.locator("#assistant-import").set_input_files(FIXTURE)
        expect(page.locator("#assistant-import-suggestions")).to_contain_text(
            "sem extração estruturada"
        )
        expect(page.locator("#assistant-facts .assistant-fact")).to_have_count(0)
        expect(page.locator("#contact-first_name")).to_have_value("")
        page.locator("#assistant-import-mode").select_option("structured")
        page.locator("#assistant-import").set_input_files(FIXTURE)
        expect(page.locator("#assistant-import-review")).to_be_visible()
        page.locator("#assistant-import-apply").click()
        expect(page.locator("#assistant-facts .assistant-fact")).to_have_count(17)
        page.locator("#assistant-import").set_input_files(FIXTURE)
        expect(page.locator("#assistant-import-summary")).to_contain_text("17 duplicatas")
        page.locator("#assistant-import-apply").click()
        expect(page.locator("#assistant-facts .assistant-fact")).to_have_count(17)
        assert not any(e.confirmed for e in load_config().profile.career_entries)
        browser.close()


def test_client_activity_crud_and_explicit_reimport_preserve_existing_history(
    application, tmp_path
):
    import copy

    from core.profile_import import draft_profile

    fixture = FIXTURE.with_name("client_activities.md")
    incoming = draft_profile(fixture.read_text(encoding="utf-8"), fixture.name)["entries"]
    old = copy.deepcopy(incoming)
    old[0].update(
        id="preserve-history-id",
        import_key="previous-parser",
        confirmed=True,
        title="Cargo revisado",
        text="Responsabilidades revisadas manualmente",
    )
    old[0]["activities"] = [old[0]["activities"][2]]
    old[0]["activities"][0]["title"] = "PoC de visão computacional"
    old[0]["activities"][0]["text"] = "Descrição revisada da PoC"
    cfg = load_config()
    cfg.profile.career_entries = [CareerEntry(**e) for e in old]
    save_config(cfg)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        open_import(page, application)
        page.locator("#assistant-import").set_input_files(fixture)
        expect(page.locator("[data-update-diff]")).to_be_visible()
        expect(page.locator("[data-include-fact]")).not_to_be_checked()
        expect(page.locator("[data-update-diff]")).to_contain_text("preserve-history-id")
        page.locator('[data-activity="1"][data-activity-field="text"]').fill("Edição não selecionada")
        expect(page.locator("#fact-0-confirmed")).to_be_checked()
        page.locator("#assistant-import-apply").click()
        expect(page.locator("#assistant-facts .assistant-fact")).to_have_count(2)
        assert load_config().profile.career_entries[0].confirmed
        # Reimport remains a proposal until explicitly selected and saved.
        page.locator("#assistant-import").set_input_files(fixture)
        page.locator("[data-include-fact]").check()
        page.locator('[data-activity="1"][data-activity-field="text"]').fill(
            "Entregas e sprints revisadas"
        )
        page.locator("#assistant-import-confirm-apply").click()

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        saved = load_config().profile.career_entries[0]
        assert saved.id == "preserve-history-id" and saved.confirmed
        assert (
            saved.title == "Cargo revisado"
            and saved.text == "Responsabilidades revisadas manualmente"
        )
        assert (
            len(saved.activities) == 3 and saved.activities[0].text == "Descrição revisada da PoC"
        )
        assert saved.activities[1].text == "Entregas e sprints revisadas"
        page.reload()
        page.locator('[data-screen="my-profile"]').click()
        first = page.locator("#assistant-facts .assistant-fact").first
        expect(first.locator("summary").first).to_contain_text("Grupo Horizonte")
        first.locator("summary").first.click()
        expect(first.locator("[data-activity-card]")).to_have_count(3)
        expect(first).to_contain_text("Empresa do vínculo contratual: Consultoria Aurora")
        first.locator("[data-add-activity]").click()
        expect(first.locator("[data-activity-card]")).to_have_count(4)
        first.locator('[data-activity="3"][data-activity-field="title"]').fill("Atividade manual")
        first.locator('[data-activity="3"][data-activity-field="text"]').fill(
            "Responsabilidade genérica"
        )
        first.locator('[data-activity="3"][data-activity-field="start_date"]').fill(
            "aproximadamente em 2026-09"
        )
        first.locator('[data-activity="3"][data-activity-field="end_date"]').fill("2026-10")
        first.locator('[data-activity="3"][data-activity-field="technologies"]').fill(
            "Python, FastAPI"
        )
        page.locator("#fact-0-confirmed").check()

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        saved = load_config().profile.career_entries[0]
        assert saved.activities[3].technologies == ["Python", "FastAPI"]
        assert (
            saved.activities[3].end_date == "2026-10"
            and "aproximadamente" in saved.activities[3].start_date
        )
        first.locator('[data-remove-activity="0:3"]').click()

        expect(page.locator("#assistant-save-status")).to_contain_text("salvas")
        assert len(load_config().profile.career_entries[0].activities) == 3
        page.reload()
        page.locator('[data-screen="my-profile"]').click()
        page.get_by_text("Importar ou recuperar informações", exact=True).click()
        page.locator("#assistant-import").set_input_files(fixture)
        expect(page.locator("#assistant-import-summary")).to_contain_text("2 duplicatas")
        expect(page.locator("[data-update-diff]")).to_have_count(0)
        assert len(load_config().profile.career_entries) == 2
        import json

        backups = list((tmp_path / "backups").glob("profile-before-import-*.json"))
        assert backups
        before = json.loads(backups[0].read_text(encoding="utf-8"))["career_entries"][0]
        assert before["id"] == "preserve-history-id" and before["confirmed"]
        assert len(before["activities"]) == 1
        assert not errors
        browser.close()


def test_interview_resume_edit_review_and_approve_in_browser(application):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 430, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(application)
        expect(page.locator("#contact-first_name")).to_be_hidden()
        page.locator("#interview-start").click()
        expect(page.locator("#interview-question")).to_contain_text("Que cargos")
        expect(page.locator("#interview-example")).to_contain_text("Auxiliar de estoque")
        page.locator("#interview-answer").fill("Desenvolvimento")
        page.locator("#interview-form button[type=submit]").click()
        expect(page.locator("#interview-question")).to_contain_text("dia a dia")
        page.locator("#interview-answer").fill("Prestei suporte aos clientes.")
        page.locator("#interview-form button[type=submit]").click()
        expect(page.locator("#interview-question")).to_contain_text("Qual era o seu cargo")
        expect(page.locator("#interview-hint")).to_contain_text("nome do cargo")
        answer = page.locator("#interview-answer")
        editable_while_saving = []

        def inspect_draft_save(route):
            if route.request.method == "POST" and route.request.post_data_json["action"] == "draft":
                editable_while_saving.append(answer.is_editable())
            route.continue_()

        page.route("**/api/assistant/interview", inspect_draft_save)
        answer.fill("Assistente de suporte")
        page.locator("#interview-previous").click()
        expect(page.locator("#interview-question")).to_contain_text("dia a dia")
        assert editable_while_saving == [False]
        expect(answer).to_be_editable()
        expect(answer).to_have_value("Prestei suporte aos clientes.")
        page.unroute("**/api/assistant/interview", inspect_draft_save)
        page.locator("#interview-previous").click()
        expect(page.locator("#interview-question")).to_contain_text("Que cargos")
        expect(page.locator("#interview-history-answer")).to_have_text("Desenvolvimento")
        expect(page.locator("#interview-previous")).to_be_disabled()
        page.locator("#interview-next").click()
        page.locator("#interview-answer").fill("Prestei suporte aos clientes da biblioteca.")
        page.get_by_role("button", name="Salvar correção").click()
        expect(page.locator("#interview-question")).to_contain_text("Qual era o seu cargo")
        expect(page.locator("#interview-answer")).to_have_value("Assistente de suporte")
        page.locator("#interview-pause").click()
        expect(page.locator("#interview-status")).to_contain_text("pausada")
        page.reload()
        page.locator("#interview-resume").click()
        expect(page.locator("#interview-question")).to_contain_text("Qual era o seu cargo")
        expect(page.locator("#interview-answer")).to_have_value("Assistente de suporte")
        page.locator("#interview-form button[type=submit]").click()
        expect(page.locator("#interview-question")).to_contain_text("empresa")
        page.locator("#interview-skip").click()
        expect(page.locator("#interview-question")).to_contain_text("período")
        page.locator("#interview-skip").click()
        expect(page.locator("#interview-question")).to_contain_text("projeto")
        expect(page.locator("#interview-history li")).to_have_count(3)
        expect(page.locator("#interview-older")).to_be_hidden()
        page.locator("#interview-archive summary").click()
        expect(page.locator("#interview-older li")).to_have_count(2)
        expect(page.locator("#interview-older li").first).to_contain_text("Desenvolvimento")
        page.locator("#interview-review").click()
        expect(page.locator("#assistant-import-review")).to_be_visible()
        page.locator('[data-review-preference=job_titles] [data-review-value]').fill("Analista de Suporte")
        page.locator("[data-import-field=text]").fill("Prestei suporte remoto aos clientes.")
        page.locator("[data-confirm-fact]").check()
        page.locator("#assistant-import-apply").click()
        expect(page.locator("#interview-approve")).to_be_visible()
        assert load_config().profile.career_entries[0].confirmed
        page.locator("#interview-approve").click()
        expect(page.locator("#interview-status")).to_contain_text("aprovado")
        cfg = load_config()
        assert cfg.search_criteria.job_titles == ["Analista de Suporte"]
        fact = cfg.profile.career_entries[0]
        assert fact.confirmed
        assert fact.text == "Prestei suporte remoto aos clientes."
        assert fact.title == "Assistente de suporte"
        assert fact.source_excerpt == "Prestei suporte aos clientes da biblioteca.\nAssistente de suporte"
        page.reload()
        expect(page.locator("#interview-status")).to_contain_text("aprovado")
        assert errors == []
        browser.close()


def test_work_mode_choices_skip_city_when_exclusively_remote(application):
    from config.settings import get_data_dir
    from core.interview import Interview, save_interview

    save_interview(get_data_dir(), Interview(queue=["work_modes", "locations", "salary"]))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 430, "height": 900})
        page.goto(application)
        expect(page.locator("#interview-hint")).to_contain_text("Marque todas")
        expect(page.locator("#interview-answer")).to_be_hidden()
        page.get_by_role("checkbox", name="Remoto", exact=True).check()
        page.locator("#interview-form button[type=submit]").click()
        expect(page.locator("#interview-question")).to_contain_text("salário mensal")
        expect(page.locator("#interview-history")).to_contain_text("Remoto")
        expect(page.locator("#interview-example")).to_contain_text("3,5 mil")
        browser.close()


def test_confirming_interview_items_saves_before_approval_and_survives_reload(application):
    from config.settings import CareerEntry, get_data_dir
    from core.interview import Interview, save_interview

    fact = CareerEntry(id="review-item", category="skill", text="Conferi mercadorias com uma planilha.")
    save_interview(get_data_dir(), Interview(queue=[], status="review", facts=[fact.model_dump()]))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(application)
        page.locator("#interview-review").click()
        page.locator("#assistant-import-confirm-apply").click()
        expect(page.locator("#interview-status")).to_contain_text("Revisão salva")
        assert load_config().profile.career_entries[0].confirmed
        page.reload()
        expect(page.locator("#interview-status")).to_contain_text("Revisão salva")
        expect(page.locator("#interview-approve")).to_be_visible()
        page.locator("#interview-approve").click()
        expect(page.locator("#interview-status")).to_contain_text("aprovado")
        assert len(load_config().profile.career_entries) == 1
        browser.close()


def test_dictation_preserves_draft_requires_review_and_handles_unavailable_microphone(application):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.add_init_script("""
            window.SpeechRecognition = class {
                start() {
                    window.dictation = this;
                    this.onstart();
                }
                stop() { this.stopped = true; }
                abort() { this.aborted = true; }
                emit(transcript, isFinal = true) {
                    const result = [{transcript}];
                    result.isFinal = isFinal;
                    this.onresult({results: [result], resultIndex: 0});
                }
            };
        """)
        page.goto(application)
        page.get_by_role("button", name="Começar entrevista").click()
        question = page.locator("#interview-question")
        answer = page.locator("#interview-answer")
        dictate = page.locator("#interview-dictate")
        status = page.locator("#interview-dictation-status")

        answer.fill("Busco")
        dictate.click()
        expect(status).to_contain_text("Ouvindo")
        assert page.evaluate("window.dictation.lang") == "pt-BR"
        page.evaluate("window.dictation.emit('trecho provisório', false)")
        expect(answer).to_have_value("Busco")
        page.evaluate("window.dictation.emit('cargos de suporte')")
        dictate.click()
        assert page.evaluate("window.dictation.stopped")
        page.evaluate("window.dictation.emit('e operações.'); window.dictation.onend()")
        expect(answer).to_have_value("Busco cargos de suporte e operações.")
        expect(status).to_contain_text("Revise o texto")
        expect(question).to_contain_text("Que cargos")
        expect(page.locator("#interview-history li")).to_have_count(0)

        dictate.click()
        page.get_by_role("tab", name="Meu perfil").click()
        page.wait_for_function("window.dictation.aborted")
        page.evaluate("window.dictation.emit('fora da entrevista')")
        page.get_by_role("tab", name="Conversa").click()
        expect(answer).to_have_value("Busco cargos de suporte e operações.")

        dictate.click()
        page.evaluate("window.dictation.onerror({error: 'not-allowed'}); window.dictation.onend()")
        expect(status).to_contain_text("Permita o uso do microfone")
        expect(dictate).to_have_text("Ditar resposta")
        answer.fill("Suporte e Operações")
        page.get_by_role("button", name="Responder", exact=True).click()
        expect(page.locator("#interview-history")).to_contain_text("Suporte e Operações")

        unsupported = browser.new_page()
        unsupported.add_init_script("window.SpeechRecognition = window.webkitSpeechRecognition = undefined;")
        unsupported.goto(application)
        expect(unsupported.locator("#interview-dictation-status")).to_contain_text("não está disponível")
        expect(unsupported.locator("#interview-dictate")).to_be_hidden()
        expect(unsupported.locator("#interview-answer")).to_be_editable()
        browser.close()
