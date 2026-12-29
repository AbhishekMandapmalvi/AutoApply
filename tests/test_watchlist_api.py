"""Watchlist endpoints (#135) on a temporary database, with fake resolver and monitor."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from core.events import EventBus
from db.database import Database
from db.watchlist_store import WatchlistStore
from monitor.models import Platform, Resolution
from monitor.resolver import InvalidTarget
from routes.watchlist import watchlist_bp
from tests.test_scaffold import run_isolated

FIELDS = {
    "id", "name", "careers_url", "platform", "board_id", "status", "reason_code", "reason",
    "needs_sign_in", "enabled", "unattended_submit", "limit_count", "limit_days", "last_polled_at", "last_poll_ok",
    "last_error_code", "created_at", "updated_at",
    "found_by", "retry_at", "board_unconfirmed", "board_url",
}


class FakeResolver:
    @staticmethod
    def validate(value):
        if "private" in value or not value.startswith("http"):
            raise InvalidTarget(value)
        return value


class FakeMonitor:
    def __init__(self):
        self.wakes = 0

    def wake(self):
        self.wakes += 1


@pytest.fixture()
def services(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    return SimpleNamespace(watchlist=WatchlistStore(path), bus=EventBus(),
                           resolver=FakeResolver(), monitor=FakeMonitor())


@pytest.fixture()
def client(services):
    app = Flask(__name__)
    app.register_blueprint(watchlist_bp)
    app.extensions["autoapply"] = services
    return app.test_client()


def add(client, **body):
    return client.post("/api/watchlist", json=body)


def test_add_returns_company_and_publishes(client, services):
    res = add(client, name="Acme", careers_url="https://example.com/jobs")
    body = res.get_json()
    assert res.status_code == 201
    assert set(body) == FIELDS
    assert (body["status"], body["unattended_submit"], body["reason"]) == (
        "resolving", False, None)
    assert services.bus.drain() == [
        ("watchlist_updated", {"company_id": body["id"], "status": "resolving"})]


def test_add_by_address_uses_host_as_name(client):
    body = add(client, careers_url="https://careers.example.com/x").get_json()
    assert body["name"] == "careers.example.com"


@pytest.mark.parametrize(("body", "code"), [
    ({}, "name_or_url_required"),
    ({"name": "  ", "careers_url": ""}, "name_or_url_required"),
    ({"careers_url": "ftp://example.com"}, "invalid_url"),
    ({"careers_url": "http://private.example"}, "invalid_url"),
    ({"careers_url": 3}, "invalid_url"),
    ({"name": 3}, "invalid_value"),
    ({"name": "x" * 201}, "invalid_value"),
    ({"name": "A", "unattended_submit": "yes"}, "invalid_value"),
])
def test_add_validation(client, body, code):
    res = client.post("/api/watchlist", json=body)
    assert res.status_code == 400
    assert res.get_json()["code"] == code
    assert res.get_json()["error"] and not res.get_json()["error"].startswith("common.")


@pytest.mark.parametrize("method", ["post", "patch"])
def test_body_must_be_a_json_object(client, method):
    url = "/api/watchlist" if method == "post" else "/api/watchlist/1"
    res = getattr(client, method)(url, data="[1]", content_type="application/json")
    assert (res.status_code, res.get_json()["code"]) == (400, "request_body_json")


def test_duplicate_is_rejected(client):
    add(client, name="Acme")
    res = add(client, name="acme")
    assert (res.status_code, res.get_json()["code"]) == (409, "duplicate_company")


def test_list_is_a_plain_list_of_every_company(client):
    for name in ("b", "a", "c"):
        add(client, name=name)
    body = client.get("/api/watchlist").get_json()
    assert [c["name"] for c in body] == ["a", "b", "c"]


def test_reason_is_translated(client, services):
    company = services.watchlist.add("Acme")
    services.watchlist.apply_resolution(company.id, Resolution(
        Platform.WORKDAY, "x/y", "not_yet_supported", True, "workday_from_m6"))
    item = client.get("/api/watchlist").get_json()[0]
    assert item["platform"] == "workday"
    assert item["reason"] and not item["reason"].startswith("common.")


def test_patch(client, services):
    company_id = add(client, name="Acme").get_json()["id"]
    services.watchlist.apply_resolution(
        company_id, Resolution(Platform.ASHBY, "acme", "supported"))
    services.bus.drain()
    res = client.patch(f"/api/watchlist/{company_id}", json={"unattended_submit": True})
    assert res.status_code == 200
    assert (res.get_json()["unattended_submit"], res.get_json()["status"]) == (True, "supported")
    assert services.monitor.wakes == 1
    assert services.bus.drain()[0][0] == "watchlist_updated"
    body = client.patch(f"/api/watchlist/{company_id}",
                        json={"careers_url": "https://example.com/new"}).get_json()
    assert body["status"] == "resolving"


@pytest.mark.parametrize(("body", "status", "code"), [
    ({"name": " "}, 400, "name_or_url_required"),
    ({"name": 1}, 400, "invalid_value"),
    ({"enabled": "no"}, 400, "invalid_value"),
    ({"careers_url": "gopher://x"}, 400, "invalid_url"),
    ({"name": "other"}, 409, "duplicate_company"),
])
def test_patch_errors(client, body, status, code):
    company_id = add(client, name="Acme").get_json()["id"]
    add(client, name="Other")
    res = client.patch(f"/api/watchlist/{company_id}", json=body)
    assert (res.status_code, res.get_json()["code"]) == (status, code)


def test_unknown_ids(client):
    for res in (client.patch("/api/watchlist/9", json={"enabled": False}),
                client.delete("/api/watchlist/9")):
        assert (res.status_code, res.get_json()["code"]) == (404, "not_found")


def test_delete(client, services):
    company_id = add(client, name="Acme").get_json()["id"]
    res = client.delete(f"/api/watchlist/{company_id}")
    assert (res.status_code, res.get_json()) == (200, {"success": True})
    assert services.watchlist.list_all() == []


def test_load_starting(client, services):
    res = client.post("/api/watchlist/load-starting")
    assert (res.status_code, res.get_json()) == (200, {"added": 11, "skipped": 0})
    assert len(services.bus.drain()) == 11
    assert services.monitor.wakes == 1
    again = client.post("/api/watchlist/load-starting").get_json()
    assert again == {"added": 0, "skipped": 11}
    assert services.bus.drain() == []


def test_load_starting_reports_a_bad_file(client, services, monkeypatch):
    def broken():
        raise ValueError("bad")

    monkeypatch.setattr(services.watchlist, "load_starting_file", broken)
    res = client.post("/api/watchlist/load-starting")
    assert (res.status_code, res.get_json()["code"]) == (500, "starting_file_invalid")


def test_monitor_not_built_does_not_fail_the_request(client, services):
    def not_built():
        raise NotImplementedError

    services.monitor.wake = not_built
    assert client.post("/api/watchlist/load-starting").status_code == 200


def test_real_app_requires_a_token(tmp_path):
    result = run_isolated("""
        import os
        os.environ.pop("AUTOAPPLY_DEV", None)
        import app
        client = app.app.test_client()
        for method, path in (("GET", "/api/watchlist"), ("POST", "/api/watchlist"),
                             ("PATCH", "/api/watchlist/1"), ("DELETE", "/api/watchlist/1"),
                             ("POST", "/api/watchlist/load-starting")):
            res = client.open(path, method=method)
            assert res.status_code == 401, (method, path, res.status_code)
        app.graceful_shutdown()
    """, tmp_path)
    assert result.returncode == 0, result.stderr[-3000:]
