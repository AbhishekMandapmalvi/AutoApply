"""The browser used to prepare applications (SAD-TASK-032 5.7).

One persistent context on the app's own profile. Playwright's sync API is bound to
the thread that started it, so one native thread owns the browser and every page
operation is handed to it through :meth:`BrowserSession.run`. Its window stays out of
sight: the Apply page shows it through :attr:`BrowserSession.live` (#252).

The browser runs with Playwright's default automation flags. Nothing here hides
that it is automated.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError, wait
from pathlib import Path
from typing import Any, TypeVar, cast

from applyflow.live_view import LiveView
from applyflow.models import Page
from config import settings
from core.chrome import find_system_chrome

T = TypeVar("T")

logger = logging.getLogger(__name__)

_IDLE_CHECK_SECONDS = 1.0
_CLOSE_TIMEOUT_SECONDS = 10.0
# Asking for the cookies of a host that cannot exist is a cheap round trip to the
# browser: it delivers pending close events and fails if the browser is gone.
_PING_URL = "http://ping.invalid/"
_GONE_MESSAGES = ("has been closed", "page crashed", "target crashed",
                  "browser closed", "connection closed")

_Job = tuple[Callable[[Any], Any], bool, "Future[Any]"]


class BrowserError(Exception):
    code = "browser_unavailable"


class BrowserClosed(BrowserError):
    """The owner closed the page or browser while it was needed."""
    code = "page_closed"


class BrowserSession:
    def __init__(self, profile_dir: Path | None = None, *, headless: bool = False) -> None:
        """No side effects. profile_dir None -> get_data_dir()/'browser_profile',
        resolved at first use. Default automation flags; no hiding."""
        self.profile_dir = profile_dir
        self.headless = headless
        self.live = LiveView(headless=headless)
        self._lock = threading.Lock()
        self._jobs: queue.Queue[_Job | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._closing = False
        self._current: Future[Any] | None = None
        # Owned by the browser thread.
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None

    # -- any thread ---------------------------------------------------------

    def run(self, fn: Callable[[Page], T], *, timeout: float = 120.0,
            reopen: bool = True) -> T:
        """Run fn(page) on the single browser thread and wait. Starts the browser and
        page if needed; with reopen=False a closed page raises BrowserClosed.
        Exceptions from fn propagate; closed-target errors become BrowserClosed."""
        future: Future[Any] = Future()
        with self._lock:
            if self._closing:
                raise BrowserError("The browser session is shut down")
            if threading.current_thread() is self._thread:
                raise BrowserError("run() cannot be called from the browser thread")
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._loop, name="browser", daemon=True)
                self._thread.start()
            self._jobs.put((fn, reopen, future))
        done, _ = wait([future], timeout)
        if not done:
            # A job still waiting is dropped. A running one cannot be interrupted.
            future.cancel()
            raise BrowserError(f"The browser did not finish within {timeout:g}s")
        return cast(T, future.result())

    def is_open(self) -> bool:
        return self._page is not None

    def close(self) -> None:            # idempotent, safe from any thread
        with self._lock:
            first = not self._closing
            self._closing = True
            thread = self._thread
            if thread is None:
                return
            if first:
                self._jobs.put(None)
        if thread is threading.current_thread():
            return
        thread.join(_CLOSE_TIMEOUT_SECONDS)
        if thread.is_alive():
            # The thread is a daemon; the browser exits with the process.
            logger.warning("Browser thread still busy after %ss", _CLOSE_TIMEOUT_SECONDS)
            current = self._current
            if current is not None:
                _resolve(current, error=BrowserError("The browser session is shut down"))

    # -- browser thread -----------------------------------------------------

    def _loop(self) -> None:
        try:
            checked = time.monotonic()
            while True:
                live = self.live.wants_attention
                try:
                    job = (self._jobs.get_nowait() if live
                           else self._jobs.get(timeout=_IDLE_CHECK_SECONDS))
                except queue.Empty:
                    if live:
                        self._show()
                    if not live or time.monotonic() - checked >= _IDLE_CHECK_SECONDS:
                        checked = time.monotonic()
                        self._check_alive()
                    continue
                if job is None:
                    break
                self._execute(*job)
        finally:
            self._shutdown()

    def _show(self) -> None:
        try:
            self.live.tick()
        except Exception as e:
            logger.info("The live view was interrupted: %s", type(e).__name__)
            self._check_alive()

    def _execute(self, fn: Callable[[Any], Any], reopen: bool,
                 future: Future[Any]) -> None:
        if not future.set_running_or_notify_cancel():
            return
        if self._closing:
            _resolve(future, error=BrowserError("The browser session is shut down"))
            return
        self._current = future
        try:
            result = fn(self._ready_page(reopen))
        except BaseException as e:  # handed to the caller, never lost
            _resolve(future, error=self._translate(e))
        else:
            _resolve(future, result=result)
        finally:
            self._current = None

    def _ready_page(self, reopen: bool) -> Any:
        self._check_alive()
        if self._page is not None:
            return self._page
        if not reopen:
            raise BrowserClosed("The page is closed")
        if self._context is not None:
            try:
                return self._adopt(self._context.new_page())
            except Exception as e:
                logger.info("Browser no longer usable, restarting it: %s", type(e).__name__)
                self._discard_context()
        return self._launch()

    def _launch(self) -> Any:
        try:
            from playwright.sync_api import sync_playwright

            profile = self.profile_dir or settings.get_data_dir() / "browser_profile"
            profile.mkdir(parents=True, exist_ok=True)
            if self._playwright is None:
                self._playwright = sync_playwright().start()
            options: dict[str, Any] = {
                "headless": self.headless, "args": self.live.launch_args()}
            if not self.headless:
                options["no_viewport"] = True  # the page follows the window size
            chrome = find_system_chrome()
            if chrome:
                options["executable_path"] = chrome
            context = self._playwright.chromium.launch_persistent_context(
                str(profile), **options)
            self._context = context
            context.on("close", lambda *_: self._forget_context(context))
            context.on("page", self._on_page)
            pages = context.pages
            page = self._adopt(pages[0] if pages else context.new_page())
        except Exception as e:
            logger.error("Could not start the browser: %s", e)
            self._discard_context()
            self._stop_playwright()  # its driver may be what failed
            raise BrowserError("The browser could not be started") from e
        logger.info("Browser started (headless=%s)", self.headless)
        return page

    def _adopt(self, page: Any) -> Any:
        page.on("close", lambda *_: self._forget_page(page))
        page.on("crash", lambda *_: self._forget_page(page))
        self._page = page
        self.live.attach(page)
        return page

    def _on_page(self, page: Any) -> None:
        if self._page is not None and page is not self._page:
            self.live.on_popup(page)

    def _forget_page(self, page: Any) -> None:
        if self._page is page:
            self._page = None
            self.live.detach()
            logger.info("Browser page closed")

    def _forget_context(self, context: Any) -> None:
        if self._context is context:
            self._context = None
            self._page = None
            self.live.detach()
            logger.info("Browser closed")

    def _check_alive(self) -> None:
        context = self._context
        if context is None:
            return
        try:
            context.cookies(_PING_URL)
        except Exception as e:
            logger.info("Browser is gone: %s", type(e).__name__)
            self._discard_context()
            return
        if self._page is not None and self._page.is_closed():
            self._page = None
            self.live.detach()

    def _translate(self, error: BaseException) -> BaseException:
        """Errors caused by a closed or crashed page become BrowserClosed."""
        if isinstance(error, BrowserError):
            return error
        try:
            from playwright.sync_api import Error as PlaywrightError
        except ImportError:
            return error
        if not isinstance(error, PlaywrightError):
            return error
        self._check_alive()
        message = str(error).lower()
        if self._page is None or any(text in message for text in _GONE_MESSAGES):
            closed = BrowserClosed("The page or browser was closed")
            closed.__cause__ = error
            return closed
        return error

    def _discard_context(self) -> None:
        context, self._context, self._page = self._context, None, None
        self.live.detach()
        if context is not None:
            try:
                context.close()
            except Exception as e:
                logger.debug("Closing the browser failed: %s", e)

    def _stop_playwright(self) -> None:
        playwright, self._playwright = self._playwright, None
        if playwright is not None:
            try:
                playwright.stop()
            except Exception as e:
                logger.debug("Stopping Playwright failed: %s", e)

    def _shutdown(self) -> None:
        self._discard_context()
        self._stop_playwright()
        while True:  # nothing will run these any more
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job is not None:
                _resolve(job[2], error=BrowserError("The browser session is shut down"))


def _resolve(future: Future[Any], *, result: Any = None,
             error: BaseException | None = None) -> None:
    try:
        if error is None:
            future.set_result(result)
        else:
            future.set_exception(error)
    except InvalidStateError:
        logger.debug("Browser job already finished or abandoned")
