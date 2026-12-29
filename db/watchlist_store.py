"""Watched companies (table ``watched_companies``). Contract: SAD-TASK-032 5.3.

Duplicates are a second entry with the same name, the same careers page address or
the same platform and board, compared without regard to case.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from db.connection import connect, utcnow
from db.errors import Duplicate, NotFound
from monitor.models import (
    FOUND_BY_NAME_GUESS,
    FOUND_BY_OWNER,
    Company,
    Platform,
    Resolution,
)

logger = logging.getLogger(__name__)

STARTING_FILE = Path(__file__).resolve().parent.parent / "monitor" / "starting_watchlist.json"
# format: {"companies": [{"name": str, "platform": str|null, "board_id": str|null,
#                         "careers_url": str|null}]}

MAX_NAME = 200
MAX_URL = 2000

# Waits before a temporary lookup failure is tried again; after the last, give up.
RETRY_DELAYS = (timedelta(minutes=10), timedelta(hours=1), timedelta(hours=4),
                timedelta(hours=24))


class BoardChanged(Exception):
    """The board to confirm is not the company's board any more."""


class InvalidUrl(ValueError):
    """The careers page address is not an http(s) URL."""


@dataclass(frozen=True)
class _Entry:
    name: str
    careers_url: str | None
    platform: Platform | None
    board_id: str | None


def _clean_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("company name is required")
    if len(name.strip()) > MAX_NAME:
        raise ValueError("company name is too long")
    return name.strip()


def _clean_url(url: object) -> str | None:
    if url is None:
        return None
    if not isinstance(url, str):
        raise InvalidUrl("careers URL must be text")
    url = url.strip()
    if not url:
        return None
    if len(url) > MAX_URL or any(c.isspace() or not c.isprintable() for c in url):
        raise InvalidUrl("careers URL is too long or malformed")
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError as e:
        raise InvalidUrl("careers URL is malformed") from e
    if parts.scheme.lower() not in ("http", "https") or not host:
        raise InvalidUrl("careers URL must start with http:// or https://")
    return url


def _url_key(url: str) -> str:
    return url.rstrip("/").casefold()


def _find_duplicate(conn: sqlite3.Connection, entry: _Entry,
                    exclude_id: int | None = None) -> str | None:
    """Which of name, URL or board another company already has, or None."""
    rows = conn.execute(
        "SELECT id, name, careers_url, platform, board_id FROM watched_companies")
    for row in rows:
        if row["id"] == exclude_id:
            continue
        if row["name"].casefold() == entry.name.casefold():
            return "name"
        if (entry.careers_url and row["careers_url"]
                and _url_key(row["careers_url"]) == _url_key(entry.careers_url)):
            return "careers URL"
        if (entry.board_id and row["board_id"] and row["platform"] == entry.platform
                and row["board_id"].casefold() == entry.board_id.casefold()):
            return "board"
    return None


