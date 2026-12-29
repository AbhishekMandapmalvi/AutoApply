"""The visible browser used to prepare applications (SAD-TASK-032 5.7).

One persistent context on the app's own profile, so sign-ins the owner has made
are reused and no password is stored or typed. Playwright's sync API is bound to
the thread that started it, so one native thread owns the browser and every page
operation is handed to it through :meth:`BrowserSession.run`, or through
:meth:`BrowserSession.run_tab` for a second page (sign-in) that leaves the first
one alone.

The browser runs with Playwright's default automation flags. Nothing here hides
that it is automated.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError, wait
from pathlib import Path
from typing import Any, TypeVar, cast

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

_Job = tuple[Callable[[Any], Any], bool, "Future[Any]", str | None]


class BrowserError(Exception):
    code = "browser_unavailable"


class BrowserClosed(BrowserError):
    """The owner closed the page or browser while it was needed."""
    code = "page_closed"


class BrowserBusy(BrowserError):
    """The owner is signing in, so the form page may not be opened or brought forward."""
    code = "signin_in_progress"


class BrowserSession:
    def __init__(self, profile_dir: Path | None = None, *, headless: bool = False) -> None:
        """No side effects. profile_dir None -> get_data_dir()/'browser_profile',
        resolved at first use. Default automation flags; no hiding."""
        self.profile_dir = profile_dir
        self.headless = headless
        # True while the owner is signing in (set by SessionStatusService): the form
        # page must not take the keyboard from the sign-in tab.
        self.hold: Callable[[], bool] = lambda: False
        self._lock = threading.Lock()
        self._jobs: queue.Queue[_Job | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._closing = False
        self._current: Future[Any] | None = None
        # Owned by the browser thread.
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None
        self._tabs: dict[str, Any] = {}
        self._had_tab = False

    # -- any thread ---------------------------------------------------------

    def run(self, fn: Callable[[Page], T], *, timeout: float = 120.0,
            reopen: bool = True) -> T:
        """Run fn(page) on the single browser thread and wait. Starts the browser and
        page if needed; with reopen=False a closed page raises BrowserClosed.
        Exceptions from fn propagate; closed-target errors become BrowserClosed.
        While hold() is true only reopen=False runs, which never takes the focus;
        anything else raises BrowserBusy."""
        return self._submit(fn, timeout, reopen, None)

    def run_tab(self, name: str, fn: Callable[[Page], T], *, timeout: float = 120.0,
                reopen: bool = True) -> T:
        """As run(), on a second page called `name` in the same context. The tab is
        brought to the front when first opened or reopened. Closing it does not affect
        run()'s page; with reopen=False a closed or never opened tab raises BrowserClosed."""
        return self._submit(fn, timeout, reopen, name)

    def _submit(self, fn: Callable[[Page], T], timeout: float, reopen: bool,
                tab: str | None) -> T:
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
            self._jobs.put((fn, reopen, future, tab))
        done, _ = wait([future], timeout)
        if not done:
            # A job still waiting is dropped. A running one cannot be interrupted.
            future.cancel()
            raise BrowserError(f"The browser did not finish within {timeout:g}s")
        return cast(T, future.result())

    def is_open(self) -> bool:
        return self._page is not None

    @property
    def closed(self) -> bool:
        """close() has been called; nothing can be run any more."""
        return self._closing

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
            while True:
                try:
                    job = self._jobs.get(timeout=_IDLE_CHECK_SECONDS)
                except queue.Empty:
                    self._check_alive()
                    continue
                if job is None:
                    break
                self._execute(*job)
        finally:
            self._shutdown()

    def _execute(self, fn: Callable[[Any], Any], reopen: bool, future: Future[Any],
                 tab: str | None) -> None:
        if not future.set_running_or_notify_cancel():
            return
        if self._closing:
            _resolve(future, error=BrowserError("The browser session is shut down"))
            return
        self._current = future
        try:
            page = self._ready_page(reopen) if tab is None else self._ready_tab(tab, reopen)
            result = fn(page)
        except BaseException as e:  # handed to the caller, never lost
            _resolve(future, error=self._translate(e, tab))
        else:
            _resolve(future, result=result)
        finally:
            self._current = None

    def _ready_page(self, reopen: bool) -> Any:
        self._check_alive()
        # Asked here, on the browser thread, so a sign-in tab opened meanwhile counts.
        if reopen and self.hold():
            raise BrowserBusy("A sign-in is in progress")
        if self._page is not None:
            if reopen and self._had_tab:
                self._page.bring_to_front()
            return self._page
        if not reopen:
            raise BrowserClosed("The page is closed")
        if self._context is not None:
            try:
                page = self._adopt(self._context.new_page())
                if self._had_tab:
                    page.bring_to_front()
                return page
            except Exception as e:
                logger.info("Browser no longer usable, restarting it: %s", type(e).__name__)
                self._discard_context()
        return self._launch()

    def _ready_tab(self, name: str, reopen: bool) -> Any:
        self._check_alive()
        page = self._tabs.get(name)
        if page is not None:
            return page
        if not reopen:
            raise BrowserClosed("The tab is closed")
        if self._context is None:
            # The browser's first page becomes the tab, so run() still has no page
            # and cannot mistake a blank one for a form it had open.
            page = self._launch(main=False)
        else:
            try:
                page = self._context.new_page()
            except Exception as e:
                logger.info("Could not open a tab: %s", type(e).__name__)
                if self._page is None:  # nothing of the owner's can be lost
                    self._discard_context()
                raise BrowserError("The browser tab could not be opened") from e
        self._tabs[name] = page
        self._had_tab = True
        page.on("close", lambda *_: self._forget_tab(name, page))
        page.on("crash", lambda *_: self._forget_tab(name, page))
        page.bring_to_front()
        return page

    def _launch(self, *, main: bool = True) -> Any:
        try:
            from playwright.sync_api import sync_playwright

            profile = self.profile_dir or settings.get_data_dir() / "browser_profile"
            profile.mkdir(parents=True, exist_ok=True)
            if self._playwright is None:
                self._playwright = sync_playwright().start()
            options: dict[str, Any] = {"headless": self.headless}
            if not self.headless:
                options["no_viewport"] = True  # the page follows the window size
            # The same browser the sign-in window uses, so the profile matches.
            chrome = find_system_chrome()
            if chrome:
                options["executable_path"] = chrome
            context = self._playwright.chromium.launch_persistent_context(
                str(profile), **options)
            self._context = context
            context.on("close", lambda *_: self._forget_context(context))
            pages = context.pages
            page = pages[0] if pages else context.new_page()
            if main:
                self._adopt(page)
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
        return page

    def _forget_page(self, page: Any) -> None:
        if self._page is page:
            self._page = None
            logger.info("Browser page closed")

    def _forget_tab(self, name: str, page: Any) -> None:
        if self._tabs.get(name) is page:
            del self._tabs[name]
            logger.info("Browser tab %s closed", name)

    def _forget_context(self, context: Any) -> None:
        if self._context is context:
            self._context = None
            self._page = None
            self._tabs.clear()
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
        for name, page in list(self._tabs.items()):
            if page.is_closed():
                self._forget_tab(name, page)

    def _translate(self, error: BaseException, tab: str | None) -> BaseException:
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
        page = self._page if tab is None else self._tabs.get(tab)
        if page is None or any(text in message for text in _GONE_MESSAGES):
            closed = BrowserClosed("The page or browser was closed")
            closed.__cause__ = error
            return closed
        return error

    def _discard_context(self) -> None:
        context, self._context, self._page = self._context, None, None
        self._tabs.clear()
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
