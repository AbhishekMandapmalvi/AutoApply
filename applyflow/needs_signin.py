"""Scaffold stub (#130); implemented by #183. Contract: SAD-TASK-032."""

from __future__ import annotations

from applyflow.models import QueueItem


class NeedsSignin:
    def __init__(self, store, sessions, bus) -> None:
        self.store = store
        self.sessions = sessions
        self.bus = bus

    def waiting(self) -> list[QueueItem]:
        raise NotImplementedError

    def resume(self, company_id: int) -> int:
        """needs_signin -> prepared for that company; returns how many."""
        raise NotImplementedError
