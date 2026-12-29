"""The real application with only its outermost edges faked (#168, #171, #174).

``build_services()`` wires everything. Faked here:

* the request guard's transport and DNS (:class:`Web`, serving saved responses),
* the clock (``FakeClock``),
* the website seen by the two browsers (Playwright interception).

The user's home is a temporary folder, and opening a connection to anything but
the loopback address fails, so a request that went around the guard is an error.
"""

from __future__ import annotations

import functools
import json
import re
import socket
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

import pytest

import app as app_module
import app_services
import app_state
from applyflow.browser_session import BrowserSession
from config import settings
from core.clock import FakeClock
from core.request_guard import USER_AGENT, RequestGuard
from tests.real_fixtures import load_fixture

APP_ORIGIN = "http://app.test"
RESUME_BYTES = b"%PDF-1.4\n% a small saved resume\n%%EOF\n"
START = datetime(2026, 12, 28, 8, 0, tzinfo=UTC)


class Web:
    """The transport: URL -> (status, body) or an exception. Records every request."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.pages: dict[str, tuple[int, bytes]] = {}
        self.requests: list[tuple[str, float]] = []
        self.unexpected: list[str] = []
        for host, fixture in (
            ("boards-api.greenhouse.io", ("greenhouse", "robots_api")),
            ("job-boards.greenhouse.io", ("greenhouse", "robots_job_boards")),
            ("api.ashbyhq.com", ("ashby", "robots_api")),
            ("api.lever.co", ("lever", "robots_api")),
        ):
            status = 401 if host == "api.ashbyhq.com" else 200
            self.serve(f"https://{host}/robots.txt", load_fixture(*fixture), status)

    def serve(self, url: str, body, status: int = 200) -> None:
        if not isinstance(body, (str, bytes)):
            body = json.dumps(body)
        self.pages[url] = (status, body.encode() if isinstance(body, str) else body)

    def __call__(self, url, headers, timeout, max_bytes):
        assert headers.get("User-Agent") == USER_AGENT
        self.requests.append((url, self.clock.monotonic()))
        if url not in self.pages:
            self.unexpected.append(url)
            return 404, {"content-type": "text/plain"}, b"not found"
        status, body = self.pages[url]
        kind = "text/plain" if url.endswith("robots.txt") else "application/json"
        return status, {"content-type": kind}, body

    def urls(self) -> list[str]:
        return [url for url, _ in self.requests]


class Site:
    """The website as the preparation browser sees it."""

    def __init__(self) -> None:
        self.pages: dict[str, str] = {}
        self.visits: list[tuple[str, str]] = []
        self.blocked: list[str] = []

    def handle(self, route) -> None:
        request = route.request
        url = request.url
        self.visits.append((request.method, url))
        if url in self.pages:
            route.fulfill(status=200, body=self.pages[url],
                          content_type="text/html; charset=utf-8")
        else:
            self.blocked.append(url)
            route.abort()


class LocalBrowser(BrowserSession):
    """The real session, headless, with every request answered by ``site``."""

    site: Site

    def _launch(self):
        page = super()._launch()
        self._context.route("**/*", self.site.handle)
        return page


@pytest.fixture
def no_network(monkeypatch):
    attempts: list[object] = []
    real_connect = socket.socket.connect
    real_resolve = socket.getaddrinfo

    def local(host) -> bool:
        return host in (None, "localhost", "::1") or str(host).startswith("127.")

    def connect(self, address):
        if isinstance(address, tuple) and not local(address[0]):
            attempts.append(address)
            raise OSError("network is off in this test")
        return real_connect(self, address)

    def resolve(host, *args, **kwargs):
        if not local(host):
            attempts.append(host)
            raise OSError("network is off in this test")
        return real_resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    yield attempts
    assert not attempts, f"something went around the request guard: {attempts}"


class World:
    """One running application on a temporary home."""

    def __init__(self, home, monkeypatch) -> None:
        self.home = home
        self.data = home / ".autoapply"
        self.monkeypatch = monkeypatch
        self.clock = FakeClock(START)
        self.web = Web(self.clock)
        self.site = Site()
        self.events: list[tuple[str, dict]] = []
        self.services = None
        self.flask = None
        self.socketio = None
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.setattr(app_services, "SystemClock", lambda: self.clock)
        monkeypatch.setattr(app_services, "RequestGuard", functools.partial(
            RequestGuard, transport=self.web, clock=self.clock,
            resolve_host=lambda host: ["93.184.216.34"]))
        session = type("Session", (LocalBrowser,), {"site": self.site})
        monkeypatch.setattr(app_services, "BrowserSession",
                            functools.partial(session, headless=True))
        for name in ("socketio", "db", "api_token", "services"):
            monkeypatch.setattr(app_state, name, getattr(app_state, name))
        assert settings.get_data_dir() == self.data

    # -- owner's setup ------------------------------------------------------

    def configure(self, titles: list[str], *, resume: bool = True) -> None:
        self.data.mkdir(parents=True, exist_ok=True)
        path = self.data / "resume.pdf"
        path.write_bytes(RESUME_BYTES)
        settings.save_config(settings.AppConfig(
            profile={"first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
                     "phone": "555-0100", "city": "Springfield", "state": "IL", "bio": "x",
                     "fallback_resume_path": str(path) if resume else None},
            search_criteria={"job_titles": titles, "locations": []},
            bot={"min_match_score": 50},
        ))

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        self.flask, self.socketio = app_module.create_app()
        self.services = self.flask.extensions["autoapply"]
        self.api = self.flask.test_client()
        self.client = self.socketio.test_client(self.flask)
        assert self.client.is_connected()
        self.services.start(self.socketio)

    def stop(self) -> None:
        if self.services is not None:
            self.client.disconnect()
            self.services.stop()
            self.services = None

    def until(self, condition, what: str, timeout: float = 60.0):
        """Wait while the app's own threads and the event pump run."""
        deadline = time.monotonic() + timeout
        while True:
            value = condition()
            if value:
                return value
            assert time.monotonic() < deadline, f"timed out waiting for {what}"
            self.socketio.sleep(0.05)

    def received(self) -> list[tuple[str, dict]]:
        """Every socket event the client has had so far."""
        for packet in self.client.get_received():
            args = packet.get("args") or [None]
            self.events.append((packet["name"], args[0]))
        return self.events

    # -- API ----------------------------------------------------------------

    def get(self, path: str):
        response = self.api.get(path)
        assert response.status_code == 200, (path, response.status_code, response.get_json())
        return response.get_json()

    def post(self, path: str, body=None, status: int = 200):
        response = self.api.post(path, json=body)
        assert response.status_code == status, (path, response.status_code, response.get_json())
        return response.get_json()

    def put(self, path: str, body, status: int = 200):
        response = self.api.put(path, json=body)
        assert response.status_code == status, (path, response.status_code, response.get_json())
        return response.get_json()

    def add_company(self, name: str, url: str | None = None, **extra) -> int:
        body = {"name": name, "careers_url": url, **extra}
        return self.post("/api/watchlist", body, 201)["id"]

    def company(self, company_id: int) -> dict:
        return next(c for c in self.get("/api/watchlist") if c["id"] == company_id)

    def coverage(self) -> dict[int, object]:
        """Coverage of every actionable posting, from the store."""
        return {p.id: self.services.coverage_store.get(p.id)
                for p in self.services.postings.list_actionable()}

    def idle_coverage(self) -> None:
        """Run the coverage worker's job now and drop its pending wake."""
        self.services.coverage.refresh_all()

    # -- the dashboard in a browser -----------------------------------------

    def open_dashboard(self, page, locale: str = "en") -> dict[str, list]:
        """Serve the real dashboard to `page` from the real Flask app."""
        seen: dict[str, list] = {"console": [], "failed": [], "api": []}

        def handle(route) -> None:
            request = route.request
            url = urlsplit(request.url)
            if f"{url.scheme}://{url.netloc}" != APP_ORIGIN:
                if "socket.io" in url.path:
                    route.fulfill(body=_SOCKET_STUB, content_type="application/javascript")
                elif "chart" in url.path.lower():
                    route.fulfill(body="window.Chart = class { destroy(){} update(){} };",
                                  content_type="application/javascript")
                else:
                    route.abort()
                return
            path = url.path + (f"?{url.query}" if url.query else "")
            headers = {k: v for k, v in request.headers.items()
                       if k.lower() in ("authorization", "content-type")}
            response = self.api.open(path, method=request.method, headers=headers,
                                     data=request.post_data_buffer)
            if url.path.startswith("/api/"):
                seen["api"].append((request.method, path, response.status_code))
            if response.status_code >= 400:
                seen["failed"].append((request.method, path, response.status_code))
            body = response.get_data()
            if url.path == "/":      # the stand-ins for CDN scripts have other hashes
                body = re.sub(rb'\s(?:integrity|crossorigin)="[^"]*"', b"", body)
            route.fulfill(status=response.status_code, body=body,
                          headers=dict(response.headers))

        page.route("**/*", handle)
        page.on("console", lambda m: m.type == "error" and seen["console"].append(m.text))
        page.on("pageerror", lambda e: seen["console"].append(str(e)))
        page.add_init_script(
            f"localStorage.setItem('autoapply_locale', {json.dumps(locale)});")
        page.goto(APP_ORIGIN + "/")
        page.wait_for_selector("html[data-screens-ready]")
        page.wait_for_selector("#navbar:not(.hidden), #wizard-overlay:not(.hidden)")
        return seen


_SOCKET_STUB = """
window.io = () => {
  const handlers = {};
  window.__uiSocket = {
    fire: (name, data) => (handlers[name] || []).forEach(f => f(data)) };
  setTimeout(() => window.__uiSocket.fire('connect'), 0);
  return { on(n, f) { (handlers[n] = handlers[n] || []).push(f); }, emit() {} };
};
"""


@pytest.fixture
def world(tmp_path, monkeypatch, no_network):
    built = World(tmp_path, monkeypatch)
    yield built
    built.stop()
    assert not built.web.unexpected, f"unexpected requests: {built.web.unexpected}"
