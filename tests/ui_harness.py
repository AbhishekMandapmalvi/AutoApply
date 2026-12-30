"""Headless UI harness for screen tests (SAD-TASK-032 section 8).

The real template and ``static/`` files are served to a Playwright page under
``http://ui.test/`` by route interception: no server, no network, no app import.

    # ruff: noqa: F401, F811  (file-level: imported fixtures are used as parameters)
    from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

    def test_list(ui_page):
        calls = open_ui(ui_page, {"GET /api/watchlist": []})
        show_screen(ui_page, "watchlist")
        ...
        emit(ui_page, "watchlist_updated", {"company_id": 1, "status": "supported"})
        assert ("GET", "/api/watchlist", None) in calls

``api`` maps ``"METHOD /path"`` to the JSON answer. A key with a query string wins
over one without. A value may be a ``(status, body)`` tuple, ``bytes`` (served as
image/png) or a callable ``(body) -> value``. Anything not listed answers ``{}``.
The dict is read on every request, so a test may change it after opening.

Install ``page.clock`` before ``open_ui`` to control the polling timers.
Tests skip when Playwright or a browser is not installed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "http://ui.test"

_TYPES = {
    ".js": "application/javascript", ".css": "text/css", ".json": "application/json",
    ".png": "image/png", ".ico": "image/x-icon", ".svg": "image/svg+xml",
}

# Stands in for the Socket.IO CDN script: connects at once, fired by emit().
_SOCKET_STUB = """
window.io = () => {
  const handlers = {};
  const fire = (name, data) => (handlers[name] || []).forEach(f => f(data));
  window.__uiSocket = { fire };
  setTimeout(() => fire('connect'), 0);
  return { on(name, f) { (handlers[name] = handlers[name] || []).push(f); }, emit() {} };
};
"""
_CHART_STUB = "window.Chart = class { destroy() {} update() {} };"

# Existing screens expect lists from these.
_DEFAULTS: dict[str, object] = {"GET /api/applications": []}


def _launch(playwright):
    errors = []
    for options in ({}, {"channel": "chrome"}):
        try:
            return playwright.chromium.launch(headless=True, **options)
        except Exception as e:
            errors.append(str(e).splitlines()[0])
    pytest.skip(f"No browser available for UI tests: {errors}")


@pytest.fixture(scope="module")
def ui_browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        yield browser
        browser.close()


@pytest.fixture
def ui_page(ui_browser):
    context = ui_browser.new_context(viewport={"width": 1280, "height": 900})
    page = context.new_page()
    page.set_default_timeout(10_000)
    yield page
    context.close()


def render_index() -> str:
    env = Environment(loader=FileSystemLoader(str(ROOT / "templates")), autoescape=True)
    page = env.get_template("index.html").render(api_token="ui-test-token")
    # CDN scripts are replaced by stubs here, which their real hashes would refuse.
    return re.sub(r' (?:integrity|crossorigin)="[^"]*"', "", page)


def _answer(route, value) -> None:
    status = 200
    if isinstance(value, tuple):
        status, value = value
    if isinstance(value, bytes):
        route.fulfill(status=status, body=value, content_type="image/png")
    else:
        route.fulfill(status=status, body=json.dumps(value), content_type="application/json")


def _serve_static(route, path: str) -> None:
    static = (ROOT / "static").resolve()
    target = (ROOT / path.lstrip("/")).resolve()
    if not target.is_relative_to(static) or not target.is_file():
        route.fulfill(status=404, body="")
        return
    route.fulfill(
        status=200, body=target.read_bytes(),
        content_type=_TYPES.get(target.suffix, "application/octet-stream"),
    )


def open_ui(page, api: dict[str, object], *, locale: str = "en") -> list[tuple[str, str, object]]:
    """Open the dashboard and return the live list of API requests it makes, each
    ``(method, path with query, JSON body or None)``."""
    requests: list[tuple[str, str, object]] = []

    def handle(route) -> None:
        request = route.request
        url = urlsplit(request.url)
        if f"{url.scheme}://{url.netloc}" != ORIGIN:
            if "socket.io" in url.path:
                route.fulfill(body=_SOCKET_STUB, content_type="application/javascript")
            elif "chart" in url.path.lower():
                route.fulfill(body=_CHART_STUB, content_type="application/javascript")
            else:
                route.abort()
            return
        path = unquote(url.path)
        if path == "/":
            route.fulfill(body=render_index(), content_type="text/html; charset=utf-8")
        elif path.startswith("/static/"):
            _serve_static(route, path)
        elif path.startswith("/api/"):
            full = f"{path}?{url.query}" if url.query else path
            try:
                body = request.post_data_json
            except Exception:  # not JSON (a file upload)
                body = request.post_data_buffer
            requests.append((request.method, full, body))
            for key in (f"{request.method} {full}", f"{request.method} {path}"):
                if key in api:
                    value = api[key]
                    break
            else:
                value = _DEFAULTS.get(f"{request.method} {path}", {})
            _answer(route, value(body) if callable(value) else value)
        else:
            route.fulfill(status=404, body="")

    page.route("**/*", handle)
    page.add_init_script(f"localStorage.setItem('autoapply_locale', {json.dumps(locale)});")
    page.goto(ORIGIN + "/")
    page.wait_for_selector("html[data-screens-ready]")
    page.wait_for_selector("#navbar:not(.hidden), #wizard-overlay:not(.hidden)")
    return requests


# The second view of a tab -> that tab (#244).
_SECOND_VIEWS = {"watchlist": "postings", "resume": "stored-info"}


def show_screen(page, name: str) -> None:
    """Open a screen the way the owner does: its tab, then its view."""
    tab = page.locator(f'#navbar [data-screen="{_SECOND_VIEWS.get(name, name)}"]')
    if tab.count():
        tab.click()
        if name in _SECOND_VIEWS:
            page.click(f'#view-switch [data-screen="{name}"]')
    else:                          # not in the menu
        page.evaluate("name => window.showScreen(name)", name)
    page.wait_for_selector(f"#screen-{name}:not(.hidden)")


def emit(page, name: str, payload: object) -> None:
    """Fire a server socket event in the page."""
    page.evaluate("([n, p]) => window.__uiSocket.fire(n, p)", [name, payload])
