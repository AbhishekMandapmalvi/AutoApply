"""Session status per employer (#182). The pages are invented: they prove the
logic and the safety rules, not that real Workday pages are recognised."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from applyflow import session_status
from applyflow.browser_session import BrowserClosed, BrowserError, BrowserSession
from applyflow.models import SessionState
from applyflow.session_status import SessionSpan, SessionStatusService
from core.clock import FakeClock
from core.events import EventBus
from core.request_guard import DisallowedByRules
from db.database import Database
from db.errors import NotFound
from tests.real_fixtures import load_fixture

PAGES = Path(__file__).parent / "fixtures" / "synthetic" / "workday_session"
URL = "https://tenant.wd0.myworkdayjobs.com/site/"
SECRET = "Zq9-typed-by-the-owner"
_PATIENCE = 90


class Watchlist:
    def __init__(self, *companies):
        self.companies = {c.id: c for c in companies}

    def get(self, company_id):
        if company_id not in self.companies:
            raise NotFound(f"company {company_id}")
        return self.companies[company_id]

    def list_all(self):
        return list(self.companies.values())


def company(company_id=1, url=URL, status="supported", needs_sign_in=True):
    return SimpleNamespace(id=company_id, name="Example", careers_url=url, board_id=None,
                           platform="workday", status=status, needs_sign_in=needs_sign_in)


class Guard:
    def __init__(self, refuse=None):
        self.refuse, self.calls = refuse, []

    def require(self, url):
        self.calls.append(("require", url))
        if self.refuse:
            raise self.refuse

    def wait_turn(self, url):
        self.calls.append(("wait_turn", url))


class SignInPage:
    """Only what the app may do on a sign-in page. Anything else (reading a value,
    text, markup or picture; clicking; typing) is an AttributeError."""

    __slots__ = ("script", "url", "log")

    def __init__(self, script):
        self.script, self.url, self.log = list(script), "about:blank", []

    def bring_to_front(self):
        self.log.append("front")

    def goto(self, url, *, wait_until, timeout):
        self.log.append("goto")
        self.url = url

    def locator(self, selector):
        css = selector.removesuffix(" >> visible=true")
        assert css != selector, "only visible elements count"
        seen = self.script[0]
        found = {
            "out": css == 'input[type="password"]',
            "in": css == '[data-automation-id="utilityButtonSignOut"]',
            "none": False,
        }[seen]
        return SimpleNamespace(count=lambda: int(found))


class FakeBrowser:
    """Each look at the tab moves the page to its next scripted state; when the
    script runs out the tab counts as closed."""

    closed = False

    def __init__(self, *script, error=None):
        self.page, self.error, self.looks = SignInPage(script or ["none"]), error, 0

    def run_tab(self, name, fn, *, timeout=0.0, reopen=True):
        assert name == "signin" and timeout >= 200
        if self.error:
            raise self.error
        if not reopen:
            if not self.page.script:
                raise BrowserClosed("closed")
            self.looks += 1
            try:
                return fn(self.page)
            finally:
                self.page.script.pop(0)
        return fn(self.page)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with sqlite3.connect(path) as conn:
        for company_id in (1, 2):
            conn.execute(
                "INSERT INTO watched_companies (id, name, created_at, updated_at)"
                " VALUES (?, ?, 'x', 'x')", (company_id, f"c{company_id}"))
    return path


def make(db_path, browser=None, guard=None, companies=None):
    bus, clock = EventBus(), FakeClock()
    service = SessionStatusService(
        db_path, browser or FakeBrowser(), Watchlist(*(companies or [company()])),
        guard or Guard(), bus, clock=clock)
    return service, bus, clock


def events(bus):
    return [payload for topic, payload in bus.drain() if topic == "signin_updated"]


def sign_in(service, company_id=1):
    service.open_sign_in(company_id)
    service._thread.join(_PATIENCE)
    assert not service._thread.is_alive()


# -- record ------------------------------------------------------------------

def test_no_row_is_no_session(db_path):
    service, _, _ = make(db_path)
    assert service.get(1).state == SessionState.NO_SESSION
    assert service.get(1).checked_at is None
    assert service.history(1) == []


def test_lifetime_is_recorded(db_path):
    service, bus, clock = make(db_path)
    service.record(1, SessionState.SIGNED_IN)
    clock.advance(3600)
    service.record(1, SessionState.SIGNED_IN)
    clock.advance(3600)
    status = service.record(1, SessionState.NO_SESSION)
    assert status.state == SessionState.EXPIRED
    assert (status.first_seen_at, status.expired_at) == (
        "2026-01-01T00:00:00Z", "2026-01-01T02:00:00Z")
    assert service.history(1) == [SessionSpan(
        "2026-01-01T00:00:00Z", "2026-01-01T01:00:00Z", "2026-01-01T02:00:00Z")]
    assert service.get(1) == status
    assert events(bus)[-1] == {"company_id": 1, "status": "expired"}

    clock.advance(3600)
    service.record(1, SessionState.EXPIRED)        # already closed: nothing moves
    assert service.get(1).expired_at == "2026-01-01T02:00:00Z"
    again = service.record(1, SessionState.SIGNED_IN)
    assert again.state == SessionState.SIGNED_IN and again.expired_at is None
    assert [s.expired_at for s in service.history(1)] == ["2026-01-01T02:00:00Z", None]


def test_signed_out_without_a_session_is_no_session(db_path):
    service, _, _ = make(db_path)
    assert service.record(1, SessionState.NO_SESSION).state == SessionState.NO_SESSION
    assert service.history(1) == []


@pytest.mark.parametrize("before", [None, SessionState.SIGNED_IN, SessionState.NO_SESSION])
def test_unknown_changes_only_checked_at(db_path, before):
    service, _, clock = make(db_path)
    if before:
        service.record(1, before)
    state, spans = service.get(1).state, service.history(1)
    clock.advance(60)
    after = service.record(1, SessionState.UNKNOWN)
    assert (after.state, service.history(1)) == (state, spans)
    assert after.checked_at == "2026-01-01T00:01:00Z"


def test_unreadable_history_is_replaced(db_path, caplog):
    service, _, _ = make(db_path)
    service.record(1, SessionState.SIGNED_IN)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE account_sessions SET history_json = '{'")
    assert service.history(1) == []
    assert "unreadable" in caplog.text


def test_missing_company(db_path):
    service, _, _ = make(db_path)
    for call in (service.get, service.history, service.open_sign_in,
                 lambda i: service.record(i, SessionState.SIGNED_IN)):
        with pytest.raises(NotFound):
            call(9)


def test_list_all_is_the_companies_needing_sign_in(db_path):
    service, _, _ = make(db_path, companies=[company(1), company(2, needs_sign_in=False)])
    assert [s.company_id for s in service.list_all()] == [1]


# -- classify ----------------------------------------------------------------

def test_classify_reads_only_presence(db_path):
    service, _, _ = make(db_path)
    for seen, state in (("out", SessionState.NO_SESSION), ("in", SessionState.SIGNED_IN),
                        ("none", SessionState.UNKNOWN)):
        assert service.classify(SignInPage([seen]), "workday") == state
    assert service.classify(SignInPage(["in"]), "greenhouse") == SessionState.UNKNOWN


# -- the sign-in watch ---------------------------------------------------------

def test_open_checks_the_rules_then_records_signed_in(db_path):
    browser, guard = FakeBrowser("out", "none", "in", "in"), Guard()
    service, bus, _ = make(db_path, browser, guard)
    sign_in(service)
    assert guard.calls == [("require", URL), ("wait_turn", URL)]
    assert browser.page.log == ["front", "goto"]        # navigates once, then only looks
    assert service.get(1).state == SessionState.SIGNED_IN
    assert browser.looks == 3                           # stops watching at once
    assert events(bus) == [{"company_id": 1, "status": "signed_in"}]


def test_signed_out_must_last_and_is_recorded_once(db_path):
    service, bus, _ = make(db_path, FakeBrowser(*["out"] * 30))
    sign_in(service)
    assert events(bus) == [{"company_id": 1, "status": "no_session"}]


def test_brief_signed_out_is_not_recorded(db_path):
    service, bus, _ = make(db_path, FakeBrowser(*["out", "out", "out", "none"] * 4))
    sign_in(service)
    assert events(bus) == []


def test_other_hosts_are_not_looked_into(db_path):
    class Elsewhere(FakeBrowser):
        def run_tab(self, name, fn, *, timeout=0.0, reopen=True):
            if not reopen:
                self.page.url = "https://sso.example.org/login"
            return super().run_tab(name, fn, timeout=timeout, reopen=reopen)

    service, bus, _ = make(db_path, Elsewhere("in", "in"))
    sign_in(service)
    assert events(bus) == []


def test_watch_ends_after_fifteen_minutes(db_path):
    browser = FakeBrowser(*["none"] * 1000)
    service, _, clock = make(db_path, browser)
    sign_in(service)
    assert browser.looks == 450
    assert clock.monotonic() == 900


def test_unreadable_page_is_tried_again_without_logging_the_message(db_path, caplog):
    class Navigating(FakeBrowser):
        def run_tab(self, name, fn, *, timeout=0.0, reopen=True):
            if not reopen and self.looks == 0:
                self.looks += 1
                raise RuntimeError(SECRET)
            return super().run_tab(name, fn, timeout=timeout, reopen=reopen)

    caplog.set_level(logging.DEBUG)
    service, _, _ = make(db_path, Navigating("in"))
    sign_in(service)
    assert service.get(1).state == SessionState.SIGNED_IN
    assert SECRET not in caplog.text


@pytest.mark.parametrize("guard,browser,code", [
    (Guard(DisallowedByRules("no")), None, "disallowed_by_rules"),
    (None, FakeBrowser(error=BrowserError("x")), "browser_unavailable"),
    (None, FakeBrowser(error=RuntimeError(SECRET)), "request_failed"),
])
def test_failures_are_published(db_path, caplog, guard, browser, code):
    service, bus, _ = make(db_path, browser, guard)
    sign_in(service)
    assert events(bus) == [{"company_id": 1, "status": "no_session", "error": code}]
    assert SECRET not in caplog.text


def test_closed_tab_records_nothing(db_path):
    service, bus, _ = make(db_path, FakeBrowser("none"))
    sign_in(service)
    assert events(bus) == []
    assert service.get(1).checked_at is None


def test_company_without_an_address(db_path):
    service, bus, _ = make(db_path, companies=[company(url=None)])
    sign_in(service)
    assert events(bus)[0]["error"] == "request_failed"


def test_refused_company_and_shut_down_browser(db_path):
    service, _, _ = make(db_path, companies=[company(status="not_monitored_rules")])
    with pytest.raises(DisallowedByRules):
        service.open_sign_in(1)
    browser = FakeBrowser()
    browser.closed = True
    service, _, _ = make(db_path, browser)
    with pytest.raises(BrowserError):
        service.open_sign_in(1)
    assert service.guard.calls == []


def test_newer_sign_in_ends_the_older(db_path):
    entered, release = threading.Event(), threading.Event()

    class SlowGuard(Guard):
        def wait_turn(self, url):
            if "first" in url:
                entered.set()
                release.wait(_PATIENCE)

    browser = FakeBrowser("in")
    visited = []
    browser.page = type("P", (), {
        "url": "about:blank", "script": ["in"],
        "bring_to_front": lambda self: None,
        "goto": lambda self, url, **k: (visited.append(url), setattr(self, "url", url)),
        "locator": lambda self, s: SimpleNamespace(count=lambda: int("SignOut" in s)),
    })()
    service, bus, _ = make(db_path, browser, SlowGuard(), [
        company(1, "https://first.example/"), company(2, "https://second.example/")])
    service.open_sign_in(1)
    older = service._thread
    assert entered.wait(_PATIENCE)
    sign_in(service, 2)
    release.set()
    older.join(_PATIENCE)
    assert visited == ["https://second.example/"]
    assert [e["company_id"] for e in events(bus)] == [2]


# -- real browser: two tabs, and what is typed stays in the page ----------------

class _Pages(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.strip("/") or "sign_in"
        if name == "application":
            body = b"<form><input id='name'><button type='button'>Submit</button></form>"
        else:
            body = (PAGES / f"{name}.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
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


def _wait_until(condition):
    deadline = time.monotonic() + _PATIENCE
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.05)


@pytest.mark.parametrize("page_name,state", [
    ("sign_in", SessionState.NO_SESSION),
    ("signed_in", SessionState.SIGNED_IN),
    ("other", SessionState.UNKNOWN),
])
def test_classify_synthetic_pages(real_browser, db_path, site, page_name, state):
    service, _, _ = make(db_path, real_browser)

    def look(page):
        page.goto(site + page_name)
        return service.classify(page, "workday")

    assert real_browser.run(look) == state


@pytest.mark.parametrize("name,state", [
    ("page_signed_out", SessionState.NO_SESSION),
    ("page_signed_in", SessionState.SIGNED_IN),
])
def test_classify_owner_saved_pages(real_browser, db_path, name, state):
    try:
        html = load_fixture("workday", name)
    except LookupError:
        pytest.skip("the owner has not saved this page")
    service, _, _ = make(db_path, real_browser)

    def look(page):
        page.set_content(html)
        return service.classify(page, "workday")

    assert real_browser.run(look) == state


def test_typed_text_is_never_logged_or_stored_and_the_form_is_untouched(
        real_browser, db_path, site, caplog, monkeypatch):
    monkeypatch.setattr(session_status, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(session_status, "SIGNED_OUT_SECONDS", 0.2)
    caplog.set_level(logging.DEBUG)

    def fill_application(page):
        page.goto(site + "application")
        page.fill("#name", "Ada")
        page.evaluate("window.marker = 'same document'")
        return page

    form = real_browser.run(fill_application)
    bus = EventBus()
    service = SessionStatusService(
        db_path, real_browser, Watchlist(company(url=site)), Guard(), bus)
    service.open_sign_in(1)
    _wait_until(lambda: service.get(1).checked_at is not None)      # signed out seen

    def owner_types(page):
        page.fill("#email", SECRET + "@example.test")
        page.fill("#password", SECRET)
        page.wait_for_timeout(300)                  # several looks while it is typed
        return page is form, len(page.context.pages)

    assert real_browser.run_tab("signin", owner_types, reopen=False) == (False, 2)
    real_browser.run_tab(
        "signin", lambda page: page.goto(site + "signed_in"), reopen=False)
    service._thread.join(_PATIENCE)

    assert service.get(1).state == SessionState.SIGNED_IN
    assert real_browser.run(lambda page: (
        page is form, page.url, page.input_value("#name"), page.evaluate("window.marker"),
    ), reopen=False) == (True, site + "application", "Ada", "same document")
    assert SECRET not in caplog.text
    assert SECRET not in repr(bus.drain())
    for path in db_path.parent.glob("t.db*"):
        assert SECRET.encode() not in path.read_bytes()
    with sqlite3.connect(db_path) as conn:
        assert SECRET not in "\n".join(conn.iterdump())
