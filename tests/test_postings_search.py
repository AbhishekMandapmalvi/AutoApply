"""Filtering postings by role, place, level and sponsorship (#210)."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from flask import Flask

from core.events import EventBus
from db.connection import connect
from db.database import Database
from db.postings_search import JobFilter
from db.postings_store import PostingsStore
from monitor.models import FeedResult, Platform, PostingRecord, ScoreResult
from routes.postings import postings_bp

AT = "2026-01-01T00:00:00Z"
NO_VISA = "Acme will not sponsor applicants for work visas."
JOBS = {
    "ny": ("Senior Program Manager", "New York, NY", None, NO_VISA),
    "albany": ("Program Manager", "Albany, NY; San Francisco, CA", None, ""),
    "us": ("Technical Program Manager", "Remote - US", True, "We offer visa sponsorship."),
    "london": ("Staff Engineer", "London, United Kingdom", None, ""),
    "hybrid": ("Program Management Intern", "Hybrid", None, ""),
}


def record(pid, title, location, remote, text, day=1):
    return PostingRecord(
        platform=Platform.LEVER, board_id="acme", posting_id=pid, title=title, location=location,
        remote=remote, description_text=text, url=f"https://example.com/{pid}",
        apply_url=f"https://example.com/{pid}", published_at=f"2026-01-0{day}T00:00:00Z")


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    companies = {}
    with connect(path) as conn:
        for name in ("Acme", "Beta"):
            companies[name] = conn.execute(
                "INSERT INTO watched_companies (name, status, created_at, updated_at)"
                " VALUES (?, 'supported', ?, ?)", (name, AT, AT)).lastrowid
    store = PostingsStore(path)
    store.apply_poll(
        companies["Acme"],
        FeedResult(postings=tuple(record(p, *v, day=i) for i, (p, v) in enumerate(JOBS.items(), 1))),
        {p: ScoreResult(90, p != "london") for p in JOBS}, AT)
    beta = PostingRecord(platform=Platform.LEVER, board_id="beta", posting_id="paris",
                         title="Designer", location="Paris", url="https://example.com/x",
                         apply_url="https://example.com/x", published_at="2025-01-01T00:00:00Z")
    store.apply_poll(companies["Beta"], FeedResult(postings=(beta,)), {}, AT)
    app = Flask(__name__)
    app.register_blueprint(postings_bp)
    app.extensions["autoapply"] = SimpleNamespace(postings=store, bus=EventBus())
    return SimpleNamespace(client=app.test_client(), store=store, companies=companies,
                           ids={p.record.posting_id: p.id for p in store.list_page()[0]})


def listed(env, query):
    response = env.client.get("/api/postings", query_string=query)
    assert response.status_code == 200, response.get_json()
    return [i["posting_id"] for i in response.get_json()["items"]]


def options(env, **query):
    return env.client.get("/api/postings/filters", query_string=query).get_json()


def counts(items):
    return {i["value"]: i["count"] for i in items}


@pytest.mark.parametrize(("query", "expected"), [
    ({"q": "program manager"}, ["us", "albany", "ny"]),
    ({"q": "PROG manag"}, ["hybrid", "us", "albany", "ny"]),
    ({"q": "sr program"}, ["ny"]),
    ({"q": "gram"}, []),
    ({"country": "US"}, ["us", "albany", "ny"]),
    ({"country": "US", "region": "New York"}, ["albany", "ny"]),
    ({"country": "US", "region": "New York", "city": "New York"}, ["ny"]),
    # Albany is not in California although the posting names both.
    ({"country": "US", "region": "California", "city": "Albany"}, []),
    ({"country": "unstated"}, ["hybrid"]),
    ({"level": "senior,staff"}, ["london", "ny"]),
    ({"level": "unstated"}, ["us", "albany", "paris"]),
    ({"sponsorship": "not_refused"}, ["hybrid", "london", "us", "albany", "paris"]),
    ({"sponsorship": "offered"}, ["us"]),
    ({"sponsorship": "refused"}, ["ny"]),
    ({"remote": "true"}, ["us"]),
    ({"country": "US", "level": "unstated", "sponsorship": "not_refused", "matching": "true"},
     ["us", "albany"]),
    ({"country": "GB", "matching": "true"}, []),
    ({"q": "  ", "country": ""}, ["hybrid", "london", "us", "albany", "ny", "paris"]),
])
def test_filters_keep_the_newest_first(env, query, expected):
    assert listed(env, query) == expected


def test_paging_counts_every_fit(env):
    body = env.client.get("/api/postings?country=US&limit=1&offset=1").get_json()
    assert ([i["posting_id"] for i in body["items"]], body["total"]) == (["albany"], 3)
    body = env.client.get("/api/postings?country=US&offset=99").get_json()
    assert (body["items"], body["total"]) == ([], 3)


def test_ids_limit_the_list(env):
    ids = f"{env.ids['ny']},{env.ids['london']}"
    assert listed(env, {"ids": ids}) == ["london", "ny"]
    assert listed(env, {"ids": ids, "country": "US"}) == ["ny"]


@pytest.mark.parametrize("query", [
    "country=XX", "country=usa", "level=boss", "level=senior,boss", "sponsorship=maybe",
    "remote=yes", "ids=a", "ids=1,,2", "ids=" + ",".join(["1"] * 201), "q=" + "x" * 101,
])
@pytest.mark.parametrize("path", ["/api/postings", "/api/postings/filters"])
def test_unusable_filters_are_refused(env, path, query):
    response = env.client.get(f"{path}?{query}")
    assert (response.status_code, response.get_json()["code"]) == (400, "invalid_filter")


def test_text_is_never_sql(env):
    assert listed(env, {"q": "'; DROP TABLE postings; --"}) == []
    assert listed(env, {"country": "US", "city": "' OR 1=1 --"}) == []
    assert len(listed(env, {})) == 6


def test_what_a_posting_says_is_shown_with_it(env):
    items = env.client.get("/api/postings").get_json()["items"]
    said = {i["posting_id"]: i.get("sponsorship") for i in items}
    assert said == {"ny": "refused", "us": "offered", "albany": None, "london": None,
                    "hybrid": None, "paris": None}


def test_options_list_what_occurs(env):
    found = options(env)
    assert counts(found["countries"]) == {"US": 3, "GB": 1, "FR": 1, "unstated": 1}
    assert found["regions"] == found["cities"] == []
    assert counts(found["levels"]) == {
        "intern": 1, "entry": 0, "senior": 1, "staff": 1, "director": 0, "unstated": 3}
    assert counts(found["sponsorship"]) == {"offered": 1, "refused": 1, "unstated": 4}
    assert found["remote"] == 1
    assert [(c["label"], c["count"]) for c in found["companies"]] == [("Acme", 5), ("Beta", 1)]


def test_options_follow_the_country_and_region(env):
    found = options(env, country="US", region="New York")
    assert counts(found["countries"])["GB"] == 1
    assert counts(found["regions"]) == {"New York": 2, "California": 1}
    # San Francisco is on the Albany posting too, but not in this region.
    assert counts(found["cities"]) == {"New York": 1, "Albany": 1}


@pytest.mark.parametrize("extra", [
    {}, {"country": "US"}, {"q": "program"}, {"level": "unstated"}, {"matching": "true"},
    {"company_id": "1"},
])
def test_every_count_is_what_the_list_then_holds(env, extra):
    found = options(env, **extra)
    names = {"countries": "country", "regions": "region", "cities": "city", "levels": "level",
             "sponsorship": "sponsorship", "companies": "company_id"}
    for group, name in names.items():
        for item in found[group]:
            assert len(listed(env, {**extra, name: item["value"]})) == item["count"], (group, item)
    assert len(listed(env, {**extra, "remote": "true"})) == found["remote"]


def test_a_changed_posting_is_read_again(env):
    assert "ny" in listed(env, {"country": "US"})
    changed = {**JOBS, "ny": ("Program Manager", "Berlin, Germany", None, "")}
    env.store.apply_poll(
        env.companies["Acme"],
        FeedResult(postings=tuple(record(p, *v) for p, v in changed.items())), {},
        "2026-01-02T00:00:00Z")
    assert listed(env, {"country": "DE"}) == ["ny"]
    assert "ny" not in listed(env, {"country": "US"})
    assert listed(env, {"sponsorship": "refused"}) == []


def test_many_threads_search_at_once(env):
    errors = []

    def work():
        try:
            for _ in range(20):
                assert listed(env, {"country": "US"}) == ["us", "albany", "ny"]
                assert options(env)["remote"] == 1
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []


# -- the saved filter (#212) ----------------------------------------------------

US = {"q": "", "country": "US", "region": "", "city": "", "level": [], "sponsorship": "",
      "remote": False, "company_id": None}


def actionable(env):
    return [p.record.posting_id for p in env.store.list_actionable()]


def test_only_what_fits_the_saved_filter_is_actionable(env):
    assert env.client.get("/api/postings/saved-filter").get_json() == {"filter": None}
    assert actionable(env) == ["hybrid", "us", "albany", "ny"]
    response = env.client.put("/api/postings/saved-filter", json={"country": "US"})
    assert response.get_json() == {"filter": US}
    assert env.client.get("/api/postings/saved-filter").get_json() == {"filter": US}
    assert actionable(env) == ["us", "albany", "ny"]
    env.client.put("/api/postings/saved-filter", json={**US, "level": ["senior"]})
    assert actionable(env) == ["ny"]
    env.client.put("/api/postings/saved-filter", json={"company_id": env.companies["Beta"]})
    assert actionable(env) == []
    env.client.put("/api/postings/saved-filter", json={})
    assert actionable(env) == ["hybrid", "us", "albany", "ny"]


def test_the_list_itself_is_not_narrowed_twice(env):
    env.store.save_filter(JobFilter(country="GB"))
    assert len(listed(env, {})) == 6
    assert env.store.list_page(fits=True)[1] == 1


def test_a_check_filters_in_the_same_step(env):
    env.store.save_filter(JobFilter(country="US"))
    jobs = {**JOBS, "ny": ("Program Manager", "Berlin, Germany", None, ""),
            "hybrid": ("Program Manager", "Austin, TX", None, ""),
            "new-in": ("Program Manager", "Seattle, WA", None, ""),
            "new-out": ("Program Manager", "Bengaluru, India", None, "")}
    env.store.apply_poll(
        env.companies["Acme"], FeedResult(postings=tuple(record(p, *v) for p, v in jobs.items())),
        {p: ScoreResult(90, True) for p in jobs}, "2026-01-02T00:00:00Z")
    assert set(actionable(env)) == {"us", "albany", "hybrid", "new-in"}


def test_the_screens_and_the_queue_are_told_only_of_a_change(env):
    bus = env.client.application.extensions["autoapply"].bus
    env.client.put("/api/postings/saved-filter", json=US)
    assert [name for name, _ in bus.drain()] == ["postings_updated", "coverage_updated"]
    env.client.put("/api/postings/saved-filter", json=US)
    assert bus.drain() == []


@pytest.mark.parametrize("body", [
    [], {"country": "XX"}, {"country": 5}, {"level": "senior"}, {"level": ["boss"]},
    {"level": [1]}, {"remote": "true"}, {"company_id": True}, {"company_id": "1"},
    {"company_id": 0}, {"company_id": 2**63}, {"q": "x" * 101}, {"extra": 1},
    {"sponsorship": "maybe"},
])
def test_unusable_saved_filters_are_refused(env, body):
    assert env.client.put("/api/postings/saved-filter", json=body).status_code == 400
    assert env.store.saved_filter() is None


def test_an_older_database_gets_the_column(env, tmp_path):
    with connect(env.store.db_path) as conn:
        conn.execute("ALTER TABLE postings DROP COLUMN fits")
    Database(env.store.db_path)
    assert actionable(env) == ["hybrid", "us", "albany", "ny"]


def test_legal_texts_only_filtered_postings_ask_for_are_not_listed(env):
    from answers.legal import LegalApprovals
    from answers.models import Coverage
    from db.coverage_store import CoverageStore

    legal, coverage = LegalApprovals(env.store.db_path, EventBus()), CoverageStore(env.store.db_path)
    both, abroad, unasked = (legal.require("Acme", text).id for text in ("a", "b", "c"))
    coverage.save(Coverage(env.ids["ny"], "gaps", legal_pending=(both,)))
    coverage.save(Coverage(env.ids["hybrid"], "gaps", legal_pending=(both, abroad)))
    assert [a.id for a in legal.list_needed("pending")] == [both, abroad, unasked]
    env.store.save_filter(JobFilter(country="US"))
    assert [a.id for a in legal.list_needed("pending")] == [both, unasked]
    legal.approve(abroad, legal.get(abroad).text_hash)
    assert abroad in [a.id for a in legal.list_needed()]
    assert coverage.summary()["postings"] == 3
