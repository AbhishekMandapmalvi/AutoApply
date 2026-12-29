"""Scaffold stub (#130); implemented by #160. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from applyflow.models import Evidence, QueueItem
from applyflow.protocols import FormPreparer, SubmitGate
from core.clock import Clock
from core.events import EventBus


class QueueError(Exception):
    """code: queue_empty | queue_busy | item_awaiting_owner | unsupported_platform"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class QueueService:
    def __init__(
        self, *, store, postings, watchlist, coverage, coverage_store, legal, resume,
        applications, evidence, detector, browser, guard,
        preparers: Mapping[str, FormPreparer], gate: SubmitGate, bus: EventBus,
        clock: Clock, needs_signin=None,
        human_check: Callable[[object], str | None] | None = None,
    ) -> None:
        self.store = store
        self.postings = postings
        self.watchlist = watchlist
        self.coverage = coverage
        self.coverage_store = coverage_store
        self.legal = legal
        self.resume = resume
        self.applications = applications
        self.evidence = evidence
        self.detector = detector
        self.browser = browser
        self.guard = guard
        self.preparers = preparers
        self.gate = gate
        self.bus = bus
        self.clock = clock
        self.needs_signin = needs_signin
        self.human_check = human_check

    def refresh(self) -> int:
        """Enqueue actionable postings with 'complete' coverage, a preparer and no
        earlier application; dismiss prepared items whose posting closed
        ('posting_closed'), was dismissed or applied by hand. Returns added."""
        raise NotImplementedError

    def open(self, item_id: int, *, auto_advance: bool = True) -> QueueItem:
        """Check state, resume and busy; move to preparing; hand to the queue thread;
        return at once. QueueError, ResumeError, InvalidTransition."""
        raise NotImplementedError

    def open_next(self, *, auto_advance: bool = True) -> QueueItem:
        raise NotImplementedError

    def release(self, item_id: int) -> QueueItem:        # ready -> prepared
        raise NotImplementedError

    def mark_submitted(self, item_id: int) -> QueueItem:
        raise NotImplementedError

    def record_outcome(self, item_id: int, outcome: str, note: str | None = None) -> QueueItem:
        """applied|failed|unknown, from ready, submitted, unknown or failed (via
        submitted when ready). 'applied' records an owner_statement."""
        raise NotImplementedError

    def retry(self, item_id: int) -> QueueItem:          # -> prepared
        raise NotImplementedError

    def dismiss(self, item_id: int) -> QueueItem:
        raise NotImplementedError

    def evidence_for(self, item_id: int) -> list[Evidence]:
        raise NotImplementedError

    def screenshot_path(self, item_id: int, evidence_id: int) -> Path:
        """Only inside the data directory. NotFound."""
        raise NotImplementedError

    def approval_preview(self) -> tuple[list[int], list[int]]:
        """(unattended candidates, one click): candidates are prepared items with
        complete coverage and an opted-in company, if the gate can ever allow."""
        raise NotImplementedError

    def approve_all(self) -> tuple[list[int], list[int]]:
        """Same split; candidates are processed one by one on the queue thread."""
        raise NotImplementedError

    def start(self) -> None:            # store.recover(), queue + watcher thread
        raise NotImplementedError

    def stop(self, timeout: float = 10.0) -> None:
        raise NotImplementedError
