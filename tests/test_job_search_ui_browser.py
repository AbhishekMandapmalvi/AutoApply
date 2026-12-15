"""Multiple-source search and alert import through the browser with recorded responses."""

import threading

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from config.settings import AppConfig, save_config
from core.assisted_matching import evaluate
from core.job_discovery import normalize_job


def test_search_sources_review_and_import(tmp_path, monkeypatch, valid_app_config_data):
    from app import create_app

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    config = AppConfig(**valid_app_config_data)
    save_config(config)
    server = make_server("127.0.0.1", 0, create_app(), threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "https://carreiras.example.invalid/vagas/90"
    alternate = "https://jobs.example.invalid/jobs/90"

    def make_job(id, title, location, status, source):
        job = normalize_job("greenhouse", "demo", {
            "id": id, "title": title, "absolute_url": url,
            "location": {"name": location}, "content": "Atividades de estoque.",
            "first_published": "2026-12-14",
        }, "Empresa de teste")
        job.update(
            id=id, source=source, sources=[source], status="saved", origin="multisource", description_status=status,
            work_mode="remote" if id == 90 else "hybrid", resumes=[],
            link_confirmed=id != 90, links=[url, alternate, "javascript:alert(1)"],
        )
        if id == 90:
            job.update(web_original_url=alternate, published_at=None, published_label="há dois dias")
        job["match"] = evaluate(config.profile, config.search_criteria, job)
        job["match"]["title_compatibility"] = 80
        return job

    jobs = [
        make_job(90, "Auxiliar de estoque", "São Paulo, SP", "snippet", "jsearch"),
        make_job(91, "Estoquista", "Curitiba, PR", "full", "ashby"),
    ]
    report = {
        "sources": [{"id": "jsearch", "label": "JSearch", "state": "ok",
                     "received": 2, "accepted": 1, "quota_remaining": 9}],
        "discarded": [{"source": "jsearch", "title": "Anúncio repetido", "reason": "Duplicata"}],
        "rounds": ["Ampliada a modalidade"],
    }
    recorded = {}

    def settings_route(route):
        if route.request.method == "PUT":
            recorded["settings"] = route.request.post_data_json
            route.fulfill(json={"ok": True})
        else:
            route.fulfill(json={
                "sources": [{"id": "jsearch", "label": "JSearch", "enabled": True,
                             "has_key": True, "quota_remaining": 10}],
                "boards": {"ashby": ["demo"], "smartrecruiters": [], "workable": []},
            })

    def record_import(route):
        if route.request.headers["content-type"].startswith("multipart/form-data"):
            recorded["alert"] = route.request.post_data
        else:
            recorded["link"] = route.request.post_data_json
        route.fulfill(json={"job_ids": [90], "received": 1, "errors": []})

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 360, "height": 800})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.route("**/api/job-sources", settings_route)
            page.route("**/api/job-sources/suggest", lambda route: route.fulfill(json={
                "variants": ["Inventory Assistant", "Estoquista"],
            }))
            page.route("**/api/job-sources/manual", lambda route: route.fulfill(json={
                "links": [{"label": "Gupy", "url": "https://portal.gupy.io/job-search/term"}],
            }))
            page.route("**/api/job-sources/import", record_import)
            page.route("**/api/assistant/search-all", lambda route: route.fulfill(
                status=202, json={"task_id": "fixture"},
            ))
            page.route("**/api/assistant/tasks/fixture", lambda route: route.fulfill(json={
                "state": "completed",
                "result": {"job_ids": [90, 91], "received": 2, "errors": [], "report": report},
            }))
            page.route("**/api/assistant/jobs", lambda route: route.fulfill(json={"jobs": jobs}))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.locator("#tab-settings").click()
            page.locator("#job-source-options > summary").click()
            expect(page.locator("#job-source-switches")).to_contain_text("Cota restante: 10")
            expect(page.locator("#job-sources-settings input[type=password]")).to_have_count(0)
            page.locator("input[data-job-source=jsearch]").uncheck()
            page.locator("#job-board-ashby").fill("demo, segunda")
            page.get_by_role("button", name="Salvar fontes").click()
            expect(page.locator("#job-source-settings-status")).to_have_text("Fontes salvas.")
            assert recorded["settings"]["enabled"] == {"jsearch": False}
            assert recorded["settings"]["boards"]["ashby"] == ["demo", "segunda"]

            page.locator("#tab-preferences").click()
            page.locator("#job-search-options > summary").click()
            page.locator("#job-suggest-variants").click()
            expect(page.locator("#job-variant-draft")).to_have_value("Inventory Assistant\nEstoquista")
            page.locator("#job-variant-draft").fill("Assistente de estoque")
            page.locator("#job-accept-variants").click()
            expect(page.locator("#pref-search_variants")).to_have_value("Assistente de estoque")

            page.locator("#tab-jobs").click()
            page.locator("#job-manual-search > summary").click()
            expect(page.get_by_role("link", name="Abrir no Gupy")).to_have_attribute(
                "href", "https://portal.gupy.io/job-search/term",
            )
            page.locator("#assistant-search-all").click()
            cards = page.locator(".assistant-job")
            expect(cards).to_have_count(2)
            expect(cards.filter(has_text="Auxiliar de estoque")).to_contain_text("Sem nota")
            expect(cards.filter(has_text="Auxiliar de estoque")).to_contain_text("Compatibilidade do cargo")
            expect(cards.filter(has_text="Auxiliar de estoque")).to_contain_text("Link não confirmado")
            expect(cards.filter(has_text="Auxiliar de estoque")).to_contain_text("há dois dias")
            expect(cards.filter(has_text="Auxiliar de estoque").get_by_role("link", name="Abrir vaga")).to_have_attribute("href", url)
            expect(cards.locator('a[href^="javascript:"]')).to_have_count(0)
            page.get_by_text("Resumo por fonte", exact=True).click()
            expect(page.locator("#job-search-report")).to_contain_text("Cota restante: 9")
            page.get_by_text("Ver descartes (1)", exact=True).click()
            expect(page.get_by_text("Anúncio repetido", exact=True)).to_be_visible()
            page.locator("#assistant-list-filters > summary").click()
            page.locator("#assistant-min-score").fill("100")
            expect(cards).to_have_count(2)
            page.locator("#job-filter-city").fill("sao paulo")
            expect(cards).to_have_count(1)
            page.locator("#job-filter-city").fill("")
            page.locator("#job-filter-source").select_option("ashby")
            expect(cards).to_have_count(1)
            page.locator("#job-filter-source").select_option("")
            page.locator("#job-filter-published").fill("2026-12-14")
            expect(cards).to_have_count(1)
            page.locator("#job-filter-published").fill("")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

            page.locator('[data-job-view="search"]').click()
            page.locator("#job-import-options > summary").click()
            page.locator("#job-alert-file").set_input_files({
                "name": "alerta.eml", "mimeType": "message/rfc822",
                "buffer": ("Subject: Vaga\n\n" + url).encode(),
            })
            page.get_by_role("button", name="Importar alerta").click()
            expect(page.locator("#assistant-list-title")).to_have_text("Vagas importadas")
            expect(cards).to_have_count(1)
            assert 'filename="alerta.eml"' in recorded["alert"]
            page.locator('[data-job-view="search"]').click()
            page.locator("#job-import-url").fill(url)
            page.get_by_role("button", name="Importar anúncio").click()
            expect(page.locator("#assistant-list-title")).to_be_visible()
            expect(page.locator("#assistant-list-title")).to_have_text("Vagas importadas")
            assert recorded["link"] == {"url": url}
            assert not page_errors
            browser.close()
    finally:
        server.shutdown()
