"""A live picture of the app's browser page, and the owner's input for it (#252).

The Apply page shows the picture and passes on what the owner does in it: every event
comes from their own mouse or keyboard. Nothing here decides to click or type, so the
app still never presses Submit and never answers a human check. The browser keeps its
default automation flags. Pictures and typed text stay in memory and are never logged.

Everything except `send`, `frame`, `watch`, `show_window` and `wants_attention` runs on
the browser thread.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

HIDDEN_LEFT = -20000                    # out of sight; the page still draws and runs
_SHOWN_AT = {"left": 60, "top": 40}
_DEFAULT_SIZE = (900, 720)
_WATCH_SECONDS = 15.0                   # the Apply page renews its watch before this
_PUMP_MS = 12
_POPUP_SECONDS = 3.0
_SETTLE_SECONDS = 0.4
_MAX_EVENTS = 200
_MAX_TEXT = 10_000
_MAX_SIDE = 4000.0
_MAX_LINKS = 5

NAMED_KEYS = frozenset({
    "Enter", "Tab", "Backspace", "Delete", "Escape", "Home", "End", "PageUp", "PageDown",
    "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown",
})
_CONTROL_KEYS = frozenset("acxzy") | {
    "ArrowLeft", "ArrowRight", "Home", "End", "Backspace", "Delete"}


@dataclass(frozen=True)
class Frame:
    seq: int
    image: bytes                        # JPEG
    width: float                        # page size in CSS pixels, for mapping the pointer
    height: float
    links: tuple[str, ...] = ()         # pages the form wanted to open in a new tab
    file_asked: bool = False            # the form wanted a file dialog
    window: bool = False                # the real window is on the screen


def _number(value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise ValueError("number")
    return float(min(max(value, low), high))


def clean_events(events: Any) -> list[dict[str, Any]]:
    """Only known events with sane values. ValueError if anything else is among them."""
    if not isinstance(events, list) or len(events) > _MAX_EVENTS:
        raise ValueError("events")
    return [_clean(event) for event in events]


def _clean(event: Any) -> dict[str, Any]:
    if not isinstance(event, dict):
        raise ValueError("event")
    kind = event.get("t")
    if kind in ("move", "down", "up", "wheel"):
        done = {"t": kind, "x": _number(event.get("x"), 0, _MAX_SIDE),
                "y": _number(event.get("y"), 0, _MAX_SIDE)}
        if kind == "wheel":
            done["dx"] = _number(event.get("dx", 0), -_MAX_SIDE, _MAX_SIDE)
            done["dy"] = _number(event.get("dy", 0), -_MAX_SIDE, _MAX_SIDE)
        if kind == "down":
            done["n"] = int(_number(event.get("n", 1), 1, 3))
        return done
    if kind == "text":
        text = event.get("text")
        if not isinstance(text, str) or len(text) > _MAX_TEXT:
            raise ValueError("text")
        return {"t": kind, "text": text}
    if kind == "key":
        key, control = event.get("key"), event.get("ctrl") is True
        if not isinstance(key, str) or not (len(key) == 1 or key in NAMED_KEYS):
            raise ValueError("key")
        # The browser's own shortcuts, such as closing the tab, are not for the page.
        if control and key.lower() not in _CONTROL_KEYS and key not in _CONTROL_KEYS:
            raise ValueError("key")
        return {"t": kind, "key": key, "ctrl": control, "shift": event.get("shift") is True}
    raise ValueError("event")


class LiveView:
    def __init__(self, *, headless: bool = False) -> None:
        self.headless = headless
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque()
        self._frame: Frame | None = None
        self._seq = 0
        self._links: tuple[str, ...] = ()
        self._file_asked = False
        self._watched_until = 0.0
        self._size = _DEFAULT_SIZE
        self._window_wanted = False
        # Browser thread only.
        self._page: Any = None
        self._cdp: Any = None
        self._applied: tuple[Any, ...] | None = None
        self._popups: list[tuple[Any, float]] = []
        self._look_at: float | None = None      # when to take a picture ourselves

    # -- any thread -----------------------------------------------------------

    def watch(self, width: Any = None, height: Any = None) -> None:
        """The Apply page is looking, with this much room for the picture."""
        with self._lock:
            self._watched_until = time.monotonic() + _WATCH_SECONDS
            if width is not None and height is not None:
                self._size = (round(_number(width, 320, 1600)), round(_number(height, 400, 1200)))

    def unwatch(self) -> None:
        with self._lock:
            self._watched_until = 0.0

    def show_window(self, shown: bool) -> None:
        with self._lock:
            self._window_wanted = shown
            self._watched_until = max(self._watched_until, time.monotonic() + 2)

    def send(self, events: list[dict[str, Any]]) -> None:
        """Events from clean_events(), in the order the owner made them."""
        with self._lock:
            for event in events:
                last = self._events[-1] if self._events else None
                if last and event["t"] == last["t"] == "wheel":     # catch up in one step
                    event = {**event, "dx": last["dx"] + event["dx"],
                             "dy": last["dy"] + event["dy"]}
                    self._events.pop()
                elif last and event["t"] == last["t"] == "move":
                    self._events.pop()
                self._events.append(event)

    def frame(self) -> Frame | None:
        with self._lock:
            return self._frame

    @property
    def wants_attention(self) -> bool:
        """True while the browser thread should serve the page without pausing."""
        return self._page is not None and time.monotonic() < self._watched_until

    # -- browser thread -------------------------------------------------------

    def launch_args(self) -> list[str]:
        if self.headless or self._window_wanted:
            return []
        return [f"--window-position={HIDDEN_LEFT},0"]

    def attach(self, page: Any) -> None:
        """Start the picture of a new page. Failing leaves the real window on the screen."""
        self.detach()
        self._page = page
        try:
            self._cdp = page.context.new_cdp_session(page)
            self._cdp.on("Page.screencastFrame", self._on_frame)
            self._arrange()
            self._cdp.send("Page.startScreencast", {
                "format": "jpeg", "quality": 70, "maxWidth": 1600, "maxHeight": 1600})
        except Exception as e:
            logger.warning("No live view of the page: %s", type(e).__name__)
            self._window_wanted = True
            self._arrange_quietly()

    def detach(self) -> None:
        """The page is gone: forget its picture and anything not yet passed on."""
        self._page = self._cdp = self._applied = self._look_at = None
        self._popups.clear()
        with self._lock:
            self._frame = None
            self._links, self._file_asked = (), False
            self._events.clear()

    def on_popup(self, page: Any) -> None:
        """A new tab would open out of sight: offer its address instead."""
        if not self._window_wanted:
            self._popups.append((page, time.monotonic()))

    def tick(self) -> None:
        """Pass on input, then let the browser deliver new pictures."""
        page = self._page
        if page is None:
            return
        self._arrange_quietly()
        while True:
            with self._lock:
                if not self._events:
                    break
                event = self._events.popleft()
            self._apply(page, event)
        self._close_popups()
        if self._look_at is not None and time.monotonic() >= self._look_at:
            self._look_at = None
            self._look()
        page.wait_for_timeout(_PUMP_MS)

    def _on_frame(self, event: dict[str, Any]) -> None:
        cdp, meta = self._cdp, event["metadata"]
        if cdp is None:
            return
        self._store(event["data"], meta["deviceWidth"], meta["deviceHeight"])
        cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

    def _store(self, data: str, width: float, height: float) -> None:
        with self._lock:
            self._seq += 1
            self._frame = Frame(self._seq, base64.b64decode(data), width, height,
                                self._links, self._file_asked, self._window_wanted)

    def _look(self) -> None:
        """The browser sends pictures only of changes: a page that stands still after a
        new size would keep its old one."""
        try:
            width, height = self._page.evaluate("() => [innerWidth, innerHeight]")
            shot = self._cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 70})
        except Exception as e:
            if self._page is None or self._page.is_closed():
                raise
            logger.debug("No picture was taken: %s", type(e).__name__)
            return
        self._store(shot["data"], width, height)

    def _restate(self) -> None:
        """Send the last picture again: something beside it changed."""
        with self._lock:
            if self._frame is not None:
                self._seq += 1
                self._frame = Frame(
                    self._seq, self._frame.image, self._frame.width, self._frame.height,
                    self._links, self._file_asked, self._window_wanted)

    def _arrange_quietly(self) -> None:
        try:
            self._arrange()
        except Exception as e:
            if self._page is None or self._page.is_closed():
                raise
            logger.debug("The browser window was not moved: %s", type(e).__name__)

    def _arrange(self) -> None:
        """Give the window the wanted place and size, once per change. The system may make
        it smaller, to fit the screen: each picture says what size the page really has."""
        with self._lock:
            wanted = (self._window_wanted, self._size)
        if wanted == self._applied or self._cdp is None:
            return
        before, self._applied = self._applied, wanted
        shown, (width, height) = wanted
        page = self._page
        if self.headless:
            page.set_viewport_size({"width": width, "height": height})
        else:
            window = self._cdp.send("Browser.getWindowForTarget")
            bounds = window["bounds"]
            inner = page.evaluate("() => [innerWidth, innerHeight]")
            self._cdp.send("Browser.setWindowBounds", {
                "windowId": window["windowId"], "bounds": {"windowState": "normal"}})
            self._cdp.send("Browser.setWindowBounds", {"windowId": window["windowId"], "bounds": {
                **(_SHOWN_AT if shown else {"left": HIDDEN_LEFT, "top": 0}),
                "width": round(width + max(0, bounds["width"] - inner[0])),
                "height": round(height + max(0, bounds["height"] - inner[1]))}})
        if shown:
            page.bring_to_front()
        if before is None or before[0] != shown:
            # Playwright shows no dialog while someone listens.
            if shown:
                page.remove_listener("filechooser", self._on_file_dialog)
            else:
                page.on("filechooser", self._on_file_dialog)
            self._file_asked = False
        self._look_at = time.monotonic() + _SETTLE_SECONDS
        self._restate()

    def _on_file_dialog(self, _chooser: Any) -> None:
        self._file_asked = True
        self._restate()

    def _apply(self, page: Any, event: dict[str, Any]) -> None:
        kind = event["t"]
        try:
            if kind == "key":
                self._press(page, event)
            elif kind == "text":
                page.keyboard.insert_text(event["text"])
            else:
                page.mouse.move(event["x"], event["y"])
                if kind == "down":
                    page.mouse.down(click_count=event["n"])
                elif kind == "up":
                    page.mouse.up()
                elif kind == "wheel":
                    page.mouse.wheel(event["dx"], event["dy"])
        except Exception as e:
            if page.is_closed():
                raise
            # The message could quote what was typed: leave it out.
            logger.warning("An input was not passed on (%s): %s", kind, type(e).__name__)

    @staticmethod
    def _press(page: Any, event: dict[str, Any]) -> None:
        key = event["key"]
        if len(key) == 1 and not event["ctrl"]:
            if not key.isascii():
                page.keyboard.insert_text(key)      # not on the emulated keyboard
                return
            page.keyboard.press(key)                # "A" already means Shift
            return
        keys = [name for name, on in (("Control", event["ctrl"]), ("Shift", event["shift"])) if on]
        page.keyboard.press("+".join([*keys, key]))

    def _close_popups(self) -> None:
        for entry in list(self._popups):
            popup, since = entry
            address = "" if popup.is_closed() else popup.url
            ready = urlsplit(address).scheme in ("http", "https")
            if not ready and not popup.is_closed() and time.monotonic() - since < _POPUP_SECONDS:
                continue
            self._popups.remove(entry)
            if ready and address not in self._links:
                self._links = (*self._links, address)[-_MAX_LINKS:]
                self._restate()
            if not popup.is_closed():
                popup.close()
