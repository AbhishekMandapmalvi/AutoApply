"""BrowserSession against a real headless browser and locally served pages (#157)."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from applyflow import browser_session
from applyflow.browser_session import BrowserClosed, BrowserError, BrowserSession

_FORM = b"""<!doctype html><title>Fixture form</title>
<form><label>Name <input id="name"></label><button type="button">Submit</button></form>"""


class _Pages(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Set-Cookie", "signed_in=yes; Max-Age=3600; Path=/")
        self.end_headers()
        self.wfile.write(_FORM)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/form"
    server.shutdown()
    server.server_close()


# Starting and closing a browser is slow on a busy machine, so the tests share one
# session and only start another where the restart is what is being tested.
_PATIENCE = 90


@pytest.fixture(scope="module")
def profile(tmp_path_factory):
    return tmp_path_factory.mktemp("profile")


@pytest.fixture(scope="module")
def session(profile):
    browser = BrowserSession(profile, headless=True)
    try:
        browser.run(lambda page: None)
    except BrowserError as e:
        browser.close()
        pytest.skip(f"No browser available: {e.__cause__}")
    yield browser
    browser.close()


@pytest.fixture
def threads_only(tmp_path, monkeypatch):
    """A session whose jobs need no page: for the thread's own behaviour."""
    monkeypatch.setattr(BrowserSession, "_ready_page", lambda self, reopen: None)
    browser = BrowserSession(tmp_path / "profile", headless=True)
    yield browser
    browser.close()


def _wait_until(condition):
    deadline = time.monotonic() + _PATIENCE
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.05)


def _fill(page, url, value="Ada"):
    page.goto(url)
    page.fill("#name", value)
    return page.input_value("#name")


def _thread_of(browser):
    return browser.run(lambda page: threading.current_thread())


def test_construction_has_no_side_effects(tmp_path):
    browser = BrowserSession(tmp_path / "profile", headless=True)
    assert not browser.is_open()
    browser.close()
    browser.close()
    assert not (tmp_path / "profile").exists()


def test_reopen_false_never_starts_a_browser(tmp_path):
    browser = BrowserSession(tmp_path / "profile", headless=True)
    try:
        with pytest.raises(BrowserClosed):
            browser.run(lambda page: None, reopen=False)
        assert not (tmp_path / "profile").exists()
    finally:
        browser.close()


def test_launch_failure_uses_the_data_dir_and_is_browser_unavailable(
        mock_data_dir, monkeypatch):
    monkeypatch.setattr(browser_session, "find_system_chrome",
                        lambda: str(mock_data_dir / "no-such-browser"))
    browser = BrowserSession(headless=True)
    try:
        with pytest.raises(BrowserError) as caught:
            browser.run(lambda page: None)
        assert caught.value.code == "browser_unavailable"
        assert not browser.is_open()
        assert (mock_data_dir / "browser_profile").is_dir()
    finally:
        browser.close()


def test_run_inside_run_is_refused(threads_only):
    with pytest.raises(BrowserError):
        threads_only.run(lambda page: threads_only.run(lambda inner: None))


def test_close_from_inside_a_job(threads_only):
    thread = _thread_of(threads_only)
    threads_only.run(lambda page: threads_only.close())
    thread.join(_PATIENCE)
    assert not thread.is_alive()


def test_timeout_drops_the_waiting_job(threads_only):
    started, release, ran = threading.Event(), threading.Event(), []

    def slow(page):
        started.set()
        release.wait(_PATIENCE)

    first = threading.Thread(target=lambda: threads_only.run(slow))
    first.start()
    assert started.wait(_PATIENCE)
    with pytest.raises(BrowserError):
        threads_only.run(lambda page: ran.append(1), timeout=0.1)
    release.set()
    first.join(_PATIENCE)
    threads_only.run(lambda page: None)
    assert ran == []


def test_close_does_not_wait_for_a_stuck_job(threads_only, monkeypatch):
    monkeypatch.setattr(browser_session, "_CLOSE_TIMEOUT_SECONDS", 0.2)
    started, release, errors = threading.Event(), threading.Event(), []

    def stuck(page):
        started.set()
        release.wait(_PATIENCE)

    def caller():
        try:
            threads_only.run(stuck)
        except BrowserError as e:
            errors.append(e)

    waiting = threading.Thread(target=caller)
    waiting.start()
    assert started.wait(_PATIENCE)
    threads_only.close()
    waiting.join(_PATIENCE)
    release.set()
    assert len(errors) == 1


def test_runs_on_one_thread_with_one_page(session, site):
    assert session.run(lambda page: _fill(page, site)) == "Ada"
    first = session.run(lambda page: (page, threading.get_ident(), len(page.context.pages)))
    second = session.run(lambda page: (page, threading.get_ident(), len(page.context.pages)))
    assert first == second
    assert first[1] != threading.get_ident()
    assert first[2] == 1
    assert session.is_open()


def test_automation_is_not_hidden(session, site):
    session.run(lambda page: page.goto(site))
    assert session.run(lambda page: page.evaluate("navigator.webdriver")) is True


def test_exceptions_from_fn_propagate(session, site):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    def boom(page):
        raise ValueError("boom")

    def missing(page):
        page.goto(site)
        page.click("#nothing", timeout=200)

    with pytest.raises(ValueError, match="boom"):
        session.run(boom)
    with pytest.raises(PlaywrightTimeout):
        session.run(missing)
    assert session.is_open()


