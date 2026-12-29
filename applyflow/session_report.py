"""How long each employer's sign-in lasts, from what was observed (SAD 13.7).

Sessions are only looked at when the app has a reason to, so both figures are
bounds: from first seen to seen gone, and from first seen to last seen alive.
"""

from __future__ import annotations

import logging
from datetime import datetime

from db.errors import NotFound

logger = logging.getLogger(__name__)


class SessionReport:
    def __init__(self, sessions, watchlist) -> None:
        self.sessions = sessions
        self.watchlist = watchlist

    def report(self) -> list[dict]:
        """One per watched company with needs_sign_in, by name: company_id, name,
        current_state, lifetimes_hours (expired_at - first_seen_at) and
        min_lifetimes_hours (last_seen_at - first_seen_at), ended spans only."""
        rows = []
        for company in self.watchlist.list_all():       # already ordered by name
            if not company.needs_sign_in:
                continue
            try:
                state = self.sessions.get(company.id).state
                spans = self.sessions.history(company.id)
            except NotFound:
                logger.debug("Company %d was removed while reporting", company.id)
                continue
            lifetimes: list[float] = []
            minimums: list[float] = []
            for span in spans:
                if span.expired_at is None:
                    continue
                try:
                    longest = _hours(span.first_seen_at, span.expired_at)
                    shortest = _hours(span.first_seen_at, span.last_seen_at)
                except (ValueError, TypeError):
                    logger.warning("Company %d has an unreadable session time", company.id)
                    continue
                lifetimes.append(longest)
                minimums.append(shortest)
            rows.append({
                "company_id": company.id, "name": company.name, "current_state": str(state),
                "lifetimes_hours": lifetimes, "min_lifetimes_hours": minimums,
            })
        return rows


def _hours(start: str, end: str) -> float:
    delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    return round(delta.total_seconds() / 3600, 2)
