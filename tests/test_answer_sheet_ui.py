# ruff: noqa: F401, F811  (imported fixtures are used as parameters)
"""Own-browser apply on the queue screen (#203): fake API behind the UI harness."""

from __future__ import annotations

from tests.test_ready_queue_ui import FakeQueue, action, make_item, open_queue, row, tab_to
from tests.ui_harness import ui_browser, ui_page

SHEET = {
    "item_id": 1, "apply_url": "https://jobs.example.test/1", "questions_known": True,
    "entries": [
        {"label": "First name", "value": "Jane", "answered": True, "required": True,
         "sensitive": False},
        {"label": "Sponsorship?", "value": "secret-no", "answered": True, "required": True,
         "sensitive": True},
        {"label": "Why us?", "value": None, "answered": False, "required": True,
         "sensitive": False},
    ],
    "legal_texts": [{"text": "We keep your data.", "required": True, "status": "pending"}],
    "resume": {"path": "/files/resume.pdf", "name": "resume.pdf"},
}


def choice(method="app_browser", explained=False):
    return {"method": method, "explained": explained}


def own_item(item_id):
    return make_item(item_id, platform="ashby", app_can_fill=False)


def make_queue(*items):
    queue = FakeQueue(*items)
    queue.api["GET /api/apply-method"] = choice()
    for item_id in queue.items:
        queue.api[f"GET /api/queue/{item_id}/answer-sheet"] = SHEET
        queue.api[f"POST /api/queue/{item_id}/answer-sheet/open"] = {"opened": True}
        queue.api[f"POST /api/queue/{item_id}/answer-sheet/applied"] = (
            lambda _, i=item_id: queue.set(i, "dismissed"))
    return queue


def posts(calls):
    return [path for method, path, _ in calls if method == "POST"]


def test_apply_in_own_browser_from_the_keyboard(ui_page):
    queue = make_queue(own_item(1))
    calls = open_queue(ui_page, queue)
    assert action(ui_page, 1, "open").count() == 0      # no app filling for this platform
    assert posts(calls) == []

    ui_page.focus('#navbar a[data-screen="queue"]')
    tab_to(ui_page, '[data-id="1"] [data-action="own"]')
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_selector(".answer-sheet")
    assert "/api/queue/1/answer-sheet/open" in posts(calls)

    text = row(ui_page, 1).inner_text()
    for expected in ("Did you apply?", "Jane", "Unanswered and required",
                     "/files/resume.pdf", "We keep your data.", "Not approved"):
        assert expected in text
    assert "secret-no" not in ui_page.content()         # masked, and not in the page
    reveal = row(ui_page, 1).locator('[data-action="sheet-reveal"]')
    reveal.focus()
    ui_page.keyboard.press("Space")
    assert "secret-no" in row(ui_page, 1).inner_text()
    assert reveal.get_attribute("aria-pressed") == "true"

    # http://ui.test has no clipboard of its own (the app's 127.0.0.1 has).
    ui_page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: "
                     "{writeText: async t => { window.__copied = t }}})")
    row(ui_page, 1).locator('[data-action="sheet-copy"]').nth(1).press("Enter")
    ui_page.wait_for_function("window.__copied === 'Jane'")

    row(ui_page, 1).locator('[data-action="later"]').press("Enter")
    ui_page.wait_for_selector("text=You have not said whether you applied.")
    assert ui_page.locator(".answer-sheet").count() == 0
    assert not any(p.endswith("/applied") for p in posts(calls))

    ui_page.on("dialog", lambda d: d.accept())
    row(ui_page, 1).locator('[data-action="did-apply"]').press("Enter")
    ui_page.wait_for_selector('.ready-queue-item[data-id="1"]', state="detached")
    assert "/api/queue/1/answer-sheet/applied" in posts(calls)


def test_saying_no_records_nothing(ui_page):
    queue = make_queue(own_item(1))
    calls = open_queue(ui_page, queue)
    action(ui_page, 1, "own").click()
    ui_page.wait_for_selector(".answer-sheet-ask")
    action(ui_page, 1, "did-not").click()
    ui_page.wait_for_selector(".answer-sheet-ask", state="detached")
    assert posts(calls) == ["/api/queue/1/answer-sheet/open"]


def test_the_risk_is_explained_before_the_app_browser_is_used(ui_page):
    queue = make_queue(make_item(1))
    queue.api["POST /api/apply-method/explained"] = choice(explained=True)
    calls = open_queue(ui_page, queue)
    messages = []

    def refuse(dialog):
        messages.append(dialog.message)
        dialog.dismiss()

    ui_page.on("dialog", refuse)
    action(ui_page, 1, "open").click()
    ui_page.click('[data-action="open-next"]')
    assert len(messages) == 2 and "spam" in messages[0]
    assert posts(calls) == []

    ui_page.remove_listener("dialog", refuse)
    ui_page.on("dialog", lambda d: d.accept())
    action(ui_page, 1, "open").click()
    ui_page.wait_for_selector('.ready-queue-item[data-state="ready"]')
    assert posts(calls) == ["/api/apply-method/explained", "/api/queue/1/open"]


