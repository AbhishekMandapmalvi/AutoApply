# ruff: noqa: F401, F811  (imported fixtures are used as parameters)
"""Ready queue screen (#161): a fake queue API behind the UI harness."""

from __future__ import annotations

import re

import pytest

from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02"
    "0000000b4944415478da63fcff1f0003030200efa1e9e00000000049454e44ae426082"
)


def make_item(item_id: int, state: str = "prepared", **extra) -> dict:
    return {
        "id": item_id, "posting_id": item_id, "company_id": 1, "company": f"Company {item_id}",
        "title": f"Role {item_id}", "platform": "greenhouse",
        "apply_url": f"https://jobs.example.test/{item_id}", "state": state,
        "app_can_fill": True, "employer_hosted": False,
        "reason_code": None, "reason": None, "unfilled": [], "human_check": None,
        "submitted_by": None, "application_id": None, "attempts": 0,
        "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z", **extra,
    }


class FakeQueue:
    """Just enough of /api/queue: states in memory, answers in SAD shapes."""

    def __init__(self, *items: dict) -> None:
        self.items = {item["id"]: item for item in items}
        self.api: dict[str, object] = {
            "GET /api/apply-method": {"method": "app_browser", "explained": True}}
        states = ("preparing", "ready", "submitted", "prepared", "failed", "unknown")
        query = "&".join(f"state={s}" for s in states)
        self.api[f"GET /api/queue?{query}&limit=200"] = lambda _: self.listing(states)
        self.api["GET /api/queue"] = lambda _: self.listing(("applied",))
        self.api["POST /api/queue/open-next"] = lambda _: self.open_next()
        self.api["POST /api/queue/refresh"] = {"added": 2}
        for item_id in self.items:
            base = f"POST /api/queue/{item_id}"
            self.api[f"{base}/open"] = lambda _, i=item_id: self.set(i, "ready")
            self.api[f"{base}/submitted"] = lambda _, i=item_id: self.set(i, "submitted")
            self.api[f"{base}/release"] = lambda _, i=item_id: self.set(i, "prepared")
            self.api[f"{base}/retry"] = lambda _, i=item_id: self.set(i, "prepared")
            self.api[f"{base}/dismiss"] = lambda _, i=item_id: self.set(i, "dismissed")
            self.api[f"{base}/outcome"] = lambda body, i=item_id: self.set(i, body["outcome"])

    def listing(self, states) -> dict:
        items = [i for i in self.items.values() if i["state"] in states]
        counts: dict[str, int] = {}
        for item in self.items.values():
            counts[item["state"]] = counts.get(item["state"], 0) + 1
        return {"items": items, "total": len(items), "counts": counts, "active_id": None}

    def set(self, item_id: int, state: str) -> dict:
        self.items[item_id]["state"] = state
        return self.items[item_id]

    def open_next(self) -> dict:
        item = next(i for i in self.items.values() if i["state"] == "prepared")
        return self.set(item["id"], "ready")


def open_queue(page, queue: FakeQueue, **options):
    calls = open_ui(page, queue.api, **options)
    show_screen(page, "queue")
    page.wait_for_selector("#ready-queue-root .ready-queue-item, .ready-queue-empty:visible")
    return calls


def row(page, item_id: int):
    return page.locator(f'#ready-queue-root .ready-queue-item[data-id="{item_id}"]')


def in_state(page, item_id: int, state: str) -> None:
    page.wait_for_selector(f'.ready-queue-item[data-id="{item_id}"][data-state="{state}"]')


def action(page, item_id: int, name: str):
    return row(page, item_id).locator(f'[data-action="{name}"]')


def tab_to(page, selector: str) -> None:
    for _ in range(40):
        if page.evaluate("s => document.activeElement.matches(s)", selector):
            return
        page.keyboard.press("Tab")
    pytest.fail(f"Tab never reached {selector}")


def status(page) -> str:
    return page.inner_text("#screen-queue-status")


def test_whole_flow_from_the_keyboard(ui_page):
    queue = FakeQueue(make_item(1), make_item(2), make_item(3, "failed"))
    calls = open_queue(ui_page, queue)

    ui_page.focus('#navbar a[data-screen="queue"]')
    tab_to(ui_page, '[data-action="open-next"]')
    ui_page.keyboard.press("Enter")
    in_state(ui_page, 1, "ready")
    assert ("POST", "/api/queue/open-next", {"auto_advance": True}) in calls

    tab_to(ui_page, '[data-id="1"] [data-action="submitted"]')
    ui_page.keyboard.press("Space")
    in_state(ui_page, 1, "submitted")
    # The button is gone: focus stays on the same application.
    assert ui_page.evaluate("document.activeElement.dataset.id") == "1"

    # The app sees the confirmation and moves on to the next application.
    queue.set(1, "applied")
    queue.set(2, "ready")
    emit(ui_page, "queue_updated", {"id": 1, "state": "applied", "reason_code": None})
    in_state(ui_page, 1, "applied")
    in_state(ui_page, 2, "ready")
    assert ui_page.locator('[data-section="applied"] [data-id="1"]').count() == 1
    assert ui_page.locator('[data-section="current"] [data-id="2"]').count() == 1
    assert "Applied: Role 1 at Company 1." in status(ui_page)

    tab_to(ui_page, '[data-id="3"] [data-action="retry"]')
    ui_page.keyboard.press("Enter")
    in_state(ui_page, 3, "prepared")
    assert ("POST", "/api/queue/3/retry", None) in calls


