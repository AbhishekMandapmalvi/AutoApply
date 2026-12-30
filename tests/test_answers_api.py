"""Stored-information endpoints (SAD 6.2). All data here is made up."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from flask import Flask

from answers.models import ImportReport, LegalApproval
from core.events import EventBus
from db.answers_store import AnswersStore
from db.connection import connect
from db.database import Database
from db.postings_search import JobFilter
from db.postings_store import PostingsStore
from routes.answers import answers_bp

SECRET = "zz-sensitive-marker"
BODY = {"kind": "standing", "question": "Favourite colour?", "value": "green",
        "value_type": "text", "category": "general"}


class FakeLegal:
    def __init__(self):
        self.items = [LegalApproval(1, "Acme", "hash", "I agree", "pending",
                                    "2030-01-01T00:00:00Z", None, None)]

    def list_all(self, status=None):
        return list(self.items)

    def delete_all(self):
        count, self.items = len(self.items), []
        return count


class FakeImporter:
    error: Exception | None = None

    def run(self):
        if self.error:
            raise self.error
        return ImportReport(("Email",), (("Portal token", "secret"),))


@pytest.fixture
def svc(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    return SimpleNamespace(answers=AnswersStore(path), legal=FakeLegal(),
                           importer=FakeImporter(), bus=EventBus(), import_profile=lambda: None)


@pytest.fixture
def client(svc):
    app = Flask(__name__)
    app.register_blueprint(answers_bp)
    app.extensions["autoapply"] = svc
    return app.test_client()


def add(client, **changes):
    return client.post("/api/answers", json={**BODY, **changes})


def test_standard_questions_name_the_owner_s_countries(client, svc):
    svc.postings = PostingsStore(svc.answers.db_path)
    found = client.get("/api/answers/standard").get_json()
    assert found["home"] is None
    assert not [q for q in found["questions"] if q["country"]]

    add(client, key="profile.country", question="Country", value="United States")
    add(client, key="shared.work_authorization.FR", question="France?", value="No",
        value_type="choice", category="eligibility")
    svc.postings.save_filter(JobFilter(
        countries=frozenset({"US", "IN", "unstated"}), cities=frozenset({"DE//Berlin"})))
    found = client.get("/api/answers/standard").get_json()
    assert found["home"] == "US"
    assert [q["country"] for q in found["questions"] if q["country"]] == [
        "US", "US", "DE", "DE", "IN", "IN", "FR", "FR"]
    education = next(q for q in found["core"] if q["key"] == "shared.education_level")
    assert "Master's degree" in education["options"]


def test_facts_come_first_and_what_follows_from_them_is_shown(client, svc):
    svc.postings = PostingsStore(svc.answers.db_path)
    add(client, key="profile.country", question="Country", value="United States")
    first = client.get("/api/answers/standard").get_json()
    core = [q["key"] for q in first["core"]]
    assert core[:3] == ["core.citizenship", "core.us_status", "core.companies"]
    assert len(core) == 9 and first["per_company"] == []
    listed = {q["key"]: q["derived"] for q in first["questions"]}
    assert not set(core) & set(listed) and not any(listed.values())

    for question in first["core"][:3]:
        value = {"core.citizenship": ["India"], "core.us_status": "H-1B",
                 "core.companies": ["Example Co"]}[question["key"]]
        res = add(client, **{k: question[k] for k in ("key", "question", "value_type", "category")},
                  value=value)
        assert res.status_code == 201
    found = client.get("/api/answers/standard").get_json()
    listed = {q["key"]: q["derived"] for q in found["questions"]}
    assert listed["shared.requires_sponsorship.US"] == "Yes"
    assert listed["shared.us_person"] == "No"
    assert listed["shared.current_company"] == "Example Co"
    assert found["per_company"] == ["shared.worked_before"]


def test_only_a_profile_answer_updates_the_saved_profile(client, svc):
    calls = []
    svc.import_profile = lambda: calls.append(1)
    assert add(client, **BODY).status_code == 201
    assert calls == []
    added = add(client, kind="profile", key="profile.city", question="City", value="A")
    assert added.status_code == 201 and len(calls) == 1
    client.patch(f"/api/answers/{added.get_json()['id']}", json={"value": "B"})
    assert len(calls) == 2


def test_create_read_update_delete(client, svc):
    res = add(client, company="Acme", source="import")
    assert res.status_code == 201
    created = res.get_json()
    assert set(created) == {"id", "kind", "key", "question", "value", "value_type",
                            "category", "company", "sensitive", "source", "aliases",
                            "created_at", "updated_at"}
    assert created["source"] == "manual" and created["sensitive"] is False
    url = f"/api/answers/{created['id']}"

    assert client.get("/api/answers").get_json() == [created]
    res = client.patch(url, json={"value": "blue", "company": None, "kind": "essay"})
    changed = res.get_json()
    assert res.status_code == 200
    assert (changed["value"], changed["company"], changed["kind"]) == (
        "blue", None, "standing")
    assert client.delete(url).get_json() == {"success": True}
    assert client.get("/api/answers").get_json() == []
    assert svc.bus.drain() == [("answers_changed", {})] * 3


@pytest.mark.parametrize("changes,sensitive", [
    ({"category": "eligibility"}, True), ({"category": "legal"}, True),
    ({"category": "demographic"}, True), ({"category": "general"}, False),
    ({"key": "standing.salary_expectation"}, True),
])
def test_sensitive_flag(client, changes, sensitive):
    assert add(client, **changes).get_json()["sensitive"] is sensitive


def test_filters(client):
    add(client)
    add(client, kind="essay", category="legal")
    assert len(client.get("/api/answers?kind=essay").get_json()) == 1
    assert len(client.get("/api/answers?category=general").get_json()) == 1
    for query in ("kind=x", "category=x", "kind="):
        res = client.get(f"/api/answers?{query}")
        assert (res.status_code, res.get_json()["code"]) == (400, "invalid_filter")


@pytest.mark.parametrize("changes,code", [
    ({"category": "x"}, "invalid_category"), ({"value_type": "x"}, "invalid_value_type"),
    ({"value": ""}, "invalid_value"), ({"value": None}, "invalid_value"),
    ({"kind": "x"}, "invalid_value"), ({"kind": ["a"]}, "invalid_value"),
    ({"category": {}}, "invalid_value"), ({"question": None}, "invalid_value"),
])
def test_create_errors(client, svc, changes, code):
    res = add(client, **changes)
    assert (res.status_code, res.get_json()["code"]) == (400, code)
    assert res.get_json()["error"] != f"common.errors.{code}"
    assert svc.bus.drain() == []


def test_other_errors(client):
    for method, url in (("post", "/api/answers"), ("patch", "/api/answers/1")):
        res = getattr(client, method)(url, data="{" + SECRET,
                                      content_type="application/json")
        assert res.get_json()["code"] == "request_body_json"
        assert SECRET not in res.get_data(as_text=True)
    for res in (client.patch("/api/answers/99", json={"value": "a"}),
                client.delete("/api/answers/99")):
        assert (res.status_code, res.get_json()["code"]) == (404, "not_found")
    add(client, key="custom.one")
    res = add(client, key="custom.one")
    assert (res.status_code, res.get_json()["code"]) == (409, "duplicate_answer")


@pytest.mark.parametrize("patch", [
    {"value": None}, {"question": None}, {"category": 3}, {"value_type": []},
])
def test_patch_refuses_null_and_wrong_types(client, patch):
    created = add(client).get_json()
    res = client.patch(f"/api/answers/{created['id']}", json=patch)
    assert (res.status_code, res.get_json()["code"]) == (400, "invalid_value")


def test_export(client):
    created = add(client, category="demographic").get_json()
    res = client.get("/api/answers/export")
    assert res.status_code == 200
    assert res.headers["Content-Disposition"].startswith("attachment;")
    assert res.headers["Cache-Control"] == "no-store"
    data = res.get_json()
    assert data["version"] == 1 and data["answers"] == [created]
    assert data["legal_approvals"][0] == {
        "id": 1, "employer": "Acme", "text_hash": "hash", "text": "I agree",
        "status": "pending", "first_seen_at": "2030-01-01T00:00:00Z",
        "approved_at": None, "withdrawn_at": None}


def test_delete_all_needs_confirmation(client, svc):
    add(client)
    add(client)
    for body in (None, {}, {"confirm": "delete"}, {"confirm": True}):
        res = client.delete("/api/answers", json=body)
        assert (res.status_code, res.get_json()["code"]) == (400, "confirm_required")
    assert len(svc.answers.list_all()) == 2
    svc.bus.drain()
    res = client.delete("/api/answers", json={"confirm": "DELETE"})
    assert res.get_json() == {"deleted": 3}  # two answers and one approval
    assert svc.answers.list_all() == [] and svc.legal.items == []
    assert svc.bus.drain() == [("answers_changed", {})]


def test_import(client, svc, monkeypatch):
    monkeypatch.setattr("config.settings.load_config", lambda: None)
    res = client.post("/api/answers/import")
    assert (res.status_code, res.get_json()["code"]) == (409, "config_not_found")
    monkeypatch.setattr("config.settings.load_config", lambda: object())
    assert client.post("/api/answers/import").get_json() == {
        "imported": ["Email"],
        "skipped": [{"question": "Portal token", "reason": "secret"}]}
    assert svc.bus.drain() == [("answers_changed", {})]
    svc.importer.error = NotImplementedError()
    assert client.post("/api/answers/import").status_code == 501


@pytest.mark.parametrize("error", [RuntimeError(SECRET), ValueError(SECRET), KeyError(SECRET)])
def test_unexpected_errors_reveal_nothing(client, svc, monkeypatch, caplog, error):
    monkeypatch.setattr("config.settings.load_config", lambda: object())
    svc.importer.error = error
    caplog.set_level(logging.DEBUG)
    res = client.post("/api/answers/import")
    assert (res.status_code, res.get_json()["code"]) == (500, "internal_error")
    assert SECRET not in res.get_data(as_text=True)
    assert type(error).__name__ in caplog.text and SECRET not in caplog.text


def test_database_failure_reveals_nothing(client, svc, caplog):
    with connect(svc.answers.db_path) as conn:
        conn.execute("CREATE TRIGGER boom BEFORE INSERT ON answers "
                     f"BEGIN SELECT RAISE(ABORT, '{SECRET}'); END")
    caplog.set_level(logging.DEBUG)
    res = add(client, value=SECRET, category="demographic")
    assert (res.status_code, res.get_json()["code"]) == (500, "store_error")
    assert SECRET not in res.get_data(as_text=True)
    assert "StoreError" in caplog.text and SECRET not in caplog.text


@pytest.mark.parametrize("changes", [
    {"value": SECRET * 1000}, {"value": [SECRET]}, {"category": SECRET},
    {"value_type": SECRET}, {"kind": SECRET}, {"question": {SECRET: 1}},
    {"company": SECRET * 100}, {"value": SECRET, "value_type": "number"},
    {"value": SECRET, "value_type": "date"}, {"value": f"{SECRET}\ud800"},
])
def test_validation_errors_reveal_nothing(client, caplog, changes):
    caplog.set_level(logging.DEBUG)
    res = add(client, **changes)
    assert res.status_code == 400
    assert SECRET not in res.get_data(as_text=True) and SECRET not in caplog.text


def test_successful_requests_log_no_values(client, caplog):
    caplog.set_level(logging.DEBUG)
    created = add(client, value=SECRET, question=SECRET, category="eligibility").get_json()
    client.patch(f"/api/answers/{created['id']}", json={"value": SECRET + "2"})
    client.get("/api/answers")
    client.get("/api/answers/export")
    client.delete("/api/answers", json={"confirm": "DELETE"})
    assert caplog.records and SECRET not in caplog.text
