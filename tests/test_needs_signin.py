# ruff: noqa: F811  (imported fixtures are used as parameters)
"""Needs sign-in (#183): the list, the queue around it, the API and the screen.

The session service (#182) is the real one, without a window except in the last
tests, which drive a headless browser over its invented pages. Those prove the
logic, not that real portal pages are recognised.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from applyflow import session_status
from applyflow.browser_session import (
    BrowserBusy,
    BrowserClosed,
    BrowserError,
    BrowserSession,
)
from applyflow.models import (
    ItemState,
    NewQueueItem,
    PrepareOutcome,
    PrepareResult,
    SessionState,
    SessionStatus,
)
from applyflow.needs_signin import NeedsSignin
from applyflow.queue_service import QueueError
from applyflow.session_status import CALL_TIMEOUT, WATCH_SECONDS, SessionStatusService
from applyflow.states import InvalidTransition
from core.clock import FakeClock
from core.events import EventBus
from db.connection import connect
from db.database import Database
from db.errors import NotFound
from db.queue_store import QueueStore
from routes.signin import signin_bp
from tests.test_queue_service import FakePreparer, build
from tests.ui_harness import ROOT, emit, open_ui, show_screen, ui_browser, ui_page  # noqa: F401

S = ItemState
PAGES = Path(__file__).parent / "fixtures" / "synthetic" / "workday_session"


class TabBrowser:
    """The browser side of the real session service: no window. The sign-in tab
    counts as closed at the first look."""

    closed = False

    def run_tab(self, name, fn, *, timeout=120.0, reopen=True):
        raise BrowserClosed("closed")


class Watchlist:
    def __init__(self, *companies):
        self.companies = {c.id: c for c in companies}

    def get(self, company_id):
        if company_id not in self.companies:
            raise NotFound(str(company_id))
        return self.companies[company_id]

    def list_all(self):
        return list(self.companies.values())


def company(company_id, **over):
    return SimpleNamespace(**{
        "id": company_id, "name": f"Company {company_id}", "platform": "workday",
        "status": "supported", "reason_code": None, "needs_sign_in": True,
        "board_id": None, "careers_url": "https://example.test/careers", **over})


def session_db(path):
    Database(path)
    with connect(path) as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO watched_companies (id, name, created_at, updated_at) "
            "VALUES (?, ?, 't', 't')", [(7, "a"), (8, "b"), (9, "c")])
    return path


def session_service(path, bus, watchlist, browser=None):
    guard = SimpleNamespace(require=lambda url: None, wait_turn=lambda url: None)
    return SessionStatusService(
        path, browser or TabBrowser(), watchlist, guard, bus, clock=FakeClock())


def new_item(external_id, company_id=7, platform="workday"):
    return NewQueueItem(
        posting_id=None, company_id=company_id, platform=platform, board_id="acme",
        external_id=external_id, company="Acme", title=f"Role {external_id}",
        apply_url=f"https://example.test/{external_id}")


@pytest.fixture
def parts(tmp_path):
    path = session_db(tmp_path / "t.db")
    store = QueueStore(path)
    bus = EventBus()
    watchlist = Watchlist(
        company(7), company(8, status="not_monitored_rules", reason_code="challenge_page"))
    sessions = session_service(path, bus, watchlist)
    return SimpleNamespace(store=store, bus=bus, sessions=sessions, watchlist=watchlist,
                           needs=NeedsSignin(store, sessions, bus))


def add(parts, external_id, state=S.PREPARED, **kwargs):
    item, _ = parts.store.enqueue(new_item(external_id, **kwargs))
    if state != S.PREPARED:
        item = parts.store.transition(item.id, state, reason_code="sign_in_required")
    return item


def states(parts):
    return [i.state for i in parts.store.list_items()]


# -- the list -----------------------------------------------------------------

def test_waiting_and_resume_keep_the_same_rows(parts):
    first = add(parts, "a", S.NEEDS_SIGNIN)
    add(parts, "b", S.NEEDS_SIGNIN, company_id=8)
    add(parts, "c")
    assert [i.external_id for i in parts.needs.waiting()] == ["a", "b"]
    parts.bus.drain()

    assert parts.needs.resume(7) == 1
    item = parts.store.get(first.id)
    assert (item.state, item.reason_code, item.created_at) == (
        S.PREPARED, None, first.created_at)
    assert states(parts) == [S.PREPARED, S.NEEDS_SIGNIN, S.PREPARED]
    assert parts.bus.drain() == [
        ("queue_updated", {"id": None, "state": "prepared", "reason_code": None})]
    assert parts.needs.resume(7) == 0
    assert parts.bus.drain() == []


@pytest.mark.parametrize("payload, expected", [
    ({"company_id": 7, "status": "signed_in"}, S.PREPARED),
    ({"company_id": 7, "status": "expired"}, S.NEEDS_SIGNIN),
    ({"company_id": 7, "status": "signed_in", "error": "page_closed"}, S.NEEDS_SIGNIN),
    ({"company_id": 8, "status": "signed_in"}, S.NEEDS_SIGNIN),
])
def test_only_a_seen_session_resumes(parts, payload, expected):
    add(parts, "a", S.NEEDS_SIGNIN)
    parts.bus.publish("signin_updated", payload)
    assert states(parts) == [expected]


def test_signin_required_makes_the_company_wait(parts):
    current = add(parts, "a", S.NEEDS_SIGNIN)
    add(parts, "b")
    add(parts, "c", company_id=8)
    assert parts.needs.signin_required(current) == 1
    seen = parts.sessions.get(7)
    assert (seen.state, bool(seen.checked_at)) == (SessionState.NO_SESSION, True)
    # By id: the list order depends on timestamps in whole seconds (#224).
    items = {i.external_id: i for i in parts.store.list_items()}
    assert {name: i.state for name, i in items.items()} == {
        "a": S.NEEDS_SIGNIN, "b": S.NEEDS_SIGNIN, "c": S.PREPARED}
    assert items["b"].reason_code == "sign_in_required"


def test_items_without_company_and_session_errors(parts, monkeypatch):
    loose = add(parts, "a", company_id=None)
    assert parts.needs.signin_required(loose) == 0
    parts.needs.signed_in(loose)
    assert parts.sessions.get(7).checked_at is None

    current = add(parts, "b", S.NEEDS_SIGNIN)
    add(parts, "c")
    def broken(company_id, state):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(parts.sessions, "record", broken)
    assert parts.needs.signin_required(current) == 1        # logged, not raised
    parts.needs.signed_in(current)


# -- the queue ----------------------------------------------------------------

class PortalPreparer(FakePreparer):
    platform = "workday"
    needs_coverage = False
    uses_account = True


@pytest.fixture
def svc(tmp_path):
    """Two postings of one portal company (ids 1, 2) and one of another board."""
    bus = EventBus()
    service = build(tmp_path, bus=bus)
    sessions = session_service(session_db(tmp_path / "s.db"), bus,
                               Watchlist(company(7), company(9)))
    service.needs_signin = NeedsSignin(service.store, sessions, bus)
    service.sessions = sessions
    service.signing_in = sessions.signing_in
    service.preparers["workday"] = PortalPreparer()
    postings = service.postings
    for row_id in (1, 2):
        postings.add(row_id, platform="workday")
        postings.rows[row_id].company_id = 9
        del service.coverage_store.rows[row_id]
    companies = {
        9: SimpleNamespace(board_unconfirmed=False, platform="workday", board_id="acme",
                           unattended_submit=False),
        7: SimpleNamespace(board_unconfirmed=False, platform="greenhouse", board_id="acme",
                           unattended_submit=False),
    }
    service.watchlist.get = companies.__getitem__
    assert service.refresh() == 3           # portal items need no coverage
    return service


def outcome(svc, value):
    svc.preparers["workday"].result = PrepareResult(value)


def queue_states(svc):
    return [svc.store.get(i).state for i in (1, 2, 3)]


def test_other_applications_keep_moving(svc):
    outcome(svc, PrepareOutcome.SIGN_IN_REQUIRED)
    svc.open(1)
    svc.run_once()
    assert queue_states(svc) == [S.NEEDS_SIGNIN, S.NEEDS_SIGNIN, S.PREPARING]
    assert svc.sessions.get(9).checked_at
    svc.run_once()
    assert queue_states(svc)[2] == S.READY


def test_without_auto_advance_nothing_else_opens(svc):
    outcome(svc, PrepareOutcome.SIGN_IN_REQUIRED)
    svc.open(1, auto_advance=False)
    svc.run_once()
    assert queue_states(svc) == [S.NEEDS_SIGNIN, S.NEEDS_SIGNIN, S.PREPARED]


def test_approved_items_keep_going_past_a_sign_in(svc):
    outcome(svc, PrepareOutcome.SIGN_IN_REQUIRED)
    svc._approved.extend([2, 3])
    svc.open(1, auto_advance=True)
    svc.run_once()
    assert queue_states(svc)[2] == S.PREPARED           # left to the approved list
    for _ in range(3):
        svc.run_once()
    assert queue_states(svc) == [S.NEEDS_SIGNIN, S.NEEDS_SIGNIN, S.READY]


def test_nothing_left_to_open_is_not_an_error(svc):
    svc.dismiss(3)
    outcome(svc, PrepareOutcome.SIGN_IN_REQUIRED)
    svc.open(1)
    svc.run_once()
    assert queue_states(svc) == [S.NEEDS_SIGNIN, S.NEEDS_SIGNIN, S.DISMISSED]


def test_a_platform_without_accounts_records_no_session(svc):
    svc.preparers["greenhouse"].result = PrepareResult(PrepareOutcome.SIGN_IN_REQUIRED)
    svc.open(3, auto_advance=False)
    svc.run_once()
    assert queue_states(svc) == [S.PREPARED, S.PREPARED, S.NEEDS_SIGNIN]
    assert svc.sessions.get(7).checked_at is None


@pytest.mark.parametrize("value", [PrepareOutcome.READY, PrepareOutcome.INCOMPLETE])
def test_a_filled_portal_form_resumes_the_waiting_ones(svc, value):
    svc.store.transition(2, S.NEEDS_SIGNIN, reason_code="sign_in_required")
    outcome(svc, value)
    svc.open(1)
    svc.run_once()
    assert queue_states(svc)[:2] == [S.READY, S.PREPARED]
    assert svc.sessions.get(9).state == SessionState.SIGNED_IN


def test_a_human_check_says_nothing_about_the_session(svc):
    outcome(svc, PrepareOutcome.HUMAN_CHECK)
    svc.open(1)
    svc.run_once()
    assert svc.sessions.get(9).checked_at is None


def test_waiting_items_resume_retry_and_dismiss_but_do_not_open(svc):
    for item_id in (1, 2):
        svc.store.transition(item_id, S.NEEDS_SIGNIN, reason_code="sign_in_required")
    with pytest.raises(InvalidTransition):
        svc.open(1)
    assert svc.retry(1).state == S.PREPARED
    assert svc.dismiss(2).state == S.DISMISSED


def test_refresh_dismisses_a_waiting_item_whose_posting_closed(svc):
    svc.store.transition(1, S.NEEDS_SIGNIN, reason_code="sign_in_required")
    svc.postings.rows[1].closed_at = "t"
    svc.refresh()
    assert (queue_states(svc)[0], svc.store.get(1).reason_code) == (
        S.DISMISSED, "posting_closed")


# -- apply method (#203) ------------------------------------------------------

def portal_queue(tmp_path, method):
    """Two portal postings; the owner applies to them with `method`."""
    bus = EventBus()
    service = build(tmp_path, bus=bus, preparers={"workday": PortalPreparer()},
                    apply_method=lambda platform: method["value"],
                    has_question_reader=lambda platform: False)
    sessions = session_service(session_db(tmp_path / "s.db"), bus, Watchlist(company(7)))
    service.needs_signin = NeedsSignin(service.store, sessions, bus)
    service.preparers["workday"].result = PrepareResult(PrepareOutcome.SIGN_IN_REQUIRED)
    for row_id in (1, 2, 3):
        service.postings.add(row_id, platform="workday")
    service.watchlist.get = lambda i: SimpleNamespace(
        board_unconfirmed=False, platform="workday", board_id="acme",
        unattended_submit=False)
    service.postings.rows.pop(3)
    return service


def test_own_browser_items_never_wait_for_a_sign_in(tmp_path):
    svc = portal_queue(tmp_path, {"value": "own_browser"})
    del svc.coverage_store.rows[1]
    svc.coverage_store.rows[2] = SimpleNamespace(status="unknown", legal_pending=())
    assert svc.refresh() == 1                   # own browser needs a coverage record
    with pytest.raises(QueueError, match="queue_empty"):
        svc.open_next()
    svc.run_once()
    assert svc.browser.reopen == [] and svc.needs_signin.waiting() == []


def test_app_browser_items_wait_until_the_owner_switches(tmp_path):
    method = {"value": "app_browser"}
    svc = portal_queue(tmp_path, method)
    svc.coverage_store.rows.clear()
    assert svc.refresh() == 2                   # no coverage asked of the portal
    svc.open(1)
    svc.run_once()
    assert [i.external_id for i in svc.needs_signin.waiting()] == ["job1", "job2"]
    svc.refresh()
    assert len(svc.needs_signin.waiting()) == 2

    method["value"] = "own_browser"
    svc.refresh()
    assert [(i.state, i.reason_code) for i in svc.store.list_items()] == [
        (S.PREPARED, None), (S.PREPARED, None)]


# -- no form takes the keyboard from a sign-in --------------------------------

class StaysOpen:
    """A sign-in tab the owner has open, on a page that says nothing yet."""

    closed = False

    def __init__(self):
        self.gone: Exception | None = None

    def run_tab(self, name, fn, *, timeout=120.0, reopen=True):
        if self.gone:
            raise self.gone
        return None if reopen else SessionState.UNKNOWN


class HeldClock(FakeClock):
    """Time moves only when a test says so, not while the watch waits."""

    def sleep(self, seconds):
        time.sleep(0.005)


@pytest.fixture
def signing(svc, tmp_path):
    """`svc` with a sign-in of company 9 that does not end by itself."""
    browser = StaysOpen()
    sessions = svc.sessions
    sessions.browser, sessions.clock = browser, HeldClock()
    svc.signing_in = sessions.signing_in
    yield SimpleNamespace(svc=svc, sessions=sessions, browser=browser)
    sessions.end_sign_in(9)


def finished(sessions):
    sessions._thread.join(30)
    return not sessions._thread.is_alive()


def test_opening_by_hand_is_refused_with_a_message(signing):
    svc = signing.svc
    signing.sessions.open_sign_in(9)
    for call in (lambda: svc.open(3), svc.open_next):
        with pytest.raises(QueueError, match="signin_in_progress"):
            call()
    assert queue_states(svc) == [S.PREPARED] * 3
    for locale in ("en", "es"):
        path = ROOT / "static" / "locales" / locale / "common.json"
        assert json.loads(path.read_text(encoding="utf-8"))["errors"]["signin_in_progress"]


@pytest.mark.parametrize("end", ["tab_closed", "browser_crashed", "time_limit",
                                 "owner_says_done", "signed_in"])
def test_every_end_of_a_sign_in_releases_the_queue(signing, end):
    svc, sessions = signing.svc, signing.sessions
    sessions.open_sign_in(9)
    assert sessions.signing_in()
    if end == "tab_closed":
        signing.browser.gone = BrowserClosed("closed")
        assert finished(sessions)
    elif end == "browser_crashed":
        signing.browser.gone = BrowserError("crashed")
        assert finished(sessions)
    elif end == "time_limit":
        sessions.clock.advance(WATCH_SECONDS + CALL_TIMEOUT)
    elif end == "owner_says_done":
        sessions.end_sign_in(7)                         # another company: no effect
        assert sessions.signing_in()
        sessions.end_sign_in(9)
    else:
        signing.browser.run_tab = lambda *a, **k: SessionState.SIGNED_IN
        assert finished(sessions)
    assert not sessions.signing_in()
    assert svc.open(3).state == S.PREPARING


def test_a_restart_holds_nothing(signing, tmp_path):
    signing.sessions.open_sign_in(9)
    again = session_service(signing.sessions.db_path, EventBus(), Watchlist(company(9)))
    assert not again.signing_in()


def test_an_item_being_prepared_waits_and_then_continues(signing):
    svc = signing.svc
    svc.open(3)
    signing.sessions.open_sign_in(9)
    for _ in range(3):
        svc.run_once()
    assert queue_states(svc)[2] == S.PREPARING and svc.browser.reopen == []
    signing.sessions.end_sign_in(9)
    svc.run_once()
    assert queue_states(svc)[2] == S.READY


def test_a_refused_form_page_waits_instead_of_failing(signing):
    """The sign-in starts between the check and the browser thread taking the job."""
    svc = signing.svc
    svc.open(3)
    svc.browser.fail = BrowserBusy("busy")
    svc.run_once()
    assert queue_states(svc)[2] == S.PREPARING
    svc.browser.fail = None
    svc.run_once()
    assert queue_states(svc)[2] == S.READY


def test_auto_advance_and_approved_items_wait_for_the_sign_in(signing):
    svc = signing.svc
    outcome(svc, PrepareOutcome.SIGN_IN_REQUIRED)
    fill = svc.preparers["workday"].prepare

    def owner_presses_sign_in_meanwhile(page, request):
        signing.sessions.open_sign_in(9)
        return fill(page, request)

    svc.preparers["workday"].prepare = owner_presses_sign_in_meanwhile
    svc.open(1)
    svc.run_once()
    svc.run_once()
    assert queue_states(svc) == [S.NEEDS_SIGNIN, S.NEEDS_SIGNIN, S.PREPARED]
    signing.sessions.end_sign_in(9)
    svc.run_once()
    assert queue_states(svc)[2] == S.PREPARING

    svc.run_once()
    svc.release(3)
    signing.sessions.open_sign_in(9)
    svc._approved.append(3)
    svc.run_once()
    assert list(svc._approved) == [3] and queue_states(svc)[2] == S.PREPARED
    signing.sessions.end_sign_in(9)
    svc.run_once()
    assert queue_states(svc)[2] == S.PREPARING


# -- real browser and real session service, synthetic pages -------------------

class _Pages(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.strip("/") or "sign_in"
        body = (b"<input id='name'>" if name == "application"
                else (PAGES / f"{name}.html").read_bytes())
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()


@pytest.fixture
def real_browser(tmp_path):
    browser = BrowserSession(tmp_path / "profile", headless=True)
    try:
        browser.run_tab("probe", lambda page: page.close())
    except BrowserError as e:
        browser.close()
        pytest.skip(f"No browser available: {e.__cause__}")
    yield browser
    browser.close()


def test_sign_in_on_synthetic_pages_holds_the_form_then_resumes(
        parts, real_browser, site, monkeypatch):
    monkeypatch.setattr(session_status, "POLL_SECONDS", 0.05)
    bus = parts.bus
    sessions = SessionStatusService(
        parts.sessions.db_path, real_browser, Watchlist(company(7, careers_url=site)),
        parts.sessions.guard, bus)
    needs = NeedsSignin(parts.store, sessions, bus)
    item = add(parts, "a", S.NEEDS_SIGNIN)
    real_browser.run(lambda page: page.goto(site + "application"))

    sessions.open_sign_in(7)
    with pytest.raises(BrowserBusy):
        real_browser.run(lambda page: page.url)
    # Watching the open form goes on and leaves the sign-in tab in front.
    assert real_browser.run(lambda page: page.url, reopen=False) == site + "application"
    real_browser.run_tab("signin", lambda page: page.fill("#password", "x"), reopen=False)
    assert needs.waiting() == [parts.store.get(item.id)]

    real_browser.run_tab(
        "signin", lambda page: page.goto(site + "signed_in"), reopen=False)
    assert finished(sessions)
    assert parts.store.get(item.id).state == S.PREPARED
    assert sessions.get(7).state == SessionState.SIGNED_IN
    assert real_browser.run(lambda page: page.url) == site + "application"


@pytest.mark.parametrize("close", ["tab", "browser"])
def test_closing_the_real_tab_or_browser_releases_the_hold(
        parts, real_browser, site, monkeypatch, close):
    monkeypatch.setattr(session_status, "POLL_SECONDS", 0.05)
    sessions = SessionStatusService(
        parts.sessions.db_path, real_browser, Watchlist(company(7, careers_url=site)),
        parts.sessions.guard, parts.bus)
    sessions.open_sign_in(7)
    what = (lambda p: p.close()) if close == "tab" else (lambda p: p.context.close())
    real_browser.run_tab("signin", what, reopen=False)
    assert finished(sessions)
    assert not sessions.signing_in()
    assert real_browser.run(lambda page: page.url) == "about:blank"


# -- the API ------------------------------------------------------------------

@pytest.fixture
def api(parts):
    parts.sessions.record(7, SessionState.SIGNED_IN)
    app = Flask(__name__)
    app.register_blueprint(signin_bp)
    app.extensions["autoapply"] = SimpleNamespace(
        watchlist=parts.watchlist, sessions=parts.sessions, needs_signin=parts.needs,
        session_report=SimpleNamespace(report=lambda: [{"company_id": 7}]))
    parts.client = app.test_client()
    return parts


def test_api_lists_sessions(api):
    body = api.client.get("/api/signin").get_json()
    assert body["total"] == 2
    first, second = body["items"]
    assert first["first_seen_at"] and first["checked_at"]
    assert {k: v for k, v in first.items() if not k.endswith("_at")} == {
        "company_id": 7, "name": "Company 7", "platform": "workday", "status": "signed_in",
        "available": True, "careers_url": "https://example.test/careers", "reason": None}
    assert second["available"] is False and second["reason"]
    page = api.client.get("/api/signin?limit=1&offset=1").get_json()
    assert [i["company_id"] for i in page["items"]] == [8]


def test_api_skips_a_company_removed_while_listing(api, monkeypatch):
    monkeypatch.setattr(api.sessions, "list_all",
                        lambda: [SessionStatus(99, SessionState.UNKNOWN)])
    assert api.client.get("/api/signin").get_json() == {"items": [], "total": 1}


def test_api_open(api):
    response = api.client.post("/api/signin/7/open")
    assert (response.status_code, response.get_json()) == (202, {"success": True})


@pytest.mark.parametrize("company_id, shut_down, status, code", [
    (99, False, 404, "not_found"),
    (8, False, 409, "disallowed_by_rules"),
    (7, True, 409, "browser_unavailable"),
])
def test_api_open_errors(api, company_id, shut_down, status, code):
    api.sessions.browser.closed = shut_down
    response = api.client.post(f"/api/signin/{company_id}/open")
    assert (response.status_code, response.get_json()["code"]) == (status, code)


def test_api_resume_waiting_and_report(api):
    add(api, "a", S.NEEDS_SIGNIN)
    add(api, "b", S.NEEDS_SIGNIN)
    body = api.client.get("/api/signin/waiting?limit=1").get_json()
    assert body["total"] == 2
    assert body["items"][0]["state"] == "needs_signin" and body["items"][0]["reason"]
    assert api.client.post("/api/signin/99/resume").status_code == 404
    assert api.client.post("/api/signin/7/resume").get_json() == {"resumed": 2}
    assert api.client.get("/api/signin/waiting").get_json() == {"items": [], "total": 0}
    assert api.client.get("/api/signin/report").get_json() == {"items": [{"company_id": 7}]}


# -- the screen ---------------------------------------------------------------

def waiting(item_id, company_id=7, name="Example"):
    return {"id": item_id, "company_id": company_id, "company": name,
            "title": f"Role {item_id}", "state": "needs_signin"}


def open_queue(page, items, *, locale="en", **extra):
    api = {"GET /api/signin/waiting": lambda _: {"items": list(items), "total": len(items)},
           **extra}
    calls = open_ui(page, api, locale=locale)
    show_screen(page, "queue")
    return calls


def posts(calls):
    return [c[1] for c in calls if c[0] == "POST"]


def root(page):
    return page.locator("#needs-signin-root")


def test_screen_is_hidden_when_nothing_waits(ui_page):
    open_queue(ui_page, [])
    ui_page.locator(".ready-queue-empty").wait_for()
    assert root(ui_page).is_hidden()


def test_screen_groups_by_company_and_acts(ui_page):
    items = [waiting(1), waiting(2), waiting(3, 8, "Other")]

    def dismiss(_):
        items.pop(1)
        return {}

    def resume(_):
        items[:] = [i for i in items if i["company_id"] != 7]
        return {"resumed": 1}

    calls = open_queue(ui_page, items, **{
        "POST /api/signin/7/open": (202, {"success": True}),
        "POST /api/signin/7/resume": resume,
        "POST /api/queue/2/dismiss": dismiss})
    root(ui_page).locator("section").nth(1).wait_for()
    assert ui_page.locator(".ready-queue-empty").is_hidden()
    first = root(ui_page).locator("section").nth(0)
    assert first.locator("h4").inner_text() == "Example"
    assert first.locator("li").count() == 2
    ui_page.locator("#screen-queue-status").filter(
        has_text="3 applications are waiting for sign-in.").wait_for()

    with ui_page.expect_response("**/api/signin/7/open"):
        first.get_by_role("button", name="Sign in", exact=True).press("Enter")

    ui_page.once("dialog", lambda d: d.accept())
    first.locator("li").nth(1).get_by_role("button", name="Dismiss").click()
    ui_page.wait_for_function(
        "document.querySelectorAll('#needs-signin-root li').length === 2")

    first.get_by_role("button", name="I have signed in").click()
    ui_page.wait_for_function(
        "document.querySelectorAll('#needs-signin-root section').length === 1")
    assert posts(calls) == [
        "/api/signin/7/open", "/api/queue/2/dismiss", "/api/signin/7/resume"]
    # Focus did not fall to the page body when the company's buttons went away.
    assert ui_page.evaluate(
        "document.getElementById('needs-signin-root').contains(document.activeElement)")


def test_screen_reports_failures_and_keeps_focus_across_refreshes(ui_page):
    open_queue(ui_page, [waiting(1)], **{"POST /api/signin/7/open": (
        409, {"error": "The browser is not available.", "code": "browser_unavailable"})})
    sign_in = root(ui_page).get_by_role("button", name="Sign in", exact=True)
    sign_in.click()
    message = root(ui_page).locator("section p")
    message.filter(has_text="The browser is not available.").wait_for()

    sign_in.focus()
    with ui_page.expect_response("**/api/signin/waiting*"):
        emit(ui_page, "queue_updated", {"id": None, "state": None})
    assert sign_in.evaluate("node => node === document.activeElement")

    emit(ui_page, "signin_updated",
         {"company_id": 7, "status": "no_session", "error": "page_closed"})
    ui_page.wait_for_function(
        "!document.querySelector('#needs-signin-root section p')"
        ".textContent.includes('not available')")


def test_screen_is_translated(ui_page):
    open_queue(ui_page, [waiting(1)], locale="es")
    root(ui_page).get_by_role("button", name="Ya inicié sesión").wait_for()
    assert root(ui_page).locator("h3").inner_text() == "Esperando inicio de sesión"
