"""Whether each employer's account portal is signed in (SAD-TASK-032 13.4).

The state is observed, never probed: only when the owner asks to sign in and
when an application is prepared. On a sign-in page the app navigates once and
then looks for the presence of a few elements and at the host of the address.
It never clicks or types, never reads a value, text, markup or picture of the
page, and never logs or stores the address or an error message from the page.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

from applyflow.browser_session import BrowserClosed, BrowserError
from applyflow.models import Page, SessionState, SessionStatus
from core.clock import Clock, SystemClock
from core.request_guard import DisallowedByRules, GuardError
from db.connection import connect
from db.errors import NotFound

logger = logging.getLogger(__name__)

PATTERNS_FILE = Path(__file__).resolve().parent / "session_patterns.json"
TAB = "signin"
POLL_SECONDS = 2.0
WATCH_SECONDS = 15 * 60.0
SIGNED_OUT_SECONDS = 10.0       # a portal can show "Sign in" while it is still loading
CALL_TIMEOUT = 200.0            # the queue may be preparing on the same browser thread
# Short, and only until the response starts, so the queue's looks are not held up.
NAVIGATE_TIMEOUT_MS = 20_000


@dataclass(frozen=True)
class SessionSpan:
    first_seen_at: str
    last_seen_at: str
    expired_at: str | None = None        # None while the session is believed to live


class SessionStatusService:
    def __init__(self, db_path: Path, browser, watchlist, guard, bus, *,
                 clock: Clock | None = None) -> None:
        self.db_path = db_path
        self.browser = browser
        self.watchlist = watchlist
        self.guard = guard
        self.bus = bus
        self.clock: Clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._stop: threading.Event | None = None       # of the newest sign-in
        self._thread: threading.Thread | None = None
        self._company: int | None = None                # of the newest sign-in
        self._deadline = 0.0
        self._patterns: dict | None = None
        if browser is not None:             # the report only reads
            browser.hold = self.signing_in

    def signing_in(self) -> bool:
        """The owner may be typing in the sign-in tab. Ends when the sign-in is seen,
        the tab or browser closes, the watch fails or is ended, and in any case at a
        time limit. Kept in memory only, so a restart clears it."""
        with self._lock:
            return (self._thread is not None and self._thread.is_alive()
                    and self._stop is not None and not self._stop.is_set()
                    and self.clock.monotonic() < self._deadline)

    def end_sign_in(self, company_id: int) -> None:
        """The owner says they have finished: stop watching that company's sign-in."""
        with self._lock:
            if self._company == company_id and self._stop is not None:
                self._stop.set()

    def classify(self, page: Page, platform: str) -> SessionState:   # read only
        patterns = self._load_patterns().get(platform)
        if patterns is None:
            return SessionState.UNKNOWN
        if _any_visible(page, patterns["signed_out_selectors"]):
            return SessionState.NO_SESSION
        if _any_visible(page, patterns["signed_in_selectors"]):
            return SessionState.SIGNED_IN
        return SessionState.UNKNOWN

    def list_all(self) -> list[SessionStatus]:
        """One per watched company that needs a sign-in."""
        return [self._status(c.id) for c in self.watchlist.list_all() if c.needs_sign_in]

    def get(self, company_id: int) -> SessionStatus:
        self.watchlist.get(company_id)                  # NotFound
        return self._status(company_id)

    def history(self, company_id: int) -> list[SessionSpan]:
        """Oldest first."""
        self.watchlist.get(company_id)                  # NotFound
        with connect(self.db_path) as conn:
            row = _row(conn, company_id)
        return _spans(row, company_id)

    def record(self, company_id: int, state: SessionState) -> SessionStatus:
        self.watchlist.get(company_id)                  # NotFound
        now = self.clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
        with connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = _row(conn, company_id)
            spans = _spans(row, company_id)
            stored = SessionState(row["state"]) if row else SessionState.NO_SESSION
            open_span = bool(spans) and spans[-1].expired_at is None
            if state == SessionState.SIGNED_IN:
                if open_span:
                    spans[-1] = replace(spans[-1], last_seen_at=now)
                else:
                    spans.append(SessionSpan(now, now))
                stored = SessionState.SIGNED_IN
            elif state in (SessionState.NO_SESSION, SessionState.EXPIRED):
                if open_span:
                    spans[-1] = replace(spans[-1], expired_at=now)
                stored = SessionState.EXPIRED if spans else SessionState.NO_SESSION
            first_seen_at = spans[-1].first_seen_at if spans else None
            expired_at = spans[-1].expired_at if spans else None
            conn.execute(
                "INSERT INTO account_sessions (company_id, state, first_seen_at, expired_at,"
                " checked_at, history_json) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(company_id) DO UPDATE SET state = excluded.state,"
                " first_seen_at = excluded.first_seen_at, expired_at = excluded.expired_at,"
                " checked_at = excluded.checked_at, history_json = excluded.history_json",
                (company_id, stored.value, first_seen_at, expired_at, now,
                 json.dumps([asdict(s) for s in spans])))
        logger.info("Company %d session observed: %s, stored: %s", company_id, state, stored)
        self.bus.publish("signin_updated", {"company_id": company_id, "status": stored.value})
        return SessionStatus(company_id, stored, first_seen_at, expired_at, now)

    def open_sign_in(self, company_id: int) -> None:
        """Show the portal in its own tab and watch it, on a thread; return at once.

        NotFound; DisallowedByRules if the company is not_monitored_rules;
        BrowserError after shutdown.
        """
        company = self.watchlist.get(company_id)
        if company.status == "not_monitored_rules":
            raise DisallowedByRules(f"company {company_id} may not be visited")
        if self.browser.closed:
            raise BrowserError("The browser session is shut down")
        url = company.careers_url or (company.board_id and f"https://{company.board_id}")
        with self._lock:
            if self._stop is not None:
                self._stop.set()
            stop = self._stop = threading.Event()
            self._company = company_id
            # The watch limit, plus the time the tab may wait for the browser.
            self._deadline = self.clock.monotonic() + WATCH_SECONDS + CALL_TIMEOUT
            self._thread = threading.Thread(
                target=self._sign_in, args=(company_id, str(company.platform), url, stop),
                name="signin", daemon=True)
            self._thread.start()

    # -- sign-in thread -------------------------------------------------------

    def _sign_in(self, company_id: int, platform: str, url: str | None,
                 stop: threading.Event) -> None:
        def navigate(page) -> None:
            if stop.is_set():       # a newer sign-in owns the tab now
                return
            page.bring_to_front()   # the owner asked for it, also if already open
            page.goto(url, wait_until="commit", timeout=NAVIGATE_TIMEOUT_MS)

        try:
            if not url:
                self._failed(company_id, "request_failed", stop)
                return
            self.guard.require(url)
            self.guard.wait_turn(url)
            if stop.is_set():
                return
            self.browser.run_tab(TAB, navigate, timeout=CALL_TIMEOUT)
            self._watch(company_id, platform, urlsplit(url).hostname, stop)
        except BrowserClosed:
            logger.info("Sign-in tab of company %d was closed", company_id)
        except (GuardError, BrowserError) as e:
            self._failed(company_id, e.code, stop)
        except NotFound:
            logger.info("Company %d was removed during sign-in", company_id)
        except Exception as e:
            # Only the type: a browser error message can carry page content.
            logger.warning("Sign-in of company %d failed: %s", company_id, type(e).__name__)
            self._failed(company_id, "request_failed", stop)

    def _watch(self, company_id: int, platform: str, host: str | None,
               stop: threading.Event) -> None:
        def look(page) -> SessionState:
            # Single sign-on pages on other hosts are left alone.
            if stop.is_set() or urlsplit(page.url).hostname != host:
                return SessionState.UNKNOWN
            return self.classify(page, platform)

        deadline = self.clock.monotonic() + WATCH_SECONDS
        signed_out_since: float | None = None
        recorded_signed_out = False
        while self.clock.monotonic() < deadline:
            self.clock.sleep(POLL_SECONDS)
            if stop.is_set():
                return
            try:
                state = self.browser.run_tab(TAB, look, timeout=CALL_TIMEOUT, reopen=False)
            except BrowserError:
                raise
            except Exception as e:      # usual while the page is navigating
                logger.debug("Sign-in page not readable: %s", type(e).__name__)
                state = SessionState.UNKNOWN
            if stop.is_set():
                return
            if state == SessionState.SIGNED_IN:
                self.record(company_id, state)
                return
            if state != SessionState.NO_SESSION:
                signed_out_since = None
                continue
            now = self.clock.monotonic()
            if signed_out_since is None:
                signed_out_since = now
            elif not recorded_signed_out and now - signed_out_since >= SIGNED_OUT_SECONDS:
                self.record(company_id, state)
                recorded_signed_out = True

    def _failed(self, company_id: int, code: str, stop: threading.Event) -> None:
        if stop.is_set():
            return
        logger.warning("Sign-in of company %d stopped: %s", company_id, code)
        try:
            status = self.get(company_id).state
        except NotFound:
            logger.info("Company %d was removed during sign-in", company_id)
            return
        self.bus.publish("signin_updated",
                         {"company_id": company_id, "status": status.value, "error": code})

    # -- helpers --------------------------------------------------------------

    def _status(self, company_id: int) -> SessionStatus:
        with connect(self.db_path) as conn:
            row = _row(conn, company_id)
        if row is None:
            return SessionStatus(company_id, SessionState.NO_SESSION)
        return SessionStatus(company_id, SessionState(row["state"]), row["first_seen_at"],
                             row["expired_at"], row["checked_at"])

    def _load_patterns(self) -> dict:
        if self._patterns is None:
            self._patterns = json.loads(PATTERNS_FILE.read_text(encoding="utf-8"))
        return self._patterns


def _any_visible(page: Page, selectors: list[str]) -> bool:
    # A count only: no value, text or markup leaves the page.
    return any(page.locator(f"{s} >> visible=true").count() > 0 for s in selectors)


def _row(conn: sqlite3.Connection, company_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM account_sessions WHERE company_id = ?", (company_id,)).fetchone()
    return row


def _spans(row: sqlite3.Row | None, company_id: int) -> list[SessionSpan]:
    if row is None:
        return []
    try:
        return [SessionSpan(**span) for span in json.loads(row["history_json"])]
    except (ValueError, TypeError):
        logger.warning("Session history of company %d is unreadable", company_id)
        return []
