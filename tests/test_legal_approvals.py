"""Legal-text approvals: store, endpoints and screen (#154, FR-032-060)."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import logging
import threading
from types import SimpleNamespace

import pytest
from flask import Flask

from answers.legal import LegalApprovals, TextChanged, text_hash
from core.events import EventBus
from db.database import Database
from db.errors import NotFound
from routes.legal import legal_bp
from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

TEXT = "I agree that Example Co may process my data."


@pytest.fixture
def bus():
    return EventBus()


@pytest.fixture
def legal(tmp_path, bus):
    path = tmp_path / "t.db"
    Database(path)
    return LegalApprovals(path, bus)


def test_hash_ignores_layout_but_not_wording_or_case():
    assert text_hash(" I  agree\n\tnow ") == text_hash("I agree now")
    assert text_hash("I\u00a0agree now") == text_hash("I agree now")
    assert text_hash("I agree now.") != text_hash("I agree now")
    assert text_hash("i agree now") != text_hash("I agree now")


def test_nothing_is_approved_until_the_owner_approves(legal):
    assert not legal.is_approved("Example Co", TEXT)
    record = legal.require("Example Co", TEXT)
    assert (record.status, record.approved_at, record.text) == ("pending", None, TEXT)
    assert not legal.is_approved("Example Co", TEXT)

    done = legal.approve(record.id, record.text_hash)
    assert done.status == "approved" and done.approved_at
    assert legal.is_approved("Example Co", TEXT)
    assert not legal.is_approved("Other Co", TEXT)


def test_each_text_is_queued_once_and_a_changed_text_again(legal, bus):
    first = legal.require("Example Co", TEXT)
    legal.approve(first.id, first.text_hash)
    bus.drain()
    assert legal.require("Example Co", TEXT).id == first.id
    assert bus.drain() == []

    changed = legal.require("Example Co", TEXT + "!")
    assert changed.id != first.id and changed.status == "pending"
    assert not legal.is_approved("Example Co", TEXT + "!")
    assert bus.drain() == [("legal_updated", {"pending": 1})]


def test_blank_text_is_never_approved(legal):
    record = legal.require("Example Co", "  ")
    legal.approve(record.id, record.text_hash)
    assert not legal.is_approved("Example Co", "  ")


def test_approve_needs_the_hash_that_was_shown(legal):
    record = legal.require("Example Co", TEXT)
    with pytest.raises(TextChanged):
        legal.approve(record.id, text_hash("something else"))
    assert legal.get(record.id).status == "pending"


def test_withdraw_and_approve_again(legal):
    record = legal.require("Example Co", TEXT)
    legal.approve(record.id, record.text_hash)
    gone = legal.withdraw(record.id)
    assert gone.status == "withdrawn" and gone.withdrawn_at and gone.approved_at
    assert not legal.is_approved("Example Co", TEXT)
    assert legal.require("Example Co", TEXT).status == "withdrawn"
    assert legal.withdraw(record.id) == gone

    again = legal.approve(record.id, record.text_hash)
    assert again.withdrawn_at is None and legal.is_approved("Example Co", TEXT)
    assert legal.approve(record.id, record.text_hash) == again


def test_list_get_delete_and_missing(legal, bus):
    one = legal.require("Example Co", TEXT)
    two = legal.require("Other Co", TEXT)
    legal.approve(one.id, one.text_hash)
    assert [a.id for a in legal.list_all()] == [one.id, two.id]
    assert [a.id for a in legal.list_all("pending")] == [two.id]
    for missing in (999, 0, 2**70):
        with pytest.raises(NotFound):
            legal.get(missing)
    bus.drain()
    assert legal.delete_all() == 2
    assert bus.drain() == [("legal_updated", {"pending": 0})]
    assert legal.delete_all() == 0 and bus.drain() == []


def test_concurrent_require_creates_one_record(legal):
    ids: list[int] = []

    def run():
        ids.extend(legal.require("Example Co", TEXT).id for _ in range(20))

    threads = [threading.Thread(target=run) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(ids) == 160 and len(set(ids)) == 1 and len(legal.list_all()) == 1


def test_logs_never_contain_the_text_or_employer(legal, caplog):
    with caplog.at_level(logging.DEBUG):
        record = legal.require("Example Co", TEXT)
        legal.approve(record.id, record.text_hash)
        legal.withdraw(record.id)
        legal.delete_all()
    assert "Legal text" in caplog.text
    assert "Example Co" not in caplog.text and "process my data" not in caplog.text


# -- endpoints ---------------------------------------------------------------

@pytest.fixture
def client(legal):
    app = Flask(__name__)
    app.register_blueprint(legal_bp)
    app.extensions["autoapply"] = SimpleNamespace(legal=legal)
    return app.test_client()


def test_api_list_approve_withdraw(client, legal):
    record = legal.require("Example Co", TEXT)
    listed = client.get("/api/legal").get_json()
    assert listed[0]["text"] == TEXT and listed[0]["status"] == "pending"
    assert client.get("/api/legal?status=approved").get_json() == []

    url = f"/api/legal/{record.id}/approve"
    ok = client.post(url, json={"text_hash": record.text_hash})
    assert ok.status_code == 200 and ok.get_json()["status"] == "approved"
    gone = client.post(f"/api/legal/{record.id}/withdraw")
    assert gone.get_json()["status"] == "withdrawn"


@pytest.mark.parametrize("method,path,body,status,code", [
    ("GET", "/api/legal?status=nope", None, 400, "invalid_filter"),
    ("POST", "/api/legal/1/approve", None, 400, "request_body_json"),
    ("POST", "/api/legal/1/approve", {}, 400, "missing_fields"),
    ("POST", "/api/legal/1/approve", {"text_hash": 5}, 400, "missing_fields"),
    ("POST", "/api/legal/1/approve", {"text_hash": "old"}, 409, "text_changed"),
    ("POST", "/api/legal/99/approve", {"text_hash": "x"}, 404, "not_found"),
    ("POST", "/api/legal/99/withdraw", None, 404, "not_found"),
])
def test_api_errors(client, legal, method, path, body, status, code):
    legal.require("Example Co", TEXT)
    res = client.open(path, method=method, json=body)
    assert (res.status_code, res.get_json()["code"]) == (status, code)
    assert legal.list_all()[0].status == "pending"


def test_api_has_no_bulk_approval(client):
    for path in ("/api/legal/approve", "/api/legal/approve-all"):
        assert client.post(path, json={}).status_code in (404, 405)


# -- screen ------------------------------------------------------------------

LONG = "First paragraph <b>not markup</b>.\n\n" + "More words here. " * 400 + "THE END."


def _record(number, status="pending", text=None, employer=None):
    return {
        "id": number, "employer": employer or f"Employer {number}", "status": status,
        "text": text or f"Legal text number {number}.", "text_hash": f"hash{number}",
        "first_seen_at": "2026-01-02T03:04:05Z",
        "approved_at": "2026-01-03T03:04:05Z" if status != "pending" else None,
        "withdrawn_at": "2026-01-04T03:04:05Z" if status == "withdrawn" else None,
    }


def _screen(page, records, locale="en"):
    def decide(number, status):
        def answer(_body):
            next(r for r in records if r["id"] == number).update(
                _record(number, status, records_text[number]))
            return {}
        return answer

    records_text = {r["id"]: r["text"] for r in records}
    api = {"GET /api/legal": lambda _b: records}
    for number in records_text:
        api[f"POST /api/legal/{number}/approve"] = decide(number, "approved")
        api[f"POST /api/legal/{number}/withdraw"] = decide(number, "withdrawn")
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "needs-answer")
    page.wait_for_selector("#legal-approvals-root h3")
    return calls, api


def _posts(calls):
    return [c for c in calls if c[0] == "POST" and c[1].startswith("/api/legal")]


def test_screen_shows_one_full_text_at_a_time(ui_page):
    calls, _ = _screen(ui_page, [_record(1, text=LONG), _record(2)])
    root = ui_page.locator("#legal-approvals-root")
    assert root.locator(".legal-text").count() == 1
    assert root.locator(".legal-text").inner_text() == LONG
    assert root.locator(".legal-text b").count() == 0
    clipped = root.locator(".legal-text").evaluate(
        "e => e.scrollHeight > e.clientHeight + 1 && getComputedStyle(e).overflowY !== 'visible'")
    assert not clipped
    assert root.locator(".legal-approve").count() == 1
    assert "approve all" not in root.inner_text().lower()
    assert "Text 1 of 2" in root.inner_text()

    root.locator(".legal-next").click()
    assert root.locator(".legal-text").inner_text() == "Legal text number 2."
    assert not _posts(calls)


def test_screen_approves_one_text_and_does_not_focus_the_next_button(ui_page):
    calls, _ = _screen(ui_page, [_record(1), _record(2)])
    ui_page.locator(".legal-approve").focus()
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_selector("#legal-approvals-root .legal-decided")
    assert _posts(calls) == [("POST", "/api/legal/1/approve", {"text_hash": "hash1"})]
    assert ui_page.evaluate("document.activeElement.id") == "legal-review-heading"
    ui_page.keyboard.press("Enter")  # must not approve the text that moved in
    assert len(_posts(calls)) == 1
    assert ui_page.locator("#screen-needs-answer-status").inner_text() == "Text approved."


def test_screen_double_click_approves_only_one(ui_page):
    calls, _ = _screen(ui_page, [_record(1), _record(2), _record(3)])
    ui_page.locator(".legal-approve").dblclick()
    ui_page.wait_for_selector("#legal-approvals-root .legal-decided")
    assert len(_posts(calls)) == 1


def test_screen_withdraws_and_reviews_again_with_full_text(ui_page):
    calls, _ = _screen(ui_page, [_record(1, "approved", text=LONG)])
    root = ui_page.locator("#legal-approvals-root")
    assert root.locator(".legal-approve").count() == 0
    root.locator("summary").click()
    root.locator(".legal-withdraw").click()
    ui_page.wait_for_selector(".legal-review-again", state="attached")
    assert _posts(calls)[-1][1] == "/api/legal/1/withdraw"

    if not root.locator(".legal-review-again").is_visible():
        root.locator("summary").click()
    root.locator(".legal-review-again").click()
    assert root.locator(".legal-review .legal-text").inner_text() == LONG
    root.locator(".legal-approve").click()
    ui_page.wait_for_selector(".legal-withdraw", state="attached")
    assert _posts(calls)[-1] == ("POST", "/api/legal/1/approve", {"text_hash": "hash1"})


def test_screen_reports_a_changed_text_and_refreshes_on_events(ui_page):
    records = [_record(1)]
    _, api = _screen(ui_page, records)
    api["POST /api/legal/1/approve"] = (409, {"error": "Changed.", "code": "text_changed"})
    ui_page.locator(".legal-approve").click()
    ui_page.wait_for_function(
        "document.getElementById('screen-needs-answer-status').textContent === 'Changed.'")

    records.append(_record(2))
    ui_page.locator(".legal-approve").focus()
    emit(ui_page, "legal_updated", {"pending": 2})
    ui_page.wait_for_selector(".legal-next")
    assert "Legal text number 1." in ui_page.locator(".legal-text").inner_text()
    assert ui_page.evaluate("document.activeElement.classList.contains('legal-approve')")


def test_screen_in_spanish(ui_page):
    _screen(ui_page, [], locale="es")
    text = ui_page.locator("#legal-approvals-root").inner_text()
    assert "Textos legales" in text and "legal." not in text


def test_screen_text_swapped_from_elsewhere_does_not_keep_the_button_focused(ui_page):
    records = [_record(1), _record(2)]
    _screen(ui_page, records)
    ui_page.locator(".legal-approve").focus()
    records[0] = _record(1, "approved")  # approved in another window
    emit(ui_page, "legal_updated", {"pending": 1})
    ui_page.wait_for_selector("#legal-approvals-root .legal-decided")
    assert ui_page.evaluate("document.activeElement.id") == "legal-review-heading"
