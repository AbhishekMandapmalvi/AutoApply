"""Scaffold stub (#130); implemented by #156. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from applyflow.models import ItemState, NewQueueItem, QueueItem


class QueueStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def enqueue(self, new: NewQueueItem) -> tuple[QueueItem, bool]:
        """Idempotent on (platform, board_id, external_id): (item, created)."""
        raise NotImplementedError

    def get(self, item_id: int) -> QueueItem:                      # NotFound
        raise NotImplementedError

    def list_items(self, states: Sequence[ItemState] | None = None) -> list[QueueItem]:
        """Oldest first."""
        raise NotImplementedError

    def active(self) -> QueueItem | None:
        raise NotImplementedError

    def next_prepared(self) -> QueueItem | None:
        raise NotImplementedError

    def counts(self) -> dict[str, int]:             # every state, zero included
        raise NotImplementedError

    def transition(self, item_id: int, new: ItemState, *, reason_code: str | None = None,
                   reason_detail: str | None = None, unfilled: Sequence[dict] | None = None,
                   human_check: str | None = None,
                   submitted_by: str | None = None) -> QueueItem:
        """Atomic check-and-set. new=APPLIED raises EvidenceRequired. PREPARING
        increments attempts. A second active item raises InvalidTransition."""
        raise NotImplementedError

    def mark_applied(self, item_id: int, evidence_id: int,
                     application_id: int | None) -> QueueItem:
        """EvidenceRequired unless that evidence row belongs to this item."""
        raise NotImplementedError

    def recover(self) -> int:
        """preparing->prepared; ready, submitted->unknown (reason 'restarted')."""
        raise NotImplementedError