def test_page_closed_during_a_job_raises_browser_closed(session, site):
    def closed_under_us(page):
        page.goto(site)
        page.close()
        page.fill("#name", "x")

    with pytest.raises(BrowserClosed) as caught:
        session.run(closed_under_us)
    assert caught.value.code == "page_closed"
    assert session.run(lambda page: _fill(page, site)) == "Ada"


def test_page_closed_while_idle_is_noticed(tmp_path, site):
    def close_soon(page):
        # Chromium lets a script close only a window that has no history.
        page.evaluate("setTimeout(() => window.close(), 100)")

    session = BrowserSession(tmp_path / "profile", headless=True)  # untouched first page
    session.run(close_soon)
    _wait_until(lambda: not session.is_open())
    with pytest.raises(BrowserClosed):
        session.run(lambda page: page.title(), reopen=False)
    assert session.run(lambda page: _fill(page, site)) == "Ada"
    session.close()


@pytest.mark.parametrize("method", ["Browser.close", "Browser.crash"])
def test_recovers_when_the_browser_is_closed_or_crashes(session, site, method):
    def lose_browser(page):
        page.goto(site)
        page.context.new_cdp_session(page).send(method)
        page.wait_for_selector("#never", timeout=_PATIENCE * 1000)

    with pytest.raises(BrowserClosed):
        session.run(lose_browser)
    with pytest.raises(BrowserClosed):
        session.run(lambda page: page.title(), reopen=False)
    assert session.run(lambda page: _fill(page, site)) == "Ada"


def test_close_shuts_down_and_sign_ins_survive(session, profile, site):
    session.run(lambda page: page.goto(site))
    thread = _thread_of(session)
    session.close()
    session.close()
    thread.join(_PATIENCE)
    assert not thread.is_alive()
    assert not session.is_open()
    with pytest.raises(BrowserError):
        session.run(lambda page: None)

    restarted = BrowserSession(profile, headless=True)
    try:
        cookies = restarted.run(lambda page: page.context.cookies())
        assert [c["name"] for c in cookies] == ["signed_in"]
    finally:
        restarted.close()


# -- a second tab (#182) -------------------------------------------------------

@pytest.fixture
def tabbed(tmp_path):
    browser = BrowserSession(tmp_path / "profile", headless=True)
    try:
        browser.run_tab("probe", lambda page: None)
    except BrowserError as e:
        browser.close()
        pytest.skip(f"No browser available: {e.__cause__}")
    yield browser
    browser.close()


def test_tab_is_a_second_page_and_leaves_the_first_alone(tabbed, site):
    # A tab that started the browser must not look like a form run() had open.
    assert not tabbed.is_open()
    with pytest.raises(BrowserClosed):
        tabbed.run(lambda page: None, reopen=False)

    assert tabbed.run(lambda page: _fill(page, site)) == "Ada"
    main = tabbed.run(lambda page: page)
    tab = tabbed.run_tab("signin", lambda page: (page.goto(site), page)[1])
    assert tab is not main
    assert tabbed.run_tab("signin", lambda page: page, reopen=False) is tab
    assert tabbed.run(lambda page: (page is main, page.input_value("#name"))) == (True, "Ada")

    tabbed.run_tab("signin", lambda page: page.close())
    with pytest.raises(BrowserClosed):
        tabbed.run_tab("signin", lambda page: None, reopen=False)
    assert tabbed.run(lambda page: page.input_value("#name"), reopen=False) == "Ada"
    assert tabbed.run_tab("signin", lambda page: page is not tab)


def test_closing_the_first_page_leaves_the_tab(tabbed, site):
    tabbed.run(lambda page: page.goto(site))
    tab = tabbed.run_tab("signin", lambda page: page)
    tabbed.run(lambda page: page.close())
    with pytest.raises(BrowserClosed):
        tabbed.run(lambda page: None, reopen=False)
    assert tabbed.run_tab("signin", lambda page: page, reopen=False) is tab
    assert tabbed.run(lambda page: _fill(page, site)) == "Ada"


def test_tab_errors(tabbed, site):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    with pytest.raises(BrowserClosed):
        tabbed.run_tab("never", lambda page: None, reopen=False)

    def missing(page):
        page.goto(site)
        page.click("#nothing", timeout=200)

    with pytest.raises(PlaywrightTimeout):      # not taken for a closed page
        tabbed.run_tab("signin", missing)

    def closed_under_us(page):
        page.close()
        page.fill("#name", "x")

    with pytest.raises(BrowserClosed):
        tabbed.run_tab("signin", closed_under_us)


def test_run_brings_its_page_forward_only_when_opening_one(tmp_path, monkeypatch):
    seen = []

    class Page:
        def bring_to_front(self):
            seen.append("front")

        def is_closed(self):
            return False

    browser = BrowserSession(tmp_path / "profile", headless=True)
    monkeypatch.setattr(browser, "_check_alive", lambda: None)
    browser._page = Page()
    browser.run(lambda page: None)
    assert seen == []                       # no tab has ever been opened
    browser._had_tab = True
    browser.run(lambda page: None, reopen=False)
    assert seen == []                       # polling never takes the focus
    browser.run(lambda page: None)
    assert seen == ["front"]
    browser._page = None
    browser.close()


def test_closed_property(tmp_path):
    browser = BrowserSession(tmp_path / "profile", headless=True)
    assert not browser.closed
    browser.close()
    assert browser.closed
    with pytest.raises(BrowserError):
        browser.run_tab("signin", lambda page: None)
