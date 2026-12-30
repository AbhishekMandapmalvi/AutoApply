"""Confirmation detection and evidence capture (SAD-TASK-032 5.7, #159).

Success is never assumed: a page is CONFIRMED only when no application form or
validation error is visible and a per-platform pattern matches the address or the
visible text. Patterns live in ``confirmation_patterns.json``.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from pathlib import Path

from applyflow.models import Detection, Evidence, EvidenceKind, Page, PageSignal
from db.connection import connect, utcnow
from db.errors import NotFound

logger = logging.getLogger(__name__)

PATTERNS_FILE = Path(__file__).with_name("confirmation_patterns.json")
# {"greenhouse": {"confirm_url": [regex], "confirm_text": [regex],
#                 "error_selectors": [css], "form_selectors": [css]}}

MAX_TEXT = 2000
_MAX_MATCHES = 20
_TEXT_TIMEOUT_MS = 5000
_SHOT_TIMEOUT_MS = 60_000


class ConfirmationDetector:
    def __init__(self, patterns_file: Path = PATTERNS_FILE) -> None:
        self.patterns_file = patterns_file
        self._patterns: dict | None = None

    def classify(self, page: Page, platform: str) -> Detection:
        """Read only. CONFIRMED needs a pattern match; unsure is never CONFIRMED."""
        if self._patterns is None:
            self._patterns = json.loads(Path(self.patterns_file).read_text(encoding="utf-8"))
        patterns = self._patterns.get(platform)
        if not isinstance(patterns, dict):
            logger.warning("No confirmation patterns for platform %s", platform)
            return Detection(PageSignal.FORM_GONE, url=page.url)
        try:
            return self._classify(page, patterns)
        except Exception as e:
            if page.is_closed():
                raise
            # Typically the page navigating under us: no signal, look again later.
            logger.debug("Page could not be read: %s", type(e).__name__)
            return Detection(PageSignal.FORM_GONE)

    def _classify(self, page: Page, patterns: dict) -> Detection:
        url = page.url
        form_open = any(
            _visible(frame, selector)
            for frame in page.frames
            for selector in patterns.get("form_selectors", ())
        )
        errors = _error_messages(page, patterns.get("error_selectors", ()))
        if form_open:
            if errors:
                return Detection(PageSignal.VALIDATION_ERROR, "; ".join(errors)[:MAX_TEXT], url)
            return Detection(PageSignal.FORM_OPEN, url=url)
        if not errors:
            # inner_text is rendered text only: the application page carries the
            # confirmation message inside a script before anything is submitted.
            text = page.locator("body").inner_text(timeout=_TEXT_TIMEOUT_MS).strip()
            url_match = any(re.search(p, url) for p in patterns.get("confirm_url", ()))
            text_match = any(
                re.search(p, text, re.IGNORECASE | re.MULTILINE)
                for p in patterns.get("confirm_text", ())
            )
            if text and (url_match or text_match):
                return Detection(PageSignal.CONFIRMED, text[:MAX_TEXT], url)
        return Detection(PageSignal.FORM_GONE, url=url)


def _visible(scope, selector: str) -> list:
    found = scope.locator(selector)
    matches = (found.nth(i) for i in range(min(found.count(), _MAX_MATCHES)))
    return [match for match in matches if match.is_visible()]


def _error_messages(page: Page, selectors) -> list[str]:
    """Messages of visible errors. A field marked invalid without a message of its
    own is reported by its label."""
    messages: list[str] = []
    unnamed: list[str] = []
    for selector in selectors:
        for element in _visible(page, selector):
            text = " ".join(element.inner_text(timeout=_TEXT_TIMEOUT_MS).split())
            if text:
                if text not in messages:
                    messages.append(text)
            elif element.get_attribute("aria-invalid") == "true":
                name = element.get_attribute("aria-label") or element.get_attribute("name")
                unnamed.append(name or "invalid field")
    return messages or unnamed


class EvidenceStore:
    def __init__(self, db_path: Path, evidence_dir: Path) -> None:
        self.db_path = db_path
        self.evidence_dir = evidence_dir

    def capture(self, page: Page, queue_id: int, detection: Detection) -> Evidence:
        """CONFIRMED only. Full-page PNG to evidence_dir/<queue_id>/, then the row."""
        text = detection.text.strip()[:MAX_TEXT]
        if detection.signal != PageSignal.CONFIRMED or not text:
            raise ValueError("confirmation evidence needs a confirmed page with text")
        folder = Path(self.evidence_dir).resolve() / str(int(queue_id))
        folder.mkdir(parents=True, exist_ok=True)
        stamp = utcnow().replace(":", "")
        shot = folder / f"confirmation-{stamp}-{uuid.uuid4().hex[:8]}.png"
        try:
            page.screenshot(path=str(shot), full_page=True, timeout=_SHOT_TIMEOUT_MS)
            with connect(self.db_path) as conn:
                evidence = _insert(
                    conn,
                    queue_id=queue_id,
                    kind=EvidenceKind.CONFIRMATION,
                    confirmation_text=text,
                    screenshot_path=str(shot),
                    url=detection.url or None,
                )
        except Exception:
            shot.unlink(missing_ok=True)
            raise
        logger.info("Confirmation evidence %d saved for queue item %d", evidence.id, queue_id)
        return evidence

    def add_confirmation(self, queue_id: int, text: str, url: str) -> Evidence:
        """A confirmation page seen in the owner's own browser: there is no screenshot."""
        text = text.strip()[:MAX_TEXT]
        if not text:
            raise ValueError("confirmation evidence needs text")
        with connect(self.db_path) as conn:
            return _insert(conn, queue_id=queue_id, kind=EvidenceKind.CONFIRMATION,
                           confirmation_text=text, url=url)

    def add_owner_statement(self, *, queue_id: int | None = None,
                            application_id: int | None = None, note: str | None = None,
                            conn: sqlite3.Connection | None = None) -> Evidence:
        """With conn, the row joins the caller's transaction (no commit here)."""
        if queue_id is None and application_id is None:
            raise ValueError("evidence needs a queue item or an application")
        def insert(target: sqlite3.Connection) -> Evidence:
            return _insert(target, kind=EvidenceKind.OWNER_STATEMENT, queue_id=queue_id,
                           application_id=application_id, note=note)

        if conn is not None:
            return insert(conn)
        with connect(self.db_path) as own:
            return insert(own)

    def get(self, evidence_id: int) -> Evidence:                   # NotFound
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
        if row is None:
            raise NotFound(f"evidence {evidence_id}")
        return _from_row(row)

    def for_queue(self, queue_id: int) -> list[Evidence]:
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM evidence WHERE queue_id = ? ORDER BY id", (queue_id,)
            ).fetchall()
        return [_from_row(row) for row in rows]

    def link_application(self, evidence_id: int, application_id: int) -> None:
        with connect(self.db_path) as conn:
            cursor = conn.execute(
                "UPDATE evidence SET application_id = ? WHERE id = ?",
                (application_id, evidence_id),
            )
            if cursor.rowcount == 0:
                raise NotFound(f"evidence {evidence_id}")


def _insert(conn: sqlite3.Connection, *, kind: EvidenceKind, queue_id: int | None = None,
            application_id: int | None = None, confirmation_text: str | None = None,
            screenshot_path: str | None = None, url: str | None = None,
            note: str | None = None) -> Evidence:
    captured_at = utcnow()
    cursor = conn.execute(
        "INSERT INTO evidence (queue_id, application_id, kind, confirmation_text,"
        " screenshot_path, url, note, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (queue_id, application_id, kind.value, confirmation_text, screenshot_path, url,
         note, captured_at),
    )
    return Evidence(cursor.lastrowid or 0, queue_id, application_id, kind,
                    confirmation_text, screenshot_path, url, note, captured_at)


def _from_row(row: sqlite3.Row) -> Evidence:
    return Evidence(
        row["id"], row["queue_id"], row["application_id"], EvidenceKind(row["kind"]),
        row["confirmation_text"], row["screenshot_path"], row["url"], row["note"],
        row["captured_at"],
    )