def _company(row: sqlite3.Row) -> Company:
    return Company(
        id=row["id"],
        name=row["name"],
        careers_url=row["careers_url"],
        platform=Platform(row["platform"]) if row["platform"] else None,
        board_id=row["board_id"],
        status=row["status"],
        reason_code=row["reason_code"],
        needs_sign_in=bool(row["needs_sign_in"]),
        enabled=bool(row["enabled"]),
        unattended_submit=bool(row["unattended_submit"]),
        etag=row["etag"],
        last_modified=row["last_modified"],
        last_polled_at=row["last_polled_at"],
        last_poll_ok=None if row["last_poll_ok"] is None else bool(row["last_poll_ok"]),
        last_error_code=row["last_error_code"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        found_by=row["found_by"] or "",
        lookup_attempts=row["lookup_attempts"],
        retry_at=row["retry_at"],
        limit_count=row["limit_count"],
        limit_days=row["limit_days"],
    )


def _require(conn: sqlite3.Connection, company_id: int) -> Company:
    row = conn.execute(
        "SELECT * FROM watched_companies WHERE id = ?", (company_id,)).fetchone()
    if row is None:
        raise NotFound(f"company {company_id}")
    return _company(row)


def _read_starting_file(path: Path) -> list[_Entry]:
    """The whole file is checked before anything is stored."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise ValueError("the starting list could not be read") from e
    items = data.get("companies") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("the starting list has no 'companies' list")
    entries = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("a starting list entry is not an object")
        platform, board_id = item.get("platform"), item.get("board_id")
        if board_id is not None and (
                not isinstance(board_id, str) or not board_id.strip() or len(board_id) > MAX_URL):
            raise ValueError("a starting list entry has an invalid board_id")
        entries.append(_Entry(
            name=_clean_name(item.get("name")),
            careers_url=_clean_url(item.get("careers_url")),
            platform=None if platform is None else Platform(platform),
            board_id=None if board_id is None else board_id.strip(),
        ))
    return entries


class WatchlistStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """A transaction that holds the write lock, so check-then-write cannot race."""
        try:
            with connect(self.db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
        except sqlite3.IntegrityError as e:
            if "UNIQUE" not in str(e):
                raise
            raise Duplicate("company is already watched") from e

    def add(self, name: str, careers_url: str | None = None,
            unattended_submit: bool = False) -> Company:
        """status 'resolving'. Raises db.errors.Duplicate, ValueError."""
        entry = _Entry(_clean_name(name), _clean_url(careers_url), None, None)
        now = utcnow()
        with self._write() as conn:
            clash = _find_duplicate(conn, entry)
            if clash:
                raise Duplicate(f"a company with this {clash} is already watched")
            cur = conn.execute(
                "INSERT INTO watched_companies (name, careers_url, unattended_submit,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (entry.name, entry.careers_url, int(unattended_submit), now, now))
            company = _require(conn, cur.lastrowid or 0)
        logger.info("Company %d added", company.id)
        return company

    def get(self, company_id: int) -> Company:          # NotFound
        with connect(self.db_path) as conn:
            return _require(conn, company_id)

    def list_all(self) -> list[Company]:                # ordered by name
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM watched_companies").fetchall()
        return sorted((_company(r) for r in rows), key=lambda c: (c.name.casefold(), c.id))

    def list_resolving(self) -> list[Company]:
        """New lookups, and temporary failures whose retry is due."""
        with connect(self.db_path) as conn:
            # Workday companies added before there was a reader are resolved once more.
            conn.execute(
                "UPDATE watched_companies SET status = 'resolving', reason_code = NULL,"
                " updated_at = ? WHERE reason_code = 'workday_from_m6'"
                " AND careers_url IS NOT NULL AND careers_url <> ''", (utcnow(),))
            rows = conn.execute(
                "SELECT * FROM watched_companies WHERE status = 'resolving'"
                " OR (status = 'not_yet_supported' AND enabled = 1 AND retry_at <= ?)"
                " ORDER BY id", (utcnow(),)
            ).fetchall()
        return [_company(r) for r in rows]

    def update(self, company_id: int, *, name: str | None = None,
               careers_url: str | None = None, enabled: bool | None = None,
               unattended_submit: bool | None = None, limit_count: int | None = None,
               limit_days: int | None = None) -> Company:
        """A changed careers_url (or name without one) returns to 'resolving'.

        None leaves a field as it is; an empty ``careers_url`` removes the address.
        """
        with self._write() as conn:
            old = _require(conn, company_id)
            new_name = old.name if name is None else _clean_name(name)
            new_url = old.careers_url if careers_url is None else _clean_url(careers_url)
            url_changed = new_url != old.careers_url
            resolve = url_changed or (new_name != old.name and not new_url)
            # Only what changed can clash; an older clash must not block a switch.
            if new_name != old.name or url_changed:
                clash = _find_duplicate(
                    conn, _Entry(new_name, new_url if url_changed else None, None, None),
                    exclude_id=company_id)
                if clash:
                    raise Duplicate(f"a company with this {clash} is already watched")
            values: dict[str, object] = {
                "name": new_name,
                "careers_url": new_url,
                "enabled": int(old.enabled if enabled is None else enabled),
                "unattended_submit": int(
                    old.unattended_submit if unattended_submit is None else unattended_submit),
                "limit_count": old.limit_count if limit_count is None else limit_count,
                "limit_days": old.limit_days if limit_days is None else limit_days,
                "updated_at": utcnow(),
            }
            if resolve:
                values.update(
                    status="resolving", reason_code=None, platform=None, board_id=None,
                    needs_sign_in=0, etag=None, last_modified=None, last_polled_at=None,
                    last_poll_ok=None, last_error_code=None, found_by=None,
                    lookup_attempts=0, retry_at=None)
            columns = ", ".join(f"{column} = ?" for column in values)
            conn.execute(f"UPDATE watched_companies SET {columns} WHERE id = ?",
                         (*values.values(), company_id))
            company = _require(conn, company_id)
        logger.info("Company %d updated", company_id)
        return company

    def delete(self, company_id: int) -> None:          # NotFound
        with connect(self.db_path) as conn:
            cur = conn.execute("DELETE FROM watched_companies WHERE id = ?", (company_id,))
            if cur.rowcount == 0:
                raise NotFound(f"company {company_id}")
        logger.info("Company %d deleted", company_id)

    def apply_resolution(self, company_id: int, resolution: Resolution) -> Company:
        """A board already watched becomes not_yet_supported / duplicate_company."""
        status, reason = resolution.status, resolution.reason_code
        board_id = resolution.board_id
        with self._write() as conn:
            old = _require(conn, company_id)
            entry = _Entry(old.name, None, resolution.platform, board_id)
            if board_id and _find_duplicate(conn, entry, exclude_id=company_id) == "board":
                # The board stays with the first company (it is unique in the table).
                status, reason, board_id = "not_yet_supported", "duplicate_company", None
            found_by = getattr(resolution, "found_by", "") if board_id else ""
            attempts, retry_at = 0, None
            if getattr(resolution, "retryable", False):
                attempts = old.lookup_attempts
                if attempts < len(RETRY_DELAYS):
                    due = datetime.now(UTC) + RETRY_DELAYS[attempts]
                    retry_at = due.strftime("%Y-%m-%dT%H:%M:%SZ")
                    attempts += 1
            conn.execute(
                "UPDATE watched_companies SET platform = ?, board_id = ?, status = ?,"
                " reason_code = ?, needs_sign_in = ?, etag = NULL, last_modified = NULL,"
                " found_by = ?, lookup_attempts = ?, retry_at = ?,"
                " updated_at = ? WHERE id = ?",
                (resolution.platform, board_id, status, reason,
                 int(resolution.needs_sign_in), found_by or None, attempts, retry_at,
                 utcnow(), company_id))
            company = _require(conn, company_id)
        logger.info("Company %d resolved: %s", company_id, status)
        return company

    def confirm_board(self, company_id: int, board_id: str) -> Company:
        """The owner says the guessed board is right. Repeatable. NotFound, or
        BoardChanged if ``board_id`` is not the company's board."""
        with self._write() as conn:
            old = _require(conn, company_id)
            if old.board_id != board_id:
                raise BoardChanged(f"company {company_id}")
            if old.found_by == FOUND_BY_NAME_GUESS:
                conn.execute(
                    "UPDATE watched_companies SET found_by = ?, updated_at = ? WHERE id = ?",
                    (FOUND_BY_OWNER, utcnow(), company_id))
                logger.info("Company %d: guessed board confirmed", company_id)
            return _require(conn, company_id)

    def set_status(self, company_id: int, status: str, reason_code: str | None) -> None:
        with connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE watched_companies SET status = ?, reason_code = ?, updated_at = ?,"
                " retry_at = NULL WHERE id = ?", (status, reason_code, utcnow(), company_id))
            if cur.rowcount == 0:
                raise NotFound(f"company {company_id}")

    def record_poll(self, company_id: int, *, ok: bool, at: str,
                    error_code: str | None = None, etag: str | None = None,
                    last_modified: str | None = None) -> None:
        """Store etag/last_modified only when ok.

        A missing validator keeps the stored one (a 304 need not repeat it).
        """
        with connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE watched_companies SET last_polled_at = ?, last_poll_ok = ?,"
                " last_error_code = ?, etag = COALESCE(?, etag),"
                " last_modified = COALESCE(?, last_modified) WHERE id = ?",
                (at, int(ok), error_code, etag if ok else None,
                 last_modified if ok else None, company_id))
            if cur.rowcount == 0:
                raise NotFound(f"company {company_id}")

    def load_starting_file(self, path: Path = STARTING_FILE) -> tuple[int, int]:
        """(added, skipped). Entries with platform and board_id are stored as
        supported without a network call.

        Workday entries also need sign-in. Raises ValueError for a bad file.
        """
        entries = _read_starting_file(path)
        added = skipped = 0
        now = utcnow()
        with self._write() as conn:
            for entry in entries:
                if _find_duplicate(conn, entry):
                    skipped += 1
                    continue
                status = "supported" if entry.platform and entry.board_id else "resolving"
                needs_sign_in = int(entry.platform is Platform.WORKDAY and bool(entry.board_id))
                conn.execute(
                    "INSERT INTO watched_companies (name, careers_url, platform, board_id,"
                    " status, needs_sign_in, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (entry.name, entry.careers_url, entry.platform, entry.board_id,
                     status, needs_sign_in, now, now))
                added += 1
        logger.info("Starting list loaded: %d added, %d skipped", added, skipped)
        return added, skipped
