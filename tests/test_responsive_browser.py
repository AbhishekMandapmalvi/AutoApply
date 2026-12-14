"""Exercise the assisted layout with narrow screens and long professional content."""

import threading

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from config.settings import AppConfig, save_config


def test_assisted_pages_keep_fields_inside_the_viewport(tmp_path, monkeypatch, valid_profile_data):
    from app import create_app

    long_text = "DetalheProfissional" * 20
    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    config = AppConfig(
        profile={
            **valid_profile_data,
            "first_name": "Perfil",
            "email": "perfil@example.invalid",
            "professional_links": ["https://example.invalid/" + long_text],
            "career_entries": [{
                "id": "profile-fixture",
                "category": "experience",
                "title": long_text,
                "text": "Experiência fictícia para a revisão de layout.",
                "source_excerpt": long_text,
            }],
        },
        search_criteria={
            "job_titles": [long_text],
            "locations": ["São Paulo, SP, Brasil"],
            "mobility": {
                "international_relocation": True,
                "destinations": [{"country": "Reino Unido", "priority": "A"}],
            },
        },
        llm={"provider": "openai", "endpoint": "https://example.invalid/v1"},
    )
    save_config(config)
    server = make_server("127.0.0.1", 0, create_app(), threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    layout_problems = []

    def check_layout(page, area, label):
        overflow = page.locator(area).evaluate(
            """root => [...root.querySelectorAll('*')].filter(element => {
                if (!element.getClientRects().length) return false;
                const box = element.getBoundingClientRect();
                return box.left < -1 || box.right > window.innerWidth + 1
                    || (element.tagName === 'PRE' && element.scrollWidth > element.clientWidth + 1);
            }).slice(0, 8).map(element => element.id || element.tagName)"""
        )
        if overflow or page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
            layout_problems.append((page.viewport_size["width"], label, overflow))

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 320, "height": 740})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.locator("#contact-first_name").wait_for(state="attached")

            for width in (320, 390, 768, 1280):
                page.set_viewport_size({"width": width, "height": 740})
                check_layout(page, "#navbar", "navegação")
                for area in ("conversation", "profile", "preferences", "jobs", "settings"):
                    page.locator(f"#tab-{area}").click()
                    panel = page.locator(f"#panel-{area}")
                    expect(panel).to_be_visible()
                    if area == "profile":
                        excerpt = panel.get_by_text("Trecho de origem", exact=True)
                        if not excerpt.locator("..").evaluate("details => details.open"):
                            excerpt.click()
                    elif area == "preferences":
                        advanced = panel.locator("#assistant-preferences-advanced")
                        if not advanced.evaluate("details => details.open"):
                            advanced.locator("summary").first.click()
                    elif area == "jobs":
                        panel.locator('[data-job-view="compare"]').click()
                        page.locator("#pasted-url").fill("https://example.invalid/" + long_text)
                        check_layout(page, "#pasted-job", "colar vaga")
                        panel.locator('[data-job-view="history"]').click()
                        filters = panel.locator("#assistant-list-filters")
                        if not filters.evaluate("details => details.open"):
                            filters.locator("summary").click()
                        check_layout(page, "#panel-jobs", "histórico e filtros")
                        panel.locator('[data-job-view="search"]').click()
                    check_layout(page, f"#panel-{area}", area)
                    if area == "settings" and width in (390, 1280):
                        page.screenshot(path=tmp_path / f"settings-{width}.png")

            for width in (1024, 1920):
                page.set_viewport_size({"width": width, "height": 900})
                check_layout(page, "#navbar", "barra no desktop")
                logo = page.locator("#navbar .logo").bounding_box()
                settings = page.locator("#tab-settings").bounding_box()
                status = page.locator("#nav-ai-indicator").bounding_box()
                content = page.locator("#app-screens").bounding_box()
                assert 0 <= logo["x"] <= 32
                assert 0 <= width - (status["x"] + status["width"]) <= 48
                assert 0 <= status["x"] - (settings["x"] + settings["width"]) <= 32
                assert content["width"] <= 1160
            page.locator("#navbar").screenshot(path=tmp_path / "navbar-1920.png")

            page.set_viewport_size({"width": 320, "height": 640})
            page.locator("#tab-profile").click()
            page.locator("#assistant-import-block > summary").click()
            page.locator("#assistant-import").set_input_files({
                "name": "perfil.txt",
                "mimeType": "text/plain",
                "buffer": f"Projetos\n\nDesenvolvi {long_text}.".encode(),
            })
            expect(page.locator("#assistant-import-review")).to_be_visible()
            imported_text = page.locator('#assistant-import-review textarea[data-import-field="text"]').first
            imported_text.scroll_into_view_if_needed()
            check_layout(page, "#assistant-import-review", "revisão de importação")
            expect(imported_text).to_be_in_viewport()
            expect(page.locator("#assistant-import-cancel")).to_be_in_viewport()
            page.screenshot(path=tmp_path / "import-review-320.png")
            page.locator("#assistant-import-cancel").click()

            locked_vault = {
                "status": "vault_unavailable", "message": "Configure o cofre do sistema.",
                "available": False, "account_id": None, "accounts": [],
            }
            unlocked_vault = {
                "status": "connected", "available": True, "account_id": "account",
                "accounts": [{"id": "account", "label": "conta@example.invalid"}],
                "message": "Conta conectada.",
            }

            def mock_vault_status(route):
                unlocked = page.evaluate("window.testVaultUnlocked === true")
                route.fulfill(json=unlocked_vault if unlocked else locked_vault)

            page.route("**/api/chatgpt/status", mock_vault_status)
            page.route("**/api/chatgpt/models", lambda route: route.fulfill(json={
                "models": [{"id": "test-model", "label": long_text}],
            }))
            page.locator("#tab-settings").click()
            page.locator("#ai-provider").select_option("chatgpt")
            expect(page.locator("#chatgpt-sign-in")).to_be_disabled()
            expect(page.locator("#chatgpt-status")).to_have_text("Configure o cofre do sistema.")

            retry = page.locator("#chatgpt-retry-vault")
            # Background status requests must see the locked vault until the retry click.
            retry.evaluate("""button => button.addEventListener('click', () => {
                window.testVaultUnlocked = true;
            }, {capture: true, once: true})""")
            retry.click()
            expect(page.locator("#chatgpt-sign-in")).to_be_enabled()
            expect(page.locator("#chatgpt-model")).to_have_value("test-model")
            page.get_by_role("button", name="Entendi").click()
            check_layout(page, "#panel-settings", "modelos do ChatGPT")
            assert not page_errors
            assert not layout_problems
            browser.close()
    finally:
        server.shutdown()
