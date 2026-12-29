"""Applications waiting for the owner to sign in (SAD 13.6).

An application whose portal asks for a sign-in waits in ``needs_signin`` while the
rest of the queue moves on, and returns to ``prepared`` once the session is seen
or the owner says they signed in. Database only: no browser, no network.

This applies only where the app's own browser prepares the form. When the owner
applies in their own browser nothing is prepared here, so nothing waits.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from applyflow.models import ItemState, QueueItem, SessionState
from applyflow.states import InvalidTransition
from db.errors import NotFound

if TYPE_CHECKING:
    from db.queue_store import QueueStore

logger = logging.getLogger(__name__)


class NeedsSignin:
    def __init__(self, store, sessions, bus) -> None:
        """Subscribes: signin_updated with status 'signed_in' -> resume(company_id)."""
        self.store: QueueStore = store
        self.sessions = sessions
        self.bus = bus
        bus.subscribe("signin_updated", self._on_signin)

    def waiting(self) -> list[QueueItem]:
        """State needs_signin, oldest first."""
        return self.store.list_items([ItemState.NEEDS_SIGNIN])

    def resume(self, company_id: int) -> int:
        """needs_signin -> prepared for that company; returns how many."""
        return self._move(company_id, ItemState.NEEDS_SIGNIN, ItemState.PREPARED, None)

    def signin_required(self, item: QueueItem) -> int:
        """Record that there is no session, then make the company's other prepared
        items wait too. Returns how many it moved."""
        if item.company_id is None:
            return 0
        self._record(item.company_id, SessionState.NO_SESSION)
        return self._move(item.company_id, ItemState.PREPARED, ItemState.NEEDS_SIGNIN,
                          "sign_in_required")

    def signed_in(self, item: QueueItem) -> None:
        if item.company_id is not None:
            self._record(item.company_id, SessionState.SIGNED_IN)

    def _on_signin(self, payload: dict) -> None:
        # An event with 'error' reports a failed attempt; its status is the old one.
        if payload.get("status") != SessionState.SIGNED_IN or payload.get("error"):
            return
        company_id = payload.get("company_id")
        if company_id is not None:
            self.resume(company_id)

    def _record(self, company_id: int, state: SessionState) -> None:
        try:
            self.sessions.record(company_id, state)
        except Exception:
            # The queue must keep moving whatever happens to the session record.
            logger.exception("Session of company %s not recorded", company_id)

    def _move(self, company_id: int, source: ItemState, target: ItemState,
              reason: str | None) -> int:
        moved = 0
        for item in self.store.list_items([source]):
            if item.company_id != company_id:
                continue
            try:
                self.store.transition(item.id, target, reason_code=reason)
            except (InvalidTransition, NotFound) as e:
                logger.info("Queue item %s changed meanwhile: %s", item.id, e)
                continue
            moved += 1
        if moved:
            logger.info("Company %s: %s items now %s", company_id, moved, target)
            self.bus.publish("queue_updated",
                             {"id": None, "state": str(target), "reason_code": reason})
        return moved
