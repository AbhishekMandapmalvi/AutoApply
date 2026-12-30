"""Owner approvals of legal texts, per employer and exact text (FR-032-060).

A record is identified by (employer, hash of the text), so a changed text is a new
pending record. Only an ``approved`` record ever allows a form to be accepted.
Logs carry ids and counts, never the text or the employer.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import unicodedata
from pathlib import Path

from answers.models import LegalApproval
from core.events import EventBus
from db.connection import connect, utcnow
from db.errors import NotFound

logger = logging.getLogger(__name__)

STATUSES = ("pending", "approved", "withdrawn")
_MAX_ID = 2**63 - 1  # larger ids overflow SQLite


class TextChanged(Exception):
    code = "text_changed"


def text_hash(text: str) -> str:
    """sha256 hex of NFKC text with runs of whitespace collapsed. Case sensitive."""
    normalised = " ".join(unicodedata.normalize("NFKC", text).split())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def _record(row: sqlite3.Row) -> LegalApproval:
    return LegalApproval(
        id=row["id"], employer=row["employer"], text_hash=row["text_hash"],
        text=row["text"], status=row["status"], first_seen_at=row["first_seen_at"],
        approved_at=row["approved_at"], withdrawn_at=row["withdrawn_at"],
    )


class LegalApprovals:
    def __init__(self, db_path: Path, bus: EventBus) -> None:
        self.db_path = db_path
        self.bus = bus

    def is_approved(self, employer: str, text: str) -> bool:
        if not text.strip():
            return False
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT status FROM legal_approvals WHERE employer = ? AND text_hash = ?",
                (employer.strip(), text_hash(text)),
            ).fetchone()
        return row is not None and row["status"] == "approved"

    def require(self, employer: str, text: str) -> LegalApproval:
        """Existing record, or a new 'pending' one."""
        key = (employer.strip(), text_hash(text))
        with connect(self.db_path) as conn:
            created = conn.execute(
                "INSERT OR IGNORE INTO legal_approvals "
                "(employer, text_hash, text, first_seen_at) VALUES (?, ?, ?, ?)",
                (*key, text, utcnow()),
            ).rowcount == 1
            record = _record(conn.execute(
                "SELECT * FROM legal_approvals WHERE employer = ? AND text_hash = ?", key,
            ).fetchone())
        if created:
            logger.info("Legal text %d queued for approval", record.id)
            self._publish()
        return record

    def list_all(self, status: str | None = None) -> list[LegalApproval]:
        sql = "SELECT * FROM legal_approvals"
        params: tuple[str, ...] = ()
        if status is not None:
            sql, params = sql + " WHERE status = ?", (status,)
        with connect(self.db_path) as conn:
            rows = conn.execute(sql + " ORDER BY id", params).fetchall()
        return [_record(row) for row in rows]

    def list_needed(self, status: str | None = None) -> list[LegalApproval]:
        """list_all without the pending texts that only filtered-out postings ask for."""
        with connect(self.db_path) as conn:
            hidden = {row[0] for row in conn.execute(
                "SELECT asked.value FROM posting_coverage c"
                " JOIN postings p ON p.id = c.posting_id, json_each(c.legal_pending_json) asked"
                " GROUP BY asked.value HAVING MAX(p.fits) = 0")}
        return [a for a in self.list_all(status) if a.status != "pending" or a.id not in hidden]

    def get(self, approval_id: int) -> LegalApproval:                  # NotFound
        row = None
        if 0 < approval_id <= _MAX_ID:
            with connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT * FROM legal_approvals WHERE id = ?", (approval_id,),
                ).fetchone()
        if row is None:
            raise NotFound(f"legal approval {approval_id}")
        return _record(row)

    def approve(self, approval_id: int, expected_hash: str) -> LegalApproval:  # TextChanged
        """Approve the text the owner read, identified by the hash shown with it."""
        record = self.get(approval_id)
        if expected_hash != record.text_hash or text_hash(record.text) != record.text_hash:
            raise TextChanged(f"legal approval {approval_id}")
        if record.status == "approved":
            return record
        return self._set_status(
            approval_id,
            "UPDATE legal_approvals SET status = 'approved', approved_at = ?, "
            "withdrawn_at = NULL WHERE id = ?",
        )

    def withdraw(self, approval_id: int) -> LegalApproval:
        record = self.get(approval_id)
        if record.status == "withdrawn":
            return record
        return self._set_status(
            approval_id,
            "UPDATE legal_approvals SET status = 'withdrawn', withdrawn_at = ? WHERE id = ?",
        )

    def delete_all(self) -> int:
        with connect(self.db_path) as conn:
            count = conn.execute("DELETE FROM legal_approvals").rowcount
        if count:
            logger.info("Deleted %d legal approvals", count)
            self._publish()
        return count

    def _set_status(self, approval_id: int, sql: str) -> LegalApproval:
        with connect(self.db_path) as conn:
            conn.execute(sql, (utcnow(), approval_id))
        record = self.get(approval_id)
        logger.info("Legal text %d is now %s", approval_id, record.status)
        self._publish()
        return record

    def _publish(self) -> None:
        with connect(self.db_path) as conn:
            pending = conn.execute(
                "SELECT COUNT(*) FROM legal_approvals WHERE status = 'pending'",
            ).fetchone()[0]
        self.bus.publish("legal_updated", {"pending": pending})
