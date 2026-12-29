"""Scaffold stub (#130); implemented by #159. Contract: SAD-TASK-032."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from applyflow.models import Detection, Evidence, Page

PATTERNS_FILE = Path(__file__).with_name("confirmation_patterns.json")
# {"greenhouse": {"confirm_url": [regex], "confirm_text": [regex],
#                 "error_selectors": [css], "form_selectors": [css]}}


class ConfirmationDetector:
    def __init__(self, patterns_file: Path = PATTERNS_FILE) -> None:
        self.patterns_file = patterns_file

    def classify(self, page: Page, platform: str) -> Detection:
        """Read only. CONFIRMED needs a pattern match; unsure is never CONFIRMED."""
        raise NotImplementedError


class EvidenceStore:
    def __init__(self, db_path: Path, evidence_dir: Path) -> None:
        self.db_path = db_path
        self.evidence_dir = evidence_dir

    def capture(self, page: Page, queue_id: int, detection: Detection) -> Evidence:
        """CONFIRMED only. Full-page PNG to evidence_dir/<queue_id>/, then the row."""
        raise NotImplementedError

    def add_owner_statement(self, *, queue_id: int | None = None,
                            application_id: int | None = None, note: str | None = None,
                            conn: sqlite3.Connection | None = None) -> Evidence:
        raise NotImplementedError

    def get(self, evidence_id: int) -> Evidence:                   # NotFound
        raise NotImplementedError

    def for_queue(self, queue_id: int) -> list[Evidence]:
        raise NotImplementedError

    def link_application(self, evidence_id: int, application_id: int) -> None:
        raise NotImplementedError
