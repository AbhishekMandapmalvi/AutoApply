"""Scaffold stub (#130); implemented by #188. Contract: SAD-TASK-032."""

from __future__ import annotations


class SessionReport:
    def __init__(self, sessions, watchlist) -> None:
        self.sessions = sessions
        self.watchlist = watchlist

    def report(self) -> list[dict]:
        """{"company_id","name","lifetimes_hours": [float], "current_state"}"""
        raise NotImplementedError
