"""Scaffold stub (#130); implemented by #135. Contract: SAD-TASK-032."""

from __future__ import annotations

from pathlib import Path

from monitor.models import Company, Resolution

STARTING_FILE = Path(__file__).resolve().parent.parent / "monitor" / "starting_watchlist.json"
# format: {"companies": [{"name": str, "platform": str|null, "board_id": str|null,
#                         "careers_url": str|null}]}


class WatchlistStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def add(self, name: str, careers_url: str | None = None,
            unattended_submit: bool = False) -> Company:
        """status 'resolving'. Raises db.errors.Duplicate, ValueError."""
        raise NotImplementedError

    def get(self, company_id: int) -> Company:          # NotFound
        raise NotImplementedError

    def list_all(self) -> list[Company]:                # ordered by name
        raise NotImplementedError

    def list_resolving(self) -> list[Company]:
        raise NotImplementedError

    def update(self, company_id: int, *, name: str | None = None,
               careers_url: str | None = None, enabled: bool | None = None,
               unattended_submit: bool | None = None) -> Company:
        """A changed careers_url (or name without one) returns to 'resolving'."""
        raise NotImplementedError

    def delete(self, company_id: int) -> None:          # NotFound
        raise NotImplementedError

    def apply_resolution(self, company_id: int, resolution: Resolution) -> Company:
        """A board already watched becomes not_yet_supported / duplicate_company."""
        raise NotImplementedError

    def set_status(self, company_id: int, status: str, reason_code: str | None) -> None:
        raise NotImplementedError

    def record_poll(self, company_id: int, *, ok: bool, at: str,
                    error_code: str | None = None, etag: str | None = None,
                    last_modified: str | None = None) -> None:
        """Store etag/last_modified only when ok."""
        raise NotImplementedError

    def load_starting_file(self, path: Path = STARTING_FILE) -> tuple[int, int]:
        """(added, skipped). Entries with platform and board_id are stored as
        supported without a network call."""
        raise NotImplementedError
