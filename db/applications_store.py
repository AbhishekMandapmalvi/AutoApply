"""Applications recorded by hand or by the apply queue (SAD 5.7, #145).

A row whose status is failed, unknown or error is an attempt, not an application:
it never counts as applied and never blocks a new attempt.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import uuid
from pathlib import Path

from applyflow.models import QueueItem
from db.connection import connect, utcnow
from db.errors import NotFound

logger = logging.getLogger(__name__)

ATTEMPT_STATUSES = ("failed", "unknown", "error")
MANUAL_STATUSES = ("applied", "failed", "unknown")


class AlreadyApplied(Exception):
    code = "already_applied"


def _live_id(conn: sqlite3.Connection, platform: str, external_id: str) -> int | None:
    """Id of the row that counts as an application to this posting, if any."""
    row = conn.execute(
        "SELECT id FROM applications WHERE external_id = ? AND platform = ? "
        "AND status NOT IN (?, ?, ?)",
        (external_id, platform, *ATTEMPT_STATUSES),
    ).fetchone()
    return None if row is None else row["id"]


def _free_form_id(company: str, job_title: str, apply_url: str) -> str:
    """With an address, the same entry twice is one application; without, unknowable."""
    if not apply_url:
        return f"manual-{uuid.uuid4().hex}"
    key = "\n".join((company.casefold(), job_title.casefold(), apply_url))
    return f"manual-{hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]}"


def _insert(conn: sqlite3.Connection, **values: object) -> int:
    columns = ", ".join(values)          # column names come from this module only
    marks = ", ".join("?" for _ in values)
    cursor = conn.execute(
        f"INSERT INTO applications ({columns}) VALUES ({marks})", tuple(values.values())
    )
    return cursor.lastrowid  # type: ignore[return-value]


class ApplicationsStore:
    def __init__(self, db_path: Path, evidence) -> None:
        self.db_path = db_path
        self.evidence = evidence

    def is_applied(self, platform: str, external_id: str) -> bool:
        """A row whose status is not failed, unknown or error."""
        with connect(self.db_path) as conn:
            return _live_id(conn, platform, external_id) is not None

    def uses_resume(self, path: str) -> bool:
        with connect(self.db_path) as conn:
            return conn.execute(
                "SELECT 1 FROM applications WHERE resume_path = ? LIMIT 1", (path,)
            ).fetchone() is not None

    def create_manual(self, *, job_title: str, company: str, apply_url: str = "",
                      location: str | None = None, platform: str = "manual",
                      external_id: str | None = None, posting_id: int | None = None,
                      match_score: int = 0, status: str = "applied",
                      applied_at: str | None = None, notes: str | None = None) -> int:
        """status in applied|failed|unknown. 'applied' writes the owner_statement
        evidence in the same transaction. AlreadyApplied."""
        if status not in MANUAL_STATUSES:
            raise ValueError(f"invalid status: {status}")
        external_id = external_id or _free_form_id(company, job_title, apply_url)
        now = utcnow()
        with connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")  # no second writer between check and insert
            if _live_id(conn, platform, external_id) is not None:
                raise AlreadyApplied
            application_id = _insert(
                conn, external_id=external_id, platform=platform, job_title=job_title,
                company=company, location=location, apply_url=apply_url,
                match_score=match_score, status=status, applied_at=applied_at or now,
                updated_at=now, notes=notes, source="manual", posting_id=posting_id,
            )
            if status == "applied":
                self.evidence.add_owner_statement(
                    application_id=application_id, note=notes, conn=conn)
        logger.info("Recorded application %d by hand (%s)", application_id, status)
        return application_id

    def create_from_queue(self, item: QueueItem, status: str,
                          resume_path: str | None) -> int:
        """source 'queue'. Call for applied (after evidence), failed and unknown.
        Updates the earlier failed/unknown row of the same attempt instead of adding."""
        if status not in MANUAL_STATUSES:
            raise ValueError(f"invalid status: {status}")
        now = utcnow()
        with connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            live = _live_id(conn, item.platform, item.external_id)
            if live is not None:  # already recorded, possibly by hand: keep that row
                return live
            earlier = conn.execute(
                "SELECT id FROM applications WHERE external_id = ? AND platform = ? "
                "AND source = 'queue' AND status IN ('failed', 'unknown') "
                "ORDER BY id DESC LIMIT 1",
                (item.external_id, item.platform),
            ).fetchone()
            if earlier is not None:
                conn.execute(
                    "UPDATE applications SET status = ?, resume_path = ?, "
                    "applied_at = ?, updated_at = ? WHERE id = ?",
                    (status, resume_path, now, now, earlier["id"]),
                )
                return int(earlier["id"])
            posting = conn.execute(
                "SELECT location, score FROM postings WHERE id = ?", (item.posting_id,)
            ).fetchone()
            return _insert(
                conn, external_id=item.external_id, platform=item.platform,
                job_title=item.title, company=item.company,
                location=posting["location"] if posting else None,
                apply_url=item.apply_url,
                match_score=posting["score"] if posting else 0,
                resume_path=resume_path, status=status, applied_at=now, updated_at=now,
                source="queue", posting_id=item.posting_id,
            )

    def set_status(self, application_id: int, status: str, notes: str | None) -> None:
        """PATCH path. Changing to 'applied' also records an owner_statement."""
        try:
            with connect(self.db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT status FROM applications WHERE id = ?", (application_id,)
                ).fetchone()
                if row is None:
                    raise NotFound(application_id)
                conn.execute(
                    "UPDATE applications SET status = ?, notes = ?, updated_at = ? "
                    "WHERE id = ?",
                    (status, notes, utcnow(), application_id),
                )
                if status == "applied" and row["status"] != "applied":
                    self.evidence.add_owner_statement(
                        application_id=application_id, note=notes, conn=conn)
        except sqlite3.IntegrityError as e:  # another row already holds this posting
            logger.info("Status change refused for application %d: %s", application_id, e)
            raise AlreadyApplied from e
