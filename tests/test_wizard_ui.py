"""First-run setup: contact details, wanted jobs, resume, done (#243)."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import pytest

from config.settings import AppConfig
from tests.ui_harness import open_ui, ui_browser, ui_page

FIRST_RUN = {"GET /api/setup/status": {"is_first_run": True}}
FILE = {"name": "cv.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4\n%%EOF\n"}


def _next(page, step: int) -> None:
    page.click(".wizard-step.active .btn-primary")
    page.wait_for_selector(f'.wizard-step.active[data-step="{step}"]')


def _to_the_end(page) -> None:
    page.fill("#wiz-first-name", "Jane")
    page.fill("#wiz-last-name", "Doe")
    page.fill("#wiz-email", "jane@example.com")
    for step in (1, 2, 3):
        _next(page, step)


def _sent(calls, method: str, path: str) -> list:
    return [body for m, p, body in calls if (m, p) == (method, path)]


@pytest.mark.parametrize("locale", ["en", "es"])
def test_the_whole_setup(ui_page, locale):
    errors: list[str] = []
    ui_page.on("pageerror", lambda e: errors.append(str(e)))
    calls = open_ui(ui_page, FIRST_RUN, locale=locale)

    # Contact details: a name and an email are needed to go on
    assert ui_page.input_value("#wiz-phone-code") == "+1"
    ui_page.fill("#wiz-first-name", "Jane")
    ui_page.fill("#wiz-last-name", " Doe ")
    ui_page.fill("#wiz-email", "jane")
    ui_page.click(".wizard-step.active .btn-primary")
    assert ui_page.is_visible('.wizard-step.active[data-step="0"]')
    assert ui_page.evaluate("document.activeElement.id") == "wiz-email"
    for name, value in {"email": "jane@example.com", "phone": "555-0100", "city": "Springfield",
                        "state": "IL", "zip": "62701",
                        "linkedin": "https://example.com/in/jane"}.items():
        ui_page.fill(f"#wiz-{name}", value)
    _next(ui_page, 1)
    assert ui_page.evaluate("document.activeElement.tagName") == "H2"

    # Wanted jobs: one added with Enter, one left in the field
    ui_page.fill("#wiz-titles-tags input", "Engineer")
    ui_page.press("#wiz-titles-tags input", "Enter")
    ui_page.fill("#wiz-titles-tags input", "Analyst")
    ui_page.fill("#wiz-locations-tags input", "Austin, TX")
    ui_page.focus("#wiz-remote")
    ui_page.keyboard.press("Space")
    _next(ui_page, 2)

    ui_page.set_input_files("#wiz-resume-input", FILE)
    assert "cv.pdf" in ui_page.get_attribute("#wiz-resume-zone", "aria-label")
    _next(ui_page, 3)
    summary = ui_page.inner_text("#wizard-summary")
    for value in ("Jane Doe", "jane@example.com", "Springfield, IL, United States",
                  "Engineer, Analyst", "Austin, TX", "cv.pdf"):
        assert value in summary
    assert ui_page.get_attribute("#wizard-progress", "aria-valuenow") == "4"
    assert "wizard." not in ui_page.inner_text("#wizard-box")

    ui_page.click("#wizard-finish")
    ui_page.wait_for_selector("#navbar:not(.hidden)")
    assert ui_page.is_hidden("#wizard-overlay")
    [sent] = _sent(calls, "PUT", "/api/config")
    assert sent == {
        "profile": {
            "first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
            "phone_country_code": "+1", "phone": "555-0100", "city": "Springfield",
            "state": "IL", "zip_code": "62701", "country": "United States", "bio": "",
            "linkedin_url": "https://example.com/in/jane",
        },
        "search_criteria": {"job_titles": ["Engineer", "Analyst"],
                            "locations": ["Austin, TX"], "remote_only": True},
    }
    config = AppConfig(**sent)
    assert config.profile.full_name == "Jane Doe"
    assert config.search_criteria.keywords_include == []
    [upload] = _sent(calls, "POST", "/api/resume")
    assert b'filename="cv.pdf"' in upload and FILE["buffer"] in upload
    assert errors == []


def test_only_name_and_email_are_needed(ui_page):
    calls = open_ui(ui_page, FIRST_RUN)
    ui_page.click(".wizard-step.active .btn-primary")
    assert ui_page.evaluate("document.activeElement.id") == "wiz-first-name"
    _to_the_end(ui_page)
    ui_page.click("#wizard-finish")
    ui_page.wait_for_selector("#navbar:not(.hidden)")
    AppConfig(**_sent(calls, "PUT", "/api/config")[0])
    assert _sent(calls, "POST", "/api/resume") == []


def test_a_refused_resume_is_shown(ui_page):
    messages: list[str] = []
    ui_page.on("dialog", lambda d: (messages.append(d.message), d.accept()))
    open_ui(ui_page, {**FIRST_RUN, "POST /api/resume": (400, {"error": "Not a PDF."})})
    ui_page.set_input_files("#wiz-resume-input", FILE)
    _to_the_end(ui_page)
    ui_page.click("#wizard-finish")
    ui_page.wait_for_selector("#navbar:not(.hidden)")
    assert len(messages) == 1 and "Not a PDF." in messages[0]


def test_a_setup_that_was_not_saved_can_be_sent_again(ui_page):
    api = {**FIRST_RUN, "PUT /api/config": (400, {"error": "Invalid."})}
    calls = open_ui(ui_page, api)
    ui_page.set_input_files("#wiz-resume-input", FILE)
    _to_the_end(ui_page)
    ui_page.click("#wizard-finish")
    ui_page.wait_for_function("document.getElementById('wizard-error').textContent !== ''")
    assert "Invalid." in ui_page.inner_text("#wizard-error")
    assert ui_page.is_visible("#wizard-overlay")
    assert _sent(calls, "POST", "/api/resume") == []

    del api["PUT /api/config"]
    ui_page.click("#wizard-finish")
    ui_page.wait_for_selector("#navbar:not(.hidden)")
    assert len(_sent(calls, "POST", "/api/resume")) == 1


def test_the_fields_have_names(ui_page):
    open_ui(ui_page, FIRST_RUN, locale="es")
    unnamed = ui_page.eval_on_selector_all(
        "#wizard-box input:not([type=file])",
        """inputs => inputs.filter(i => !i.labels.length && !i.ariaLabel
             && !document.getElementById(i.getAttribute('aria-labelledby'))).map(i => i.id)""")
    assert unnamed == []
    assert ui_page.locator("#wiz-titles-tags input").get_attribute("aria-labelledby") \
        == "wiz-titles-label"
    assert ui_page.evaluate("document.documentElement.lang") == "es"