def test_changing_the_setting(ui_page):
    queue = make_queue(make_item(1), own_item(2))

    def change(body):
        queue.api["GET /api/apply-method"] = choice(body["method"], explained=True)
        return choice(body["method"], explained=True)

    queue.api["PUT /api/apply-method"] = change
    calls = open_queue(ui_page, queue)
    control = ui_page.get_by_label("Greenhouse forms")
    warning = ui_page.get_by_text("not yet been proven with a real submission")
    assert control.input_value() == "app_browser" and warning.count() == 1
    assert warning.is_visible()
    assert warning.get_attribute("id") in control.get_attribute("aria-describedby")
    assert "btn-primary" in action(ui_page, 1, "open").get_attribute("class")

    control.select_option("own_browser")
    ui_page.wait_for_selector('[data-id="1"] [data-action="own"].btn-primary')
    assert ("PUT", "/api/apply-method", {"method": "own_browser"}) in calls
    assert not warning.is_visible()
    # Still offered for Greenhouse, and never for another platform.
    assert action(ui_page, 1, "open").count() == 1 and action(ui_page, 2, "open").count() == 0
    assert "own site" not in row(ui_page, 2).inner_text()


def test_a_refused_risk_leaves_the_choice_alone(ui_page):
    queue = make_queue(make_item(1))
    queue.api["GET /api/apply-method"] = choice("own_browser")
    calls = open_queue(ui_page, queue)
    ui_page.on("dialog", lambda d: d.dismiss())
    control = ui_page.get_by_label("Greenhouse forms")
    control.select_option("app_browser")
    assert control.input_value() == "own_browser"
    assert not [call for call in calls if call[:2] == ("PUT", "/api/apply-method")]
    assert posts(calls) == []


def test_spanish(ui_page):
    queue = make_queue(own_item(1))
    open_queue(ui_page, queue, locale="es")
    action(ui_page, 1, "own").click()
    ui_page.wait_for_selector(".answer-sheet")
    text = ui_page.inner_text("#ready-queue-root")
    assert "Hoja de respuestas" in text and "ready-queue." not in text
    assert "aún no se ha comprobado con un envío real" in text


def test_an_employer_hosted_or_failed_item_offers_the_own_browser(ui_page):
    queue = make_queue(
        make_item(1, app_can_fill=False, employer_hosted=True),
        make_item(2, "failed", own_browser_suggested=True))
    open_queue(ui_page, queue)
    assert "hosts the form on its own site" in row(ui_page, 1).inner_text()
    assert action(ui_page, 1, "open").count() == 0 and action(ui_page, 1, "own").count() == 1
    assert "apply in your own browser" in row(ui_page, 2).inner_text()
    assert "btn-primary" in action(ui_page, 2, "own").get_attribute("class")
    ui_page.click('[data-action="open-next"]')
    ui_page.wait_for_selector(".ready-queue-error:visible")


def test_answers_are_saved_for_the_company_on_the_sheet(ui_page):
    queue = make_queue(own_item(1))
    path = "/api/queue/1/answer-sheet"
    question = {"label": "Python or Go?", "value": None, "answered": False, "required": True,
                "sensitive": False, "field_name": "q1", "field_type": "single_select",
                "options": [{"label": "Python", "value": "1"}, {"label": "Go", "value": "2"}]}

    def entry(label, value):
        return {"label": label, "value": value, "answered": True, "required": False,
                "sensitive": False}

    queue.api[f"GET {path}"] = {**SHEET, "questions_known": False, "entries": [question]}
    queue.api[f"POST {path}/answer"] = lambda body: (
        entry("Python or Go?", "Go") if "field_name" in body
        else entry(body["question"], body["value"]))
    calls = open_queue(ui_page, queue)
    action(ui_page, 1, "sheet").click()

    ui_page.get_by_label("Python or Go?").select_option("Go")
    ui_page.get_by_label("Question, as the form words it").fill("Favourite tool?")
    save = ui_page.get_by_role("button", name="Save for this company")
    save.first.click()
    ui_page.wait_for_selector(".answer-sheet-value:text-is('Go')")
    # What was typed elsewhere on the sheet is still there.
    ui_page.get_by_label("Your answer").fill("Spanner")
    save.click()
    ui_page.wait_for_selector(".answer-sheet-value:text-is('Spanner')")

    sent = [body for method, url, body in calls if url == f"{path}/answer"]
    assert sent == [{"field_name": "q1", "value": "2"},
                    {"question": "Favourite tool?", "value": "Spanner"}]
    assert ui_page.get_by_label("Your answer").input_value() == ""
