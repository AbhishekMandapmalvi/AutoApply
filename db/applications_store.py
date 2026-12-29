"""Scaffold stub (#130); implemented by #145. Contract: SAD-TASK-032."""

from __future__ import annotations

from pathlib import Path

from applyflow.models import QueueItem


class AlreadyApplied(Exception):
    code = "already_applied"


class ApplicationsStore:
    def __init__(self, db_path: Path, evidence) -> None:
        self.db_path = db_path
        self.evidence = evidence

    def is_applied(self, platform: str, external_id: str) -> bool:
        """A row whose status is not failed, unknown or error."""
        raise NotImplementedError

    def create_manual(self, *, job_title: str, company: str, apply_url: str = "",
                      location: str | None = None, platform: str = "manual",
                      external_id: str | None = None, posting_id: int | None = None,
                      match_score: int = 0, status: str = "applied",
                      applied_at: str | None = None, notes: str | None = None) -> int:
        """status in applied|failed|unknown. 'applied' writes the owner_statement
        evidence in the same transaction. AlreadyApplied."""
        raise NotImplementedError

    def create_from_queue(self, item: QueueItem, status: str,
                          resume_path: str | None) -> int:
        """source 'queue'. Call for applied (after evidence), failed and unknown.
        Updates the earlier failed/unknown row of the same attempt instead of adding."""
        raise NotImplementedError

    def set_status(self, application_id: int, status: str, notes: str | None) -> None:
        """PATCH path. Changing to 'applied' also records an owner_statement."""
        raise NotImplementedError
