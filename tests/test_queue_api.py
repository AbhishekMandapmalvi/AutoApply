"""Queue endpoints (#160): SAD 6.2 field names and errors, events and polling."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from flask import Flask

from answers.resume_file import ResumeError
from applyflow.models import PageSignal
from routes.queue import queue_bp
from tests.test_queue_service import build
from tests.test_scaffold import run_isolated

ITEM_KEYS = {
    "id", "posting_id", "company_id", "company", "title", "platform", "apply_url",
    "app_can_fill", "helper_can_fill", "employer_hosted", "own_browser_suggested",
    "state", "reason_code", "reason", "unfilled", "human_check", "submitted_by",
    "application_id", "attempts", "created_at", "updated_at",
    "hold", "limit_override", "limit_statement", "fit", "referral",
}


@pytest.fixture
def svc(tmp_path):
    service = build(tmp_path)
    service.refresh()
    service.bus.drain()
    return service


@pytest.fixture
def client(svc):
    app = Flask(__name__)
    app.register_blueprint(queue_bp)
    app.extensions["autoapply"] = SimpleNamespace(
        queue=svc, queue_store=svc.store, ranking=SimpleNamespace(fits=dict),
        referrals=SimpleNamespace(notes=dict))
    return app.test_client()


def error(response):
    body = response.get_json()
    assert set(body) == {"error", "code"} and not body["error"].startswith("common.")
    return response.status_code, body["code"]


def test_list_filters_pages_and_counts(client):
    body = client.get("/api/queue").get_json()
    assert set(body) == {"items", "total", "counts", "active_id"}
    assert set(body["items"][0]) == ITEM_KEYS
    assert body["total"] == 3 and body["active_id"] is None
    assert body["counts"]["prepared"] == 3 and body["counts"]["applied"] == 0
    page = client.get("/api/queue?limit=1&offset=1").get_json()
    assert [i["id"] for i in page["items"]] == [2] and page["total"] == 3
    empty = client.get("/api/queue?state=failed&state=ready").get_json()
    assert empty["items"] == [] and empty["total"] == 0
    assert error(client.get("/api/queue?state=nope")) == (400, "invalid_filter")


def test_refresh(client, svc):
    svc.postings.add(9)
    svc.coverage_store.rows[9] = svc.coverage_store.rows[1]
    assert client.post("/api/queue/refresh").get_json() == {"added": 1}


def test_whole_flow_is_visible_by_socket_events_and_polling(client, svc):
    response = client.post("/api/queue/open-next")
    assert response.status_code == 202
    assert response.get_json()["state"] == "preparing"
    assert client.get("/api/queue").get_json()["active_id"] == 1
    svc.run_once()
    assert client.get("/api/queue?state=ready").get_json()["total"] == 1
    assert client.post("/api/queue/1/submitted").get_json()["submitted_by"] == "owner"
    svc.detector.signal, svc.detector.text = PageSignal.CONFIRMED, "Thank you"
    svc.run_once()

    events = svc.bus.drain()
    assert {name for name, _ in events} == {"queue_updated"}
    assert all(set(p) == {"id", "state", "reason_code"} for _, p in events)
    states = [p["state"] for _, p in events if p["id"] == 1]
    assert states == ["preparing", "ready", "submitted", "applied"]

    counts = client.get("/api/queue").get_json()["counts"]
    assert counts["applied"] == 1
    assert client.get("/api/queue/1/evidence").get_json() == {"items": [{
        "id": 1, "kind": "confirmation", "confirmation_text": "Thank you",
        "url": "https://example.test/done", "note": None,
        "captured_at": "2026-01-01T00:00:00Z", "has_screenshot": True,
    }]}


def test_item_actions_and_reason_text(client, svc):
    assert client.post("/api/queue/1/open", json={"auto_advance": False}).status_code == 202
    svc.run_once()
    assert client.post("/api/queue/1/release").get_json()["state"] == "prepared"
    assert client.post("/api/queue/1/dismiss").get_json()["state"] == "dismissed"
    assert client.post("/api/queue/1/retry").get_json()["state"] == "prepared"
    client.post("/api/queue/2/open", json={})
    svc.run_once()
    body = client.post("/api/queue/2/outcome",
                       json={"outcome": "failed", "note": "closed"}).get_json()
    assert body["state"] == "failed" and body["reason"] is None
    svc.guard.refused = {"https://boards.test/job3", "https://example.test/3"}
    client.post("/api/queue/3/open")
    svc.run_once()
    item = client.get("/api/queue?state=failed").get_json()["items"][1]
    assert item["reason_code"] == "disallowed_by_rules"
    assert item["reason"] and not item["reason"].startswith("common.")


@pytest.mark.parametrize("action", ["open", "release", "submitted", "retry", "dismiss"])
def test_unknown_item(client, action):
    assert error(client.post(f"/api/queue/99/{action}")) == (404, "not_found")


def test_unknown_item_reads(client):
    assert error(client.get("/api/queue/99/evidence")) == (404, "not_found")
    assert error(client.post("/api/queue/99/outcome",
                             json={"outcome": "applied"})) == (404, "not_found")


def test_conflicts(client, svc):
    assert error(client.post("/api/queue/1/release")) == (409, "invalid_transition")
    client.post("/api/queue/open-next")
    assert error(client.post("/api/queue/open-next")) == (409, "queue_busy")
    svc.run_once()
    assert error(client.post("/api/queue/2/open")) == (409, "item_awaiting_owner")
    client.post("/api/queue/1/outcome", json={"outcome": "unknown"})
    svc.resume.fail = ResumeError()
    assert error(client.post("/api/queue/2/open")) == (409, "resume_invalid")
    for item_id in (2, 3):
        client.post(f"/api/queue/{item_id}/dismiss")
    assert error(client.post("/api/queue/open-next")) == (409, "queue_empty")


@pytest.mark.parametrize("path, kwargs, code", [
    ("open-next", {"data": "x", "content_type": "application/json"}, "request_body_json"),
    ("open-next", {"json": {"auto_advance": "yes"}}, "invalid_value"),
    ("1/open", {"json": [1]}, "request_body_json"),
    ("1/outcome", {}, "request_body_json"),
    ("1/outcome", {"json": {"outcome": "submitted"}}, "invalid_outcome"),
    ("1/outcome", {"json": {"outcome": "failed", "note": 5}}, "invalid_value"),
    ("1/outcome", {"json": {"outcome": "failed", "note": "x" * 10001}}, "invalid_value"),
    ("approve-all", {}, "confirm_required"),
    ("approve-all", {"json": {"confirm": "true"}}, "confirm_required"),
])
def test_bad_input_changes_nothing(client, svc, path, kwargs, code):
    assert error(client.post(f"/api/queue/{path}", **kwargs)) == (400, code)
    assert svc.store.counts()["prepared"] == 3


def test_approval_endpoints(client):
    same = {"unattended": [], "one_click": [1, 2, 3]}
    assert client.get("/api/queue/approval-preview").get_json() == same
    response = client.post("/api/queue/approve-all", json={"confirm": True})
    assert response.status_code == 202 and response.get_json() == same


def test_screenshot_is_served_only_from_the_data_directory(client, svc, tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    (data_dir / "evidence" / "1").mkdir(parents=True)
    (tmp_path / "outside.png").write_bytes(b"secret")
    monkeypatch.setattr("config.settings.get_data_dir", lambda: data_dir)
    client.post("/api/queue/1/open")
    svc.run_once()
    svc.detector.signal = PageSignal.CONFIRMED
    svc.run_once()
    url = "/api/queue/1/evidence/1/screenshot"
    assert error(client.get(url)) == (404, "not_found")          # file missing
    (data_dir / "evidence" / "1" / "shot.png").write_bytes(b"\x89PNG")
    response = client.get(url)
    assert (response.status_code, response.mimetype) == (200, "image/png")
    assert response.data == b"\x89PNG"
    response.close()
    assert error(client.get("/api/queue/2/evidence/1/screenshot")) == (404, "not_found")
    assert error(client.get("/api/queue/1/evidence/9/screenshot")) == (404, "not_found")
    for bad in (str(tmp_path / "outside.png"), "../outside.png", None):
        svc.evidence.rows[1] = replace(svc.evidence.rows[1], screenshot_path=bad)
        assert error(client.get(url)) == (404, "not_found")


def test_the_app_requires_a_token_and_limits_the_rate(tmp_path):
    result = run_isolated("""
        import app
        client = app.app.test_client()
        assert client.get("/api/queue").status_code == 401
        assert client.post("/api/queue/1/open").status_code == 401
        headers = {"Authorization": "Bearer " + app.app_state.api_token}
        codes = [client.post("/api/queue/refresh", headers=headers).status_code
                 for _ in range(40)]
        assert 429 in codes, codes
        app.graceful_shutdown()
    """, tmp_path)
    assert result.returncode == 0, result.stderr[-3000:]


def test_the_browser_window_can_be_shown_and_hidden(client):
    asked = []
    client.application.extensions["autoapply"].browser = SimpleNamespace(
        live=SimpleNamespace(show_window=asked.append))
    assert client.post("/api/queue/window", json={"shown": True}).get_json() == {"shown": True}
    assert client.post("/api/queue/window", json={"shown": False}).status_code == 200
    assert error(client.post("/api/queue/window", json={"shown": "yes"})) == (400, "invalid_value")
    assert error(client.post("/api/queue/window")) == (400, "invalid_value")
    assert asked == [True, False]


def test_input_is_wanted_only_between_filling_and_the_result(svc):
    assert not svc.awaits_owner()
    svc.open_next(auto_advance=False)
    assert not svc.awaits_owner()
    svc.run_once()
    assert svc.awaits_owner()
    svc.detector.signal, svc.detector.text = PageSignal.CONFIRMED, "Thank you"
    svc.run_once()
    assert svc.store.get(1).state == "applied" and not svc.awaits_owner()
