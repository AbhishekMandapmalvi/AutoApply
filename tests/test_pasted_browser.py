"""Exercise the pasted-vacancy flow in Chromium with a simulated provider."""

import json
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from docx import Document
from playwright.sync_api import expect, sync_playwright
from PyPDF2 import PdfReader
from werkzeug.serving import make_server

from config.settings import AppConfig, CareerEntry, load_config, save_config

ROOT = "/api/assistant/pasted-jobs"
DESCRIPTION = (
    "Requisitos obrigatórios: experiência com conferência de mercadorias; Excel avançado; SAP."
)
CONFIRMED = "Conferi mercadorias e atualizei registros de estoque."
SECOND = "Organizei a distribuição de caixas no depósito."


@pytest.fixture
def application(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only-token")
    monkeypatch.setattr("config.settings._check_keyring", lambda: False)
    import app_state
    from app import app
    from db.database import Database

    monkeypatch.setattr(app_state, "db", Database(tmp_path / "app.db"))
    save_config(
        AppConfig(
            profile=dict(
                first_name="Lia",
                last_name="Teste",
                email="lia@example.invalid",
                phone="", city="", state="", bio="",
                career_entries=[
                    CareerEntry(id="stock", category="experience", text=CONFIRMED, source="manual", confirmed=True),
                    CareerEntry(id="boxes", category="experience", text=SECOND, source="manual", confirmed=True),
                    CareerEntry(id="draft", category="skill", text="Domínio de SAP", source="manual", confirmed=False),
                ],
            ),
            search_criteria=dict(job_titles=[], locations=[]),
            llm=dict(provider="openai"),
            ai_consent=dict(assessment=True, resume=True),
        )
    )
    assessment = Mock(return_value=json.dumps({
        "language": "pt-BR",
        "requirements": [
            {
                "text": "experiência com conferência de mercadorias",
                "priority": "required", "evidence": [{"fact_id": "stock", "quote": CONFIRMED}],
            },
            {"text": "Excel avançado", "priority": "required", "evidence": []},
            {
                "text": "SAP",
                "priority": "required", "evidence": [{"fact_id": "draft", "quote": "Domínio de SAP"}],
            },
        ],
    }))
    drafting = Mock(return_value=json.dumps({
        "claims": [
            {"fact_id": "stock", "text": CONFIRMED, "excerpt": CONFIRMED},
            {"fact_id": "boxes", "text": SECOND, "excerpt": SECOND},
        ],
    }))
    monkeypatch.setattr("core.pasted_assessment.invoke_llm", assessment)
    monkeypatch.setattr("core.pasted_resume.invoke_llm", drafting)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    auth = {"Authorization": f"Bearer {app_state.api_token}"}
    try:
        yield f"http://127.0.0.1:{server.server_port}", app.test_client(), auth, assessment, drafting
    finally:
        server.shutdown()


def test_pasted_vacancy_full_workflow_in_chromium(application):
    address, api, auth, assessment, drafting = application
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1360, "height": 900}, accept_downloads=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(address)
        page.locator('[data-screen="assistant"]').click()
        page.locator('[data-job-view="compare"]').click()

        page.locator("#pasted-title").fill("Auxiliar de estoque")
        page.locator("#pasted-company").fill("Depósito Teste")
        page.locator("#pasted-url").fill("https://example.invalid/vagas/estoque")
        page.locator("#pasted-description").fill(DESCRIPTION)
        page.locator("#pasted-compare").click()
        expect(page.locator("#pasted-job-form")).to_have_attribute("inert", "")
        expect(page.locator("#pasted-gaps")).to_contain_text("2 de 3 requisitos obrigatórios")
        missing = page.locator(".pasted-missing")
        expect(missing).to_have_count(2)
        expect(missing.nth(0)).to_contain_text("Excel avançado")
        expect(missing.nth(1)).to_contain_text("SAP")
        expect(page.locator("#pasted-original")).to_have_text(DESCRIPTION)
        assert page.locator("#pasted-open").get_attribute("href") == "https://example.invalid/vagas/estoque"

        job_id = api.get(ROOT, headers=auth).json["jobs"][0]["id"]
        path = f"{ROOT}/{job_id}"
        assert api.get(f"{path}/download/pdf", headers=auth).status_code == 409
        assert api.put("/api/assistant/config", headers=auth, json={"ai_consent": {"resume": False}}).status_code == 200
        assert api.post(f"{path}/draft", headers=auth, json={}).status_code == 403
        assert api.put("/api/assistant/config", headers=auth, json={"ai_consent": {"resume": True}}).status_code == 200
        page.locator("#pasted-prepare").click()
        expect(page.locator(".pasted-claim")).to_have_count(2)
        expect(page.locator("#pasted-job-title")).to_have_text("Revisar currículo")
        page.get_by_text("Comparar com fatos de origem", exact=True).first.click()
        expect(page.locator(".pasted-claim").first).to_contain_text(CONFIRMED)
        expect(page.locator("#pasted-downloads")).to_be_hidden()
        assert api.post(f"{path}/approve", headers=auth, json={"claims": [10]}).status_code == 400
        page.get_by_role("checkbox", name="Incluir item 2").uncheck()
        page.locator("#pasted-approve").click()
        expect(page.locator("#pasted-downloads")).to_be_visible()
        for extension in ("pdf", "docx"):
            with page.expect_download() as download:
                page.locator(f'[data-pasted-download="{extension}"]').click()
            downloaded = download.value.path()
            if extension == "pdf":
                text = " ".join(p.extract_text() for p in PdfReader(str(downloaded)).pages)
            else:
                text = " ".join(p.text for p in Document(Path(downloaded)).paragraphs)
            assert CONFIRMED in " ".join(text.split())
            assert SECOND not in text
            assert "SAP" not in text and "Excel" not in text
        expect(page.locator("#pasted-draft-message")).to_contain_text("Download enviado")

        page.locator("#pasted-edit").click()
        expect(page.locator("#pasted-description")).to_be_focused()
        edited = "Requisitos para outra vaga de analista financeiro."
        page.locator("#pasted-description").fill(edited)
        expect(page.locator("#pasted-prepare")).to_be_hidden()
        expect(page.locator("#pasted-approve")).to_be_hidden()
        expect(page.locator("#pasted-downloads")).to_be_hidden()
        expect(page.locator('[data-job-view="resume"]')).to_be_hidden()
        expect(page.locator("#pasted-description")).to_have_value(edited)

        page.reload()
        page.locator('[data-screen="assistant"]').click()
        page.locator('[data-job-view="history"]').click()
        expect(page.locator("#pasted-history")).to_contain_text("Currículo pronto")
        page.locator(f"[data-pasted-open='{job_id}']").click()
        expect(page.locator("#pasted-downloads")).to_be_visible()
        expect(page.get_by_role("checkbox", name="Incluir item 2")).not_to_be_checked()
        assert assessment.call_count == drafting.call_count == 1
        for provider in (assessment, drafting):
            assert "lia@example.invalid" not in provider.call_args.args[0]
            assert "Domínio de SAP" not in provider.call_args.args[0]
        approved = api.get(path, headers=auth).json
        assert approved["selected_claims"] == [0]
        old_version = approved["versions"][0]["token"]
        page.locator("#pasted-regenerate").click()
        expect(page.locator("#pasted-draft-message")).to_contain_text("Rascunho pronto")
        expect(page.locator("#pasted-downloads")).to_be_hidden()
        assert drafting.call_count == 2
        assert api.get(f"{path}/versions/{old_version}/pdf", headers=auth).status_code == 200
        assert api.get(path, headers=auth).json["job"]["status"] == "resume_prepared"
        assert not errors
        browser.close()

    config = load_config()
    config.profile.career_entries[0].confirmed = False
    save_config(config)
    assert api.get(path, headers=auth).json["stale"]
    assert api.get(f"{path}/download/pdf", headers=auth).status_code == 409


