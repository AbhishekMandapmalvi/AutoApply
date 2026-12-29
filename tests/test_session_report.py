"""Session-lifetime report (#188), on seeded observations."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

from applyflow.models import SessionState, SessionStatus
from applyflow.session_report import SessionReport
from applyflow.session_status import SessionSpan, SessionStatusService
from core.clock import FakeClock
from core.events import EventBus
from db.database import Database
from db.errors import NotFound
from db.watchlist_store import WatchlistStore


class Watchlist:
    def __init__(self, *companies):
        self.companies = companies

    def list_all(self):
        return list(self.companies)


class Sessions:
    def __init__(self, spans):
        self.spans = spans

    def get(self, company_id):
        if company_id not in self.spans:
            raise NotFound("gone")
        return SessionStatus(company_id, SessionState.EXPIRED)

    def history(self, company_id):
        return self.spans[company_id]


def company(company_id, needs_sign_in=True):
    return SimpleNamespace(id=company_id, name=f"c{company_id}", needs_sign_in=needs_sign_in)


def test_lifetimes_of_ended_sessions_only():
    spans = [
        SessionSpan("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", "2026-01-02T23:30:00Z"),
        SessionSpan("2026-01-03T00:00:00Z", "2026-01-03T00:20:00Z", "2026-01-03T01:00:00Z"),
        SessionSpan("2026-01-04T00:00:00Z", "2026-01-05T00:00:00Z"),        # still alive
        SessionSpan("broken", "2026-01-05T00:00:00Z", "2026-01-06T00:00:00Z"),
    ]
    report = SessionReport(
        Sessions({1: spans, 3: []}),
        Watchlist(company(1), company(2, needs_sign_in=False), company(3), company(4)))
    assert report.report() == [
        {"company_id": 1, "name": "c1", "current_state": "expired",
         "lifetimes_hours": [47.5, 1.0], "min_lifetimes_hours": [24.0, 0.33]},
        {"company_id": 3, "name": "c3", "current_state": "expired",
         "lifetimes_hours": [], "min_lifetimes_hours": []},
    ]                               # 2 needs no sign-in; 4 was removed meanwhile


def test_report_on_the_real_stores(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with sqlite3.connect(path) as conn:
        for name in ("beta", "Alpha"):
            conn.execute(
                "INSERT INTO watched_companies (name, needs_sign_in, created_at, updated_at)"
                " VALUES (?, 1, 'x', 'x')", (name,))
    watchlist, clock = WatchlistStore(path), FakeClock()
    sessions = SessionStatusService(path, None, watchlist, None, EventBus(), clock=clock)
    sessions.record(1, SessionState.SIGNED_IN)
    clock.advance(5400)
    sessions.record(1, SessionState.NO_SESSION)
    rows = SessionReport(sessions, watchlist).report()
    assert [(r["name"], r["current_state"], r["lifetimes_hours"]) for r in rows] == [
        ("Alpha", "no_session", []), ("beta", "expired", [1.5])]
