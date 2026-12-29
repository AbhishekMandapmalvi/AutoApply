"""Scaffold stub (#130); implemented by #154. Contract: SAD-TASK-032."""

from __future__ import annotations

from pathlib import Path

from answers.models import LegalApproval
from core.events import EventBus


class TextChanged(Exception):
    code = "text_changed"


def text_hash(text: str) -> str:
    """sha256 hex of NFKC text with runs of whitespace collapsed. Case sensitive."""
    raise NotImplementedError


class LegalApprovals:
    def __init__(self, db_path: Path, bus: EventBus) -> None:
        self.db_path = db_path
        self.bus = bus

    def is_approved(self, employer: str, text: str) -> bool:
        raise NotImplementedError

    def require(self, employer: str, text: str) -> LegalApproval:
        """Existing record, or a new 'pending' one."""
        raise NotImplementedError

    def list_all(self, status: str | None = None) -> list[LegalApproval]:
        raise NotImplementedError

    def get(self, approval_id: int) -> LegalApproval:                  # NotFound
        raise NotImplementedError

    def approve(self, approval_id: int, expected_hash: str) -> LegalApproval:  # TextChanged
        raise NotImplementedError

    def withdraw(self, approval_id: int) -> LegalApproval:
        raise NotImplementedError

    def delete_all(self) -> int:
        raise NotImplementedError
