"""Live view of the application form: browser side and connection (#252)."""

from __future__ import annotations

import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from flask import Flask
from flask_socketio import SocketIO

from applyflow.browser_session import BrowserError, BrowserSession
from applyflow.live_view import HIDDEN_LEFT, Frame, LiveView, clean_events
from routes.live_view import register_live_view

_FORM = b"""<!doctype html><title>Form</title><body style="margin:0;height:3000px">
<input id="name" style="position:absolute;left:0;top:0;width:300px;height:40px">
<button id="go" style="position:absolute;left:0;top:60px;width:200px;height:40px"
  onclick="window.trusted = event.isTrusted">Submit</button>
<a href="/policy" target="_blank" style="position:absolute;left:0;top:120px;width:200px;height:40px;
  display:block">Privacy policy</a>
<input type="file" style="position:absolute;left:0;top:180px;width:200px;height:40px">"""


class _Pages(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(_FORM)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    session = BrowserSession(tmp_path_factory.mktemp("profile"), headless=True)
    try:
        session.run(lambda page: None)
    except BrowserError as e:
        session.close()
        pytest.skip(f"No browser available: {e.__cause__}")
    yield session
    session.close()


@pytest.fixture
def live(browser, site):
    browser.live.watch(800, 600)
    browser.run(lambda page: page.goto(site + "/form"))
    return browser.live


def _until(condition, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def _click(x, y):
    return [{"t": "down", "x": x, "y": y}, {"t": "up", "x": x, "y": y}]


def _type(live, *events):
    live.send(clean_events(list(events)))


def test_the_picture_shows_the_page_in_the_wanted_size(live):
    _until(lambda: live.frame() is not None and live.frame().width == 800)
    frame = live.frame()
    assert frame.image[:2] == b"\xff\xd8" and frame.height == 600
    live.watch(640, 500)
    _until(lambda: live.frame().width == 640 and live.frame().seq > frame.seq)


def test_a_still_page_is_pictured_again_after_a_new_size(browser, live, monkeypatch):
    _until(lambda: live.frame() is not None)
    monkeypatch.setattr(live, "_on_frame", lambda event: None)
    browser.run(lambda page: live.attach(page))         # the browser's own pictures are lost
    live.watch(700, 550)
    _until(lambda: live.frame() is not None and live.frame().width == 700)
    assert live.frame().image[:2] == b"\xff\xd8" and live.frame().height == 550


def test_what_the_owner_does_reaches_the_form_in_order(browser, live, caplog):
    with caplog.at_level(logging.DEBUG):
        _type(live, *_click(20, 20), *({"t": "key", "key": k} for k in "Ab@1"),
              {"t": "key", "key": "Backspace"}, {"t": "text", "text": " pasted"},
              {"t": "key", "key": "é"}, {"t": "key", "key": "Home"}, {"t": "key", "key": ">"})
        value = "document.getElementById('name').value"
        _until(lambda: browser.run(lambda page: page.evaluate(value)) == ">Ab@ pastedé")
        _type(live, {"t": "key", "key": "a", "ctrl": True}, {"t": "key", "key": "Delete"})
        _until(lambda: browser.run(lambda page: page.evaluate(value)) == "")
        _type(live, *_click(20, 80))
        _until(lambda: browser.run(lambda page: page.evaluate("window.trusted")) is True)
        _type(live, {"t": "wheel", "x": 20, "y": 300, "dy": 400})
        _until(lambda: browser.run(lambda page: page.evaluate("scrollY")) > 0)
    assert "pasted" not in caplog.text


def test_nothing_is_pressed_without_the_owner(browser, live):
    _until(lambda: live.frame() is not None)
    time.sleep(0.5)
    assert browser.run(lambda page: page.evaluate("window.trusted")) is None


def test_new_tabs_and_file_dialogs_are_reported(browser, live, site):
    _type(live, *_click(20, 140))
    _until(lambda: live.frame() is not None and live.frame().links == (site + "/policy",))
    _until(lambda: browser.run(lambda page: len(page.context.pages)) == 1)
    _type(live, *_click(20, 200))
    _until(lambda: live.frame().file_asked)


def test_the_picture_is_forgotten_with_the_page(browser, live):
    _until(lambda: live.frame() is not None)
    browser.run(lambda page: page.close())
    _until(lambda: live.frame() is None)
    assert not live.wants_attention


def test_the_window_starts_out_of_sight_unless_it_is_wanted():
    view = LiveView()
    assert view.launch_args() == [f"--window-position={HIDDEN_LEFT},0"]
    view.show_window(True)
    assert view.launch_args() == []


@pytest.mark.parametrize("events", [
    None, "x", [1], [{}], [{"t": "submit"}], [{"t": "down", "x": "1", "y": 1}],
    [{"t": "down", "x": float("nan"), "y": 1}], [{"t": "text", "text": 5}],
    [{"t": "text", "text": "x" * 10_001}], [{"t": "key", "key": "F5"}],
    [{"t": "key", "key": "w", "ctrl": True}], [{"t": "move", "x": 1, "y": 1}] * 201,
], ids=range(12))
def test_other_input_is_refused(events):
    with pytest.raises(ValueError):
        clean_events(events)


# -- connection -------------------------------------------------------------------

class _Live:
    def __init__(self):
        self.sent, self.size, self.picture = [], None, None

    def watch(self, width, height):
        self.size = (width, height)

    def unwatch(self):
        self.size = None

    def frame(self):
        return self.picture

    def send(self, events):
        self.sent.extend(events)


@pytest.fixture
def world():
    app = Flask(__name__)
    sio = SocketIO(app, async_mode="threading")
    live, queue = _Live(), SimpleNamespace(waiting=True)
    queue.awaits_owner = lambda: queue.waiting
    register_live_view(sio, SimpleNamespace(browser=SimpleNamespace(live=live), queue=queue))
    client = sio.test_client(app)
    yield SimpleNamespace(client=client, live=live, queue=queue)
    if client.is_connected():
        client.disconnect()


def _frames(client):
    return [m["args"][0]["seq"] for m in client.get_received() if m["name"] == "live_frame"]


def test_pictures_go_to_the_page_that_watches_one_at_a_time(world):
    world.live.picture = Frame(1, b"jpeg", 800, 600)
    time.sleep(0.1)
    assert _frames(world.client) == []
    world.client.emit("live_watch", {"w": 800, "h": 600})
    time.sleep(0.2)
    assert _frames(world.client) == [1] and world.live.size == (800, 600)
    world.live.picture = Frame(2, b"jpeg", 800, 600)
    time.sleep(0.2)
    assert _frames(world.client) == []          # the first has not arrived yet
    world.client.emit("live_seen", 1)
    time.sleep(0.2)
    assert _frames(world.client) == [2]
    world.client.emit("live_leave")
    _until(lambda: world.live.size is None)


def test_input_counts_only_while_a_filled_form_is_watched(world):
    click = [{"t": "down", "x": 1, "y": 2}]
    world.client.emit("live_input", click)
    assert world.live.sent == []                # nobody is looking
    world.client.emit("live_watch", {"w": 800, "h": 600})
    world.queue.waiting = False
    world.client.emit("live_input", click)
    assert world.live.sent == []                # the form is still being filled
    world.queue.waiting = True
    world.client.emit("live_input", [{"t": "submit"}])
    assert world.live.sent == []
    world.client.emit("live_input", click)
    assert [e["t"] for e in world.live.sent] == ["down"]
