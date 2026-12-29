"""Monitor service, its endpoints, the dashboard control and shutdown (#146)."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import textwrap
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from core.events import EventBus
from db.database import Database
from monitor.models import Company, Platform
from monitor.service import MonitorService
from routes.monitor import monitor_bp
from tests.ui_harness import emit, open_ui, ui_browser, ui_page  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
WAIT = 5.0


def company(company_id: int, **changes) -> Company:
    values = dict(
        id=company_id, name=f"Company {company_id}", careers_url=None,
        platform=Platform.GREENHOUSE, board_id=f"board{company_id}", status="supported",
        reason_code=None, needs_sign_in=False, enabled=True, unattended_submit=False,
        etag=None, last_modified=None, last_polled_at=None, last_poll_ok=None,
        last_error_code=None, created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )
    values.update(changes)
    return Company(**values)


class FakeWatchlist:
    def __init__(self, *companies):
        self.companies = list(companies)

    def list_all(self):
        return list(self.companies)


class FakePoller:
    """Follows the Poller.run_forever contract and reports each round."""

    def __init__(self):
        self.rounds: queue.Queue = queue.Queue()   # value: was it forced
        self.idle: queue.Queue = queue.Queue()     # one item per wait
        self.on_round = lambda: None
        self.ended = threading.Event()
        self.threads = 0

    def next_poll_at(self, item):
        return datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    def run_forever(self, stop, paused, wake, force):
        self.threads += 1
        while not stop.is_set():
            wake.clear()
            if not paused.is_set():
                forced = force.is_set()
                force.clear()
                self.on_round()
                self.rounds.put(forced)
            self.idle.put(paused.is_set())
            wake.wait(WAIT * 4)
        self.ended.set()


def config(polls_per_day=6):
    return SimpleNamespace(monitor=SimpleNamespace(polls_per_day=polls_per_day))


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "t.db"
    Database(path).close()
    return path


@pytest.fixture
def make(db_path):
    """Build services on the same database; every one is stopped afterwards."""
    made = []

    def build(*companies, poller=None, loader=config):
        service = MonitorService(db_path, poller or FakePoller(), FakeWatchlist(*companies),
                                 EventBus(), loader)
        made.append(service)
        return service

    yield build
    for service in made:
        service.stop(WAIT)


def events(service):
    return [payload for topic, payload in service.bus.drain() if topic == "monitor_status"]


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

def test_start_is_idempotent_and_stop_ends_the_thread(make):
    service = make()
    service.start()
    assert service.poller.rounds.get(timeout=WAIT) is False
    service.start()
    assert service.running and service.poller.threads == 1
    assert events(service) == [{"running": True, "paused": False}]

    service.stop(WAIT)
    service.stop(WAIT)
    assert service.poller.ended.is_set() and not service.running
    assert events(service) == [{"running": False, "paused": False}]


def test_stop_without_start_does_nothing(make):
    service = make()
    service.stop()
    assert events(service) == []


def test_restart_after_stop_polls_again(make):
    service = make()
    service.start()
    service.poller.rounds.get(timeout=WAIT)
    service.stop(WAIT)
    service.start()
    assert service.poller.rounds.get(timeout=WAIT) is False
    assert service.poller.threads == 2


def test_stop_gives_up_on_a_stuck_poller_and_does_not_start_a_second(make, caplog):
    release = threading.Event()
    poller = FakePoller()
    poller.run_forever = lambda *flags: release.wait(WAIT)
    service = make(poller=poller)
    service.start()
    service.stop(timeout=0.01)
    assert "did not stop" in caplog.text
    stuck = service._thread
    service.start()
    assert service._thread is stuck
    release.set()
    stuck.join(WAIT)


@pytest.mark.parametrize("error", [RuntimeError("boom"), NotImplementedError()])
def test_poller_failure_is_contained(make, caplog, error):
    poller = FakePoller()

    def fail(*flags):
        raise error

    poller.run_forever = fail
    service = make(poller=poller)
    service.start()
    service._thread.join(WAIT)
    assert not service.running
    assert ("stopped unexpectedly" in caplog.text) == (type(error) is RuntimeError)


# ---------------------------------------------------------------------------
# Pause, resume, run now, wake
# ---------------------------------------------------------------------------

def test_pause_stops_polling_and_resume_polls_again(make):
    service = make()
    service.start()
    poller = service.poller
    poller.rounds.get(timeout=WAIT)
    poller.idle.get(timeout=WAIT)
    events(service)

    service.pause()
    assert poller.idle.get(timeout=WAIT) is True
    assert poller.rounds.empty()
    service.wake()
    assert poller.idle.get(timeout=WAIT) is True
    assert poller.rounds.empty()
    assert service.status().paused

    service.resume()
    assert poller.rounds.get(timeout=WAIT) is False
    assert not service.status().paused
    assert events(service) == [
        {"running": True, "paused": True}, {"running": True, "paused": False},
    ]


def test_pause_survives_a_restart(make):
    make().pause()
    service = make()
    service.start()
    assert service.poller.idle.get(timeout=WAIT) is True
    assert service.poller.rounds.empty()
    assert service.status().paused


def test_wake_polls_due_and_run_now_forces_all(make):
    service = make()
    service.start()
    service.poller.rounds.get(timeout=WAIT)
    service.poller.idle.get(timeout=WAIT)
    service.wake()
    assert service.poller.rounds.get(timeout=WAIT) is False
    service.poller.idle.get(timeout=WAIT)
    service.run_now()
    assert service.poller.rounds.get(timeout=WAIT) is True


def test_run_now_while_paused_is_not_kept_for_later(make):
    service = make()
    service.start()
    service.poller.rounds.get(timeout=WAIT)
    service.pause()
    service.run_now()
    service.resume()
    assert service.poller.rounds.get(timeout=WAIT) is False


def test_finished_round_is_announced_only_when_something_was_polled(make):
    service = make(company(1))
    poller = service.poller
    service.start()
    poller.idle.get(timeout=WAIT)
    events(service)
    announced: queue.Queue = queue.Queue()
    service.bus.subscribe("monitor_status", announced.put)

    service.wake()                       # a round that polls nothing
    poller.idle.get(timeout=WAIT)

    def poll():
        service.watchlist.companies = [company(1, last_polled_at="2026-01-01T06:00:00Z")]

    poller.on_round = poll
    service.wake()
    assert announced.get(timeout=WAIT) == {"running": True, "paused": False}
    assert announced.empty()             # nothing for the round that polled nothing


def test_the_round_is_checked_once_however_often_the_poller_waits(make):
    reads = []
    poller = FakePoller()
    done = threading.Event()

    def sliced(stop, paused, wake, force):
        wake.clear()
        for _ in range(5):
            wake.wait(0)
        done.set()
        stop.wait(WAIT)

    poller.run_forever = sliced
    service = make(poller=poller)
    service.watchlist.list_all = lambda: reads.append(1) or []
    service.start()
    assert done.wait(WAIT)
    assert len(reads) == 2               # once at start, once for the round


def test_unreadable_watchlist_does_not_end_the_thread(make):
    service = make()

    def broken():
        raise OSError("locked")

    service.watchlist.list_all = broken
    service.start()
    service.poller.idle.get(timeout=WAIT)
    service.wake()
    service.poller.idle.get(timeout=WAIT)
    assert service.running


def test_concurrent_control_leaves_one_thread(make):
    service = make()

    def hammer():
        for _ in range(20):
            service.start()
            service.pause()
            service.resume()
            service.run_now()

    threads = [threading.Thread(target=hammer) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert service.poller.threads == 1 and service.running
    assert not service.status().paused


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def test_status_reports_last_and_next_poll_per_supported_company(make):
    service = make(
        company(1, last_polled_at="2026-01-01T00:00:00Z", last_poll_ok=False,
                last_error_code="feed_error"),
        company(2, enabled=False),
        company(3, status="not_yet_supported"),
    )
    status = service.status()
    assert (status.running, status.paused, status.polls_per_day) == (False, False, 6)
    assert status.companies == (
        {"company_id": 1, "name": "Company 1", "last_polled_at": "2026-01-01T00:00:00Z",
         "last_poll_ok": False, "last_error_code": "feed_error",
         "next_poll_at": "2026-01-02T03:04:05Z"},
        {"company_id": 2, "name": "Company 2", "last_polled_at": None, "last_poll_ok": None,
         "last_error_code": None, "next_poll_at": None},
    )
    service.pause()
    assert [c["next_poll_at"] for c in service.status().companies] == [None, None]


@pytest.mark.parametrize("loader", [lambda: None, lambda: (_ for _ in ()).throw(ValueError())])
def test_status_without_a_usable_config_uses_the_default(make, loader):
    assert make(loader=loader).status().polls_per_day == 4


def test_status_survives_a_next_poll_error(make):
    poller = FakePoller()

    def broken(item):
        raise ValueError("bad timestamp")

    poller.next_poll_at = broken
    assert make(company(1), poller=poller).status().companies[0]["next_poll_at"] is None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@pytest.fixture
def api(make):
    service = make(company(1))
    app = Flask(__name__)
    app.register_blueprint(monitor_bp)
    app.extensions["autoapply"] = SimpleNamespace(monitor=service)
    return app.test_client(), service


def test_status_endpoint_shape(api):
    client, _ = api
    res = client.get("/api/monitor/status")
    assert res.status_code == 200
    body = res.get_json()
    assert set(body) == {"running", "paused", "polls_per_day", "companies"}
    assert body["companies"][0]["next_poll_at"] == "2026-01-02T03:04:05Z"


def test_pause_resume_and_run_now_endpoints(api):
    client, service = api
    res = client.post("/api/monitor/pause")
    assert (res.status_code, res.get_json()["paused"]) == (200, True)

    res = client.post("/api/monitor/run-now")
    assert (res.status_code, res.get_json()["code"]) == (409, "monitor_paused")

    res = client.post("/api/monitor/resume")
    assert (res.status_code, res.get_json()["paused"]) == (200, False)

    service.start()
    service.poller.rounds.get(timeout=WAIT)
    service.poller.idle.get(timeout=WAIT)
    res = client.post("/api/monitor/run-now")
    assert (res.status_code, res.get_json()["running"]) == (202, True)
    assert service.poller.rounds.get(timeout=WAIT) is True


# ---------------------------------------------------------------------------
# Signals: the real app and run.py, in a throwaway home
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("signame", ["SIGINT", "SIGTERM"])
def test_headless_run_starts_the_monitor_and_a_signal_stops_it(tmp_path, signame):
    code = textwrap.dedent(f"""
        import signal, sys, threading
        from monitor.poller import Poller

        ended = threading.Event()
        def run_forever(self, stop, paused, wake, force):
            stop.wait(60)
            ended.set()
        Poller.run_forever = run_forever

        import app
        monitor = app.app.extensions["autoapply"].monitor
        def serve(*args, **kwargs):
            assert monitor.running, "not started with the app"
            signal.raise_signal(signal.{signame})
            raise AssertionError("the signal did not end the server")
        app.socketio.run = serve

        import run
        sys.argv = ["run.py", "--no-browser"]
        try:
            run.main()
        except SystemExit as exit:
            assert exit.code == 0, exit.code
            assert ended.is_set() and not monitor.running
            print("stopped cleanly")
    """)
    env = dict(
        os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path), AUTOAPPLY_PORT="5999",
        PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", PYTHONDONTWRITEBYTECODE="1",
    )
    env.pop("AUTOAPPLY_DEV", None)
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    assert "stopped cleanly" in result.stdout, result.stderr[-3000:]


# ---------------------------------------------------------------------------
# Dashboard control
# ---------------------------------------------------------------------------

def monitor_body(paused=False, companies=None):
    if companies is None:
        companies = [{
            "company_id": 1, "name": "Example <b>Co</b>", "last_polled_at": "2026-01-01T00:00:00Z",
            "last_poll_ok": False, "last_error_code": "board_not_found",
            "next_poll_at": None if paused else "2099-01-01T00:00:00Z",
        }]
    return {"running": True, "paused": paused, "polls_per_day": 4, "companies": companies}


def fake_api(state):
    def change(paused):
        def answer(_body):
            state["paused"] = paused
            return monitor_body(paused)
        return answer

    return {
        "GET /api/setup/status": {"is_first_run": False, "ai_available": True},
        "GET /api/monitor/status": lambda _body: monitor_body(state["paused"]),
        "POST /api/monitor/pause": change(True),
        "POST /api/monitor/resume": change(False),
        "POST /api/monitor/run-now": (202, monitor_body()),
    }


def test_control_works_from_the_keyboard(ui_page):  # noqa: F811
    state = {"paused": False}
    requests = open_ui(ui_page, fake_api(state))
    toggle = ui_page.locator("#monitor-toggle")
    ui_page.wait_for_selector("text=4 times a day")
    assert toggle.inner_text() == "Pause monitoring"

    toggle.focus()
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_selector("text=Paused. No companies")
    assert toggle.inner_text() == "Resume monitoring"
    assert ui_page.evaluate("document.activeElement.id") == "monitor-toggle"
    assert ui_page.locator("#monitor-run-now").is_disabled()
    assert "Paused" in ui_page.locator("#screen-dashboard-status").text_content()

    ui_page.keyboard.press("Space")
    ui_page.wait_for_selector("text=4 times a day")
    ui_page.keyboard.press("Tab")
    assert ui_page.evaluate("document.activeElement.id") == "monitor-run-now"
    ui_page.keyboard.press("Enter")
    ui_page.wait_for_function(
        "document.getElementById('screen-dashboard-status').textContent.includes('Checking all')")
    posted = [path for method, path, _ in requests if method == "POST"]
    assert posted[-3:] == [
        "/api/monitor/pause", "/api/monitor/resume", "/api/monitor/run-now"]

    ui_page.locator("#monitor-schedule").focus()
    ui_page.keyboard.press("Enter")
    cells = ui_page.locator("#monitor-control-root tbody tr").first
    assert "Example <b>Co</b>" in cells.inner_text()          # text, not markup
    assert "No job board was found" in cells.inner_text()


def test_control_refreshes_on_the_server_event(ui_page):  # noqa: F811
    state = {"paused": False}
    open_ui(ui_page, fake_api(state))
    ui_page.wait_for_selector("text=4 times a day")
    state["paused"] = True
    emit(ui_page, "monitor_status", {"running": True, "paused": True})
    ui_page.wait_for_selector("text=Paused. No companies")


def test_control_shows_errors_in_spanish(ui_page):  # noqa: F811
    api = fake_api({"paused": False})
    api["POST /api/monitor/pause"] = (500, {"error": "Error interno.", "code": "internal_error"})
    open_ui(ui_page, api, locale="es")
    ui_page.wait_for_selector("text=4 veces al día")
    ui_page.click("#monitor-toggle")
    ui_page.wait_for_selector("#monitor-error:not(.hidden)")
    assert ui_page.locator("#monitor-error").inner_text() == "Error interno."
    assert ui_page.locator("#monitor-toggle").inner_text() == "Pausar la vigilancia"
