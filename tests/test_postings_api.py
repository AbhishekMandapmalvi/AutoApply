"""/api/postings endpoints (#140)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from core.events import EventBus
from db.connection import connect
from db.database import Database
from db.postings_store import PostingsStore
from monitor.models import FeedResult, Platform, PostingRecord, ScoreResult
from routes.postings import postings_bp

AT = "2026-01-01T00:00:00Z"
FIELDS = {
    "id", "company_id", "company_name", "platform", "board_id", "posting_id", "title",
    "location", "department", "url", "apply_url", "published_at", "updated_at",
    "first_seen_at", "last_seen_at", "closed_at", "state", "decision", "score",
    "matches", "skip_reason",
}


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with connect(path) as conn:
        company = conn.execute(
            "INSERT INTO watched_companies (name, status, created_at, updated_at)"
            " VALUES ('Acme', 'supported', ?, ?)", (AT, AT),
        ).lastrowid
    store = PostingsStore(path)
    store.apply_poll(company, FeedResult(), {}, "2025-12-31T00:00:00Z")  # the first check
    records = tuple(
        PostingRecord(
            platform=Platform.LEVER, board_id="acme", posting_id=pid, title=f"Role {pid}",
            url=f"https://example.com/{pid}", apply_url=f"https://example.com/{pid}/apply",
            description_text=f"About {pid}",
        )
        for pid in ("a", "b")
    )
    store.apply_poll(company, FeedResult(postings=records),
                     {"a": ScoreResult(90, True)}, AT)
    bus = EventBus()
    app = Flask(__name__)
    app.register_blueprint(postings_bp)
    app.extensions["autoapply"] = SimpleNamespace(postings=store, bus=bus)
    ids = {p.record.posting_id: p.id for p in store.list_page()[0]}
    return SimpleNamespace(client=app.test_client(), store=store, bus=bus, ids=ids,
                           company=company)


def event(env, updated, company_id):
    return ("postings_updated",
            {"company_id": company_id, "new": 0, "updated": updated, "closed": 0})


def test_list_uses_the_sad_field_names(env):
    body = env.client.get("/api/postings").get_json()

    assert set(body) == {"items", "total", "new_count"}
    assert (body["total"], body["new_count"]) == (2, 2)
    assert all(set(item) == FIELDS for item in body["items"])
    item = next(i for i in body["items"] if i["posting_id"] == "a")
    assert item["company_name"] == "Acme"
    assert item["platform"] == "lever"
    assert (item["state"], item["decision"], item["matches"]) == ("new", "none", True)


@pytest.mark.parametrize(("query", "expected"), [
    ("matching=true", ["a"]),
    ("matching=false", ["b"]),
    ("state=new&decision=none", ["a", "b"]),
    ("state=closed", []),
    ("decision=applied", []),
    ("company_id=999", []),
    ("limit=1&offset=1", ["a"]),
    ("state=&matching=", ["a", "b"]),
])
def test_list_filters(env, query, expected):
    body = env.client.get(f"/api/postings?{query}").get_json()
    assert sorted(i["posting_id"] for i in body["items"]) == expected


@pytest.mark.parametrize("query", [
    "state=shut", "decision=maybe", "matching=yes", "company_id=x", "company_id=-1",
    "company_id=" + "9" * 30,
])
def test_list_rejects_bad_filters(env, query):
    res = env.client.get(f"/api/postings?{query}")
    assert res.status_code == 400
    assert res.get_json()["code"] == "invalid_filter"
    assert res.get_json()["error"] == "Invalid filter."


def test_get_one_adds_the_description(env):
    body = env.client.get(f"/api/postings/{env.ids['a']}").get_json()
    assert set(body) == FIELDS | {"description_text"}
    assert body["description_text"] == "About a"


@pytest.mark.parametrize(("method", "suffix"), [
    ("get", ""), ("post", "/dismiss"), ("post", "/restore"),
])
@pytest.mark.parametrize("posting_id", [999, 10**30])
def test_unknown_id(env, method, suffix, posting_id):
    res = getattr(env.client, method)(f"/api/postings/{posting_id}{suffix}")
    assert res.status_code == 404
    assert res.get_json()["code"] == "not_found"
    assert env.bus.drain() == []


def test_seen(env):
    ids = [env.ids["a"], env.ids["b"], 999]
    res = env.client.post("/api/postings/seen", json={"ids": ids})
    assert res.get_json() == {"updated": 2}
    assert env.bus.drain() == [event(env, 2, None)]
    assert env.client.post("/api/postings/seen", json={"ids": ids}).get_json() == {
        "updated": 0}
    assert env.bus.drain() == []
    assert env.client.get("/api/postings").get_json()["new_count"] == 0


@pytest.mark.parametrize("payload", [
    {}, {"ids": 1}, {"ids": ["1"]}, {"ids": [True]}, {"ids": [1.5]},
    {"ids": list(range(201))},
])
def test_seen_rejects_bad_ids(env, payload):
    res = env.client.post("/api/postings/seen", json=payload)
    assert res.status_code == 400
    assert res.get_json()["code"] == "invalid_ids"


@pytest.mark.parametrize("data", ["not json", "[1]"])
def test_seen_needs_a_json_object(env, data):
    res = env.client.post("/api/postings/seen", data=data, content_type="application/json")
    assert res.status_code == 400
    assert res.get_json()["code"] == "request_body_json"


def test_dismiss_then_restore(env):
    url = f"/api/postings/{env.ids['a']}"

    res = env.client.post(f"{url}/dismiss")
    assert res.get_json()["decision"] == "dismissed"
    assert set(res.get_json()) == FIELDS
    assert env.bus.drain() == [event(env, 1, env.company)]

    res = env.client.post(f"{url}/restore")
    assert res.status_code == 200
    assert res.get_json()["decision"] == "none"
    assert env.bus.drain() == [event(env, 1, env.company)]


def test_applied_posting_cannot_be_dismissed_or_restored(env):
    env.store.set_decision(env.ids["a"], "applied")
    url = f"/api/postings/{env.ids['a']}"

    res = env.client.post(f"{url}/dismiss")
    assert (res.status_code, res.get_json()["decision"]) == (200, "applied")
    res = env.client.post(f"{url}/restore")
    assert (res.status_code, res.get_json()["code"]) == (409, "already_applied")
    assert env.bus.drain() == []