def test_link_import_only_uses_supported_provider_and_specific_job(application, monkeypatch):
    _, api, auth, assessment, _ = application
    board = Mock(return_value=[
        {"source_id": "22", "title": "Outra vaga", "description": "Outros requisitos", "company": "Exemplo"},
        {"source_id": "42", "title": "Auxiliar de estoque", "description": DESCRIPTION, "company": "Exemplo"},
    ])
    monkeypatch.setattr("routes.pasted_jobs.fetch_board", board)
    assert api.post(f"{ROOT}/from-link", json={"url": "https://example.invalid/22"}, headers=auth).status_code == 400
    board.assert_not_called()
    posted = api.post(f"{ROOT}/from-link", json={
        "url": "https://job-boards.greenhouse.io/exemplo/jobs/42?utm_source=teste",
    }, headers=auth)
    assert posted.status_code == 202
    task_url = "/api/assistant/tasks/" + posted.json["task_id"]
    for _ in range(100):
        task = api.get(task_url, headers=auth).json
        if task["state"] != "running":
            break
        time.sleep(0.01)
    assert task["state"] == "completed"
    assert task["result"]["description"] == DESCRIPTION
    assert task["result"]["title"] == "Auxiliar de estoque"
    board.assert_called_once_with("greenhouse", "exemplo")
    assessment.assert_not_called()