def test_updates_by_polling(ui_page):
    ui_page.clock.install()
    queue = FakeQueue(make_item(1, "submitted"))
    open_queue(ui_page, queue)
    queue.set(1, "applied")
    ui_page.clock.run_for(11_000)
    in_state(ui_page, 1, "applied")


def test_focus_survives_a_refresh(ui_page):
    queue = FakeQueue(make_item(1), make_item(2))
    open_queue(ui_page, queue)
    action(ui_page, 2, "dismiss").focus()
    queue.items[2]["reason"] = "Changed on the server"
    queue.set(1, "ready")
    emit(ui_page, "queue_updated", {"id": 1, "state": "ready", "reason_code": None})
    in_state(ui_page, 1, "ready")
    ui_page.wait_for_selector('[data-id="2"] .ready-queue-reason')
    assert ui_page.evaluate(
        "[document.activeElement.closest('li').dataset.id, document.activeElement.dataset.action]"
    ) == ["2", "dismiss"]


def test_retry_of_unknown_and_applied_ask_first(ui_page):
    queue = FakeQueue(make_item(1, "unknown"))
    calls = open_queue(ui_page, queue)
    messages = []

    def refuse(dialog):
        messages.append(dialog.message)
        dialog.dismiss()

    ui_page.on("dialog", refuse)
    for name in ("retry", "applied", "dismiss"):
        action(ui_page, 1, name).click()
    assert len(messages) == 3
    assert "twice" in messages[0]
    assert not [c for c in calls if c[0] == "POST" and c[1].startswith("/api/queue")]

    ui_page.remove_listener("dialog", refuse)
    ui_page.on("dialog", lambda d: d.accept())
    action(ui_page, 1, "applied").click()
    in_state(ui_page, 1, "applied")
    assert ("POST", "/api/queue/1/outcome", {"outcome": "applied"}) in calls


def test_open_release_and_auto_advance_off(ui_page):
    queue = FakeQueue(make_item(1))
    calls = open_queue(ui_page, queue)
    ui_page.uncheck("#ready-queue-auto")
    action(ui_page, 1, "open").click()
    in_state(ui_page, 1, "ready")
    assert ("POST", "/api/queue/1/open", {"auto_advance": False}) in calls
    action(ui_page, 1, "release").click()
    in_state(ui_page, 1, "prepared")
    ui_page.click('[data-action="refresh"]')
    ui_page.wait_for_function(
        "document.getElementById('screen-queue-status').textContent.includes('added: 2')"
    )


def test_server_error_is_shown_and_announced(ui_page):
    queue = FakeQueue(make_item(1))
    queue.api["POST /api/queue/open-next"] = (
        409, {"error": "Choose a default resume first.", "code": "resume_not_set"})
    open_queue(ui_page, queue)
    ui_page.click('[data-action="open-next"]')
    ui_page.wait_for_selector(".ready-queue-error:visible")
    assert ui_page.inner_text(".ready-queue-error") == "Choose a default resume first."
    assert status(ui_page) == "Choose a default resume first."


def test_reasons_unfilled_fields_and_untrusted_text(ui_page):
    queue = FakeQueue(make_item(
        1, "ready", title="<img src=x onerror=alert(1)>", apply_url="javascript:alert(1)",
        reason="Some required fields still need you.", human_check="captcha",
        unfilled=[{"field_name": "q1", "label": "Notice period"}],
    ))
    open_queue(ui_page, queue)
    text = row(ui_page, 1).inner_text()
    for expected in ("<img src=x", "Notice period", "captcha", "still need you"):
        assert expected in text
    assert row(ui_page, 1).locator("img, a").count() == 0
    assert ui_page.locator("#approve-all-btn").count() == 0


def test_proof_with_screenshot(ui_page):
    queue = FakeQueue(make_item(1, "applied"))
    queue.api["GET /api/queue/1/evidence"] = {"items": [{
        "id": 7, "kind": "confirmation", "confirmation_text": "Thank you for applying",
        "url": "https://jobs.example.test/done", "note": None,
        "captured_at": "2026-01-01T00:00:00Z", "has_screenshot": True,
    }]}
    queue.api["GET /api/queue/1/evidence/7/screenshot"] = PNG
    open_queue(ui_page, queue)
    proof = action(ui_page, 1, "evidence")
    proof.click()
    ui_page.click('[data-action="screenshot"]')
    ui_page.wait_for_selector("img.ready-queue-screenshot")
    assert ui_page.get_attribute("img.ready-queue-screenshot", "src").startswith("blob:")
    assert "Thank you for applying" in row(ui_page, 1).inner_text()
    assert proof.get_attribute("aria-expanded") == "true"
    proof.click()
    assert ui_page.locator(".ready-queue-evidence").count() == 0


def test_empty_queue_in_spanish(ui_page):
    open_queue(ui_page, FakeQueue(), locale="es")
    assert ui_page.inner_text(".ready-queue-empty") .startswith("Todavía no hay nada listo")
    assert ui_page.inner_text('[data-action="open-next"]') == "Abrir la siguiente"


def test_every_control_is_labelled_and_translated(ui_page):
    states = ("prepared", "preparing", "ready", "submitted", "failed", "unknown", "applied")
    queue = FakeQueue(*(make_item(n, s) for n, s in enumerate(states, 1)))
    open_queue(ui_page, queue)
    in_state(ui_page, 7, "applied")
    text = ui_page.inner_text("#ready-queue-root")
    assert not re.search(r"ready-queue\.|common\.", text)
    for button in ui_page.locator("#ready-queue-root button").all():
        assert button.inner_text().strip()
    for name in ("current", "prepared", "attention", "applied"):
        assert ui_page.get_attribute(f'[data-section="{name}"]', "aria-labelledby")
