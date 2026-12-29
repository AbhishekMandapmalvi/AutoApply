"""Scaffold stub (#130); implemented by #182. Contract: SAD-TASK-032."""

from __future__ import annotations

from pathlib import Path

from applyflow.models import Page, SessionState, SessionStatus


class SessionStatusService:
    def __init__(self, db_path: Path, browser, watchlist, guard, bus) -> None:
        self.db_path = db_path
        self.browser = browser
        self.watchlist = watchlist
        self.guard = guard
        self.bus = bus

    def classify(self, page: Page, platform: str) -> SessionState:   # read only
        raise NotImplementedError

    def list_all(self) -> list[SessionStatus]:
        raise NotImplementedError

    def get(self, company_id: int) -> SessionStatus:
        raise NotImplementedError

    def record(self, company_id: int, state: SessionState) -> SessionStatus:
        raise NotImplementedError

    def open_sign_in(self, company_id: int) -> None:
        """Hand the portal page to the browser thread and return at once."""
        raise NotImplementedError
