"""Employers' application limits (#207): the rule, every route and the screen."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from flask import Flask

from applyflow.limits import ApplicationLimits, company_key, stated_limit
from applyflow.models import ItemState
from applyflow.queue_service import QueueError
from db.connection import connect
from db.database import SCHEMA_SQL, Database
from db.queue_store import QueueStore
from db.watchlist_store import WatchlistStore
from routes.applications import applications_bp
from routes.queue import queue_bp
from tests.test_queue_real_stores import FIRST, World
from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def _ago(days: float, now: datetime = NOW) -> str:
    return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _applied(path, company: str, when: str, status: str = "applied", n: int = 1) -> None:
    with connect(path) as conn:
        for i in range(n):
            conn.execute(
                "INSERT INTO applications (external_id, platform, job_title, company,"
                " apply_url, match_score, status, applied_at) VALUES"
                " (lower(hex(randomblob(8))), 'manual', 't', ?, '', 0, ?, ?)",
                (company, status, when))


@pytest.fixture
def world(tmp_path):
    result = World(tmp_path)
    assert result.svc.refresh() == 3
    result.limits = ApplicationLimits(result.path)
    result.svc.limits = result.limits
    result.company = result.item().company
    return result


def _limit(world, count: int, days: int = 30) -> None:
    world.watchlist.update(world.item().company_id, limit_count=count, limit_days=days)


def _score(world, external_id: str, score: int) -> None:
    with connect(world.path) as conn:
        conn.execute("UPDATE postings SET score=? WHERE posting_id=?", (score, external_id))


def _now() -> datetime:
    return datetime.now(UTC)


def _held(world) -> set[str]:
    holds = world.limits.holds()
    return {i.external_id for i in world.svc.store.list_items() if i.id in holds}


# -- the rule -----------------------------------------------------------------

def test_default_is_five_in_thirty_days_and_holds_with_the_next_date(world):
    _applied(world.path, world.company, _ago(10, _now()), n=4)
    assert len(_held(world)) == 2                     # one place left for three
    _applied(world.path, world.company, _ago(29, _now()))
    holds = world.limits.holds()
    assert len(holds) == 3
    first = min(holds.values(), key=lambda h: h.until)
    assert first.reached and (first.used, first.count, first.days) == (5, 5, 30)
    assert first.until[:10] == (_now() + timedelta(days=1)).strftime("%Y-%m-%d")


def test_old_and_unsent_applications_do_not_count(world):
    _applied(world.path, world.company, _ago(31, _now()), n=5)
    for status in ("failed", "error", "skipped", "saved", "manual_required"):
        _applied(world.path, world.company, _ago(1, _now()), status=status)
    assert world.limits.holds() == {}


def test_an_unknown_result_counts(world):
    """It may have reached the employer, whose rule this is."""
    _applied(world.path, world.company, _ago(1, _now()), status="unknown", n=5)
    assert all(h.reached and h.used == 5 for h in world.limits.holds().values())
    assert world.limits.holds()


def test_every_route_and_spelling_counts(world):
    _limit(world, 2)
    name = world.company
    _applied(world.path, f"  {name.upper()}, Inc. ", _ago(1, _now()))       # typed in
    _applied(world.path, name, "2999-01-01 10:00:00", status="rejected")    # old format
    assert len(_held(world)) == 3


def test_places_go_to_the_highest_score_then_the_newest(world):
    _limit(world, 1)
    _score(world, "job3", 90)
    _score(world, "job2", 80)
    assert _held(world) == {"job2", FIRST}
    ranked = [h for h in world.limits.holds().values()]
    assert not any(h.reached for h in ranked)
    assert len({h.until for h in ranked}) == 2       # one more every 30 days
    _score(world, "job2", 90)
    with connect(world.path) as conn:
        conn.execute("UPDATE postings SET published_at='2099-01-01T00:00:00+02:00'"
                     " WHERE posting_id='job2'")
    assert _held(world) == {"job3", FIRST}


def test_limit_survives_a_restart(world):
    _limit(world, 1)
    _applied(world.path, world.company, _ago(1, _now()))
    world.svc.override_limit(world.item("job2").id)
    again = world.service()
    again.limits = ApplicationLimits(world.path)
    with pytest.raises(QueueError, match="company_limit"):
        again.open(world.item().id)
    assert again.open(world.item("job2").id).state == ItemState.PREPARING


# -- the queue: both browsers ---------------------------------------------------

def test_held_items_are_not_opened_until_overridden(world):
    _limit(world, 1)
    _applied(world.path, world.company, _ago(1, _now()))
    item = world.item()
    with pytest.raises(QueueError, match="company_limit"):
        world.svc.open(item.id)
    with pytest.raises(QueueError, match="company_limit"):
        world.svc.open_next()
    with pytest.raises(QueueError, match="company_limit"):
        world.svc.check_limit(item.id)                # the owner's own browser
    assert world.svc.approve_all() == ([], [])
    assert world.item().state == ItemState.PREPARED
    assert world.svc.override_limit(item.id).limit_override == 1
    world.svc.check_limit(item.id)
    assert world.svc.open_next().id == item.id
    with pytest.raises(QueueError, match="company_limit"):
        world.svc.check_limit(world.item("job2").id)   # one posting only


def test_owner_own_browser_application_is_always_recorded_and_counts(world):
    _limit(world, 1)
    _applied(world.path, world.company, _ago(1, _now()))
    world.svc.applied_in_own_browser(world.item().id)
    assert world.applications()[FIRST] == "applied"
    assert [h.used for h in world.limits.holds().values()] == [2, 2]
    assert world.svc.refresh() == 0                    # never queued again


def test_a_failed_item_is_held_too(world):
    world.open()
    world.svc.record_outcome(world.item().id, "failed")
    _limit(world, 1)
    _applied(world.path, world.company, _ago(1, _now()))
    with pytest.raises(QueueError, match="company_limit"):
        world.svc.check_limit(world.item().id)


def test_routes_report_the_hold_override_it_and_record_hand_entries(world):
    _limit(world, 1)
    app = Flask(__name__)
    app.extensions["autoapply"] = SimpleNamespace(
        queue=world.svc, queue_store=world.svc.store, postings=world.postings,
        applications=world.svc.applications, bus=world.svc.bus,
        ranking=SimpleNamespace(fits=dict), referrals=SimpleNamespace(notes=dict))
    app.register_blueprint(queue_bp)
    app.register_blueprint(applications_bp)
    with connect(world.path) as conn:
        conn.execute("UPDATE postings SET description_text="
                     "'Candidates may submit up to 5 applications in 30 days.'")
    import app_state
    previous, app_state.db = app_state.db, Database(world.path)
    try:
        client = app.test_client()
        made = client.post("/api/applications",
                           json={"job_title": "Typed", "company": world.company})
        assert made.status_code == 201                  # recorded although full next
        again = client.post("/api/applications",
                            json={"job_title": "Typed two", "company": world.company})
        assert again.status_code == 201
    finally:
        app_state.db = previous
    items = client.get("/api/queue").get_json()["items"]
    assert items[0]["hold"]["reached"] and items[0]["hold"]["used"] == 2
    assert items[0]["limit_statement"].startswith("Candidates may submit up to 5")
    url = f"/api/queue/{items[0]['id']}/override-limit"
    assert client.post(url, json={}).status_code == 400
    done = client.post(url, json={"confirm": True}).get_json()
    assert done["hold"] is None and done["limit_override"] is True


# -- settings, statements, migration -----------------------------------------

def test_company_settings_are_validated_and_kept(tmp_path):
    from routes.watchlist import watchlist_bp

    path = tmp_path / "w.db"
    Database(path)
    store = WatchlistStore(path)
    app = Flask(__name__)
    app.extensions["autoapply"] = SimpleNamespace(
        watchlist=store, bus=SimpleNamespace(publish=lambda *a: None),
        monitor=SimpleNamespace(wake=lambda: None))
    app.register_blueprint(watchlist_bp)
    client = app.test_client()
    company = store.add("Acme")
    url = f"/api/watchlist/{company.id}"
    assert client.get("/api/watchlist").get_json()[0]["limit_count"] == 5
    for bad in (0, 101, True, "3", 1.5):
        assert client.patch(url, json={"limit_count": bad}).status_code == 400
    assert client.patch(url, json={"limit_days": 731}).status_code == 400
    assert client.patch(url, json={"limit_count": 2, "limit_days": 60}).status_code == 200
    client.patch(url, json={"enabled": False})
    saved = WatchlistStore(path).get(company.id)
    assert (saved.limit_count, saved.limit_days) == (2, 60)


@pytest.mark.parametrize("text", [
    "Candidates may submit up to 5 applications during any rolling 30-day period.",
    "Please note we limit candidates to three applications every 60 days.",
    "You can apply to a maximum of 2 roles.",
])
def test_stated_limit_is_quoted(text):
    assert stated_limit(f"About us. {text} Good luck.") == text


@pytest.mark.parametrize("text", [
    "", "Our platform serves up to 10 applications.", "You will mentor up to 3 engineers.",
    "Apply now. We have 5 open roles.",
])
def test_other_numbers_are_not_quoted(text):
    assert stated_limit(text) is None


def test_the_saved_real_application_page_sentence_is_recognised():
    sentence = "Candidates may submit up to 5 applications during any rolling 30-day period."
    assert stated_limit(f"<p>\n{sentence}\n") == sentence


def test_company_key():
    assert company_key("Acme, Inc.") == company_key(" acme ") != company_key("Acme Labs")


def test_migration_of_a_populated_old_database(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA_SQL)          # the schema before the limit columns
    conn.execute("INSERT INTO watched_companies (name, created_at, updated_at)"
                 " VALUES ('Acme', 'x', 'x')")
    conn.execute("INSERT INTO application_queue (company_id, platform, board_id,"
                 " external_id, company, title, apply_url, created_at, updated_at)"
                 " VALUES (1, 'greenhouse', 'b', '1', 'Acme', 't', 'u', 'x', 'x')")
    conn.execute("INSERT INTO applications (external_id, platform, job_title, company,"
                 " apply_url, match_score) VALUES ('9', 'manual', 't', 'Acme', '', 0)")
    conn.commit()
    conn.close()
    Database(path)
    Database(path)                           # repeatable
    company = WatchlistStore(path).get(1)
    assert (company.name, company.limit_count, company.limit_days) == ("Acme", None, None)
    assert QueueStore(path).get(1).limit_override == 0
    # CURRENT_TIMESTAMP rows (no 'T', no zone) are inside the window.
    assert ApplicationLimits(path).reached(["Acme"]) == {}
    with connect(path) as again:
        again.execute("UPDATE watched_companies SET limit_count = 1")
    assert ApplicationLimits(path).reached(["Acme"])["Acme"].used == 1


def test_the_running_app_has_the_limits(tmp_path, monkeypatch):
    import app_services

    monkeypatch.setattr(app_services.settings, "get_data_dir", lambda: tmp_path)
    Database(tmp_path / "autoapply.db")
    assert isinstance(app_services.build_services().queue.limits, ApplicationLimits)


# -- screens ------------------------------------------------------------------

def _item(**over) -> dict:
    return {
        "id": 1, "posting_id": 1, "company_id": 1, "company": "Acme", "title": "Engineer",
        "platform": "greenhouse", "apply_url": "https://example.com/j/1", "state": "prepared",
        "reason_code": None, "reason": None, "unfilled": [], "human_check": None,
        "submitted_by": None, "application_id": None, "attempts": 0,
        "employer_hosted": False, "own_browser_suggested": False,
        "hold": {"until": "2030-01-02T00:00:00Z", "used": 5, "count": 5, "days": 30,
                 "reached": True},
        "limit_override": False, "limit_statement": "Up to 5 applications.", **over,
    }


@pytest.mark.parametrize("locale", ["en", "es"])
def test_queue_screen_shows_the_hold_and_overrides_with_a_warning(ui_page, locale):
    item = _item()
    listing = {"items": [item], "total": 1, "counts": {"prepared": 1}, "active_id": None}
    states = ("preparing", "ready", "submitted", "prepared", "failed", "unknown")
    query = "&".join(f"state={s}" for s in states)
    api = {f"GET /api/queue?{query}&limit=200": listing,
           "POST /api/queue/1/override-limit": {}}
    calls = open_ui(ui_page, api, locale=locale)
    show_screen(ui_page, "queue")
    held = ui_page.locator('[data-section="held"] .ready-queue-item')
    held.wait_for()
    assert "2030" in held.inner_text() and "Up to 5 applications." in held.inner_text()
    assert "ready-queue." not in held.inner_text()
    assert ui_page.locator('[data-section="prepared"] .ready-queue-item').count() == 0
    assert held.locator('[data-action="open"], [data-action="own"], a').count() == 0

    messages = []
    ui_page.once("dialog", lambda d: (messages.append(d.message), d.dismiss()))
    held.locator('[data-action="override-limit"]').focus()
    ui_page.keyboard.press("Enter")
    assert "2030" in messages[0]
    assert not [c for c in calls if c[0] == "POST"]
    ui_page.once("dialog", lambda d: d.accept())
    with ui_page.expect_request("**/override-limit"):
        ui_page.keyboard.press("Enter")
    ui_page.wait_for_timeout(200)
    assert ("POST", "/api/queue/1/override-limit", {"confirm": True}) in calls


def test_postings_screen_warns_before_opening(ui_page):
    posting = {"id": 1, "title": "Engineer", "company_name": "Acme", "location": "",
               "state": "seen", "score": 50, "first_seen_at": "2026-01-01T00:00:00Z",
               "apply_url": "https://example.com/j/1", "limit_until": "2030-01-02T00:00:00Z"}
    api = {"GET /api/postings?matching=true&decision=none&state=open&limit=50&offset=0":
           {"items": [posting], "total": 1}}
    open_ui(ui_page, api)
    show_screen(ui_page, "postings")
    ui_page.wait_for_selector(".postings-limit:visible")
    assert "2030" in ui_page.inner_text(".postings-limit")
    messages = []
    ui_page.once("dialog", lambda d: (messages.append(d.message), d.dismiss()))
    ui_page.click(".postings-apply")
    assert "Acme" in messages[0] and len(ui_page.context.pages) == 1


def test_watchlist_screen_changes_the_limit(ui_page):
    company = {"id": 1, "name": "Acme", "careers_url": "", "platform": "greenhouse",
               "status": "supported", "enabled": True, "limit_count": 5, "limit_days": 30}
    calls = open_ui(ui_page, {"GET /api/watchlist": [company],
                              "PATCH /api/watchlist/1": company})
    show_screen(ui_page, "watchlist")
    ui_page.locator(".watchlist-item").get_by_role("button", name="Edit").click()
    ui_page.fill("#watchlist-company-1-limit-count", "2")
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_selector(".watchlist-edit", state="hidden")
    assert ("PATCH", "/api/watchlist/1", {"limit_count": 2}) in calls
