"""Stored profile fields, standing answers and essay answers (SAD 5.5).

Answer values and question texts are personal data: they never go into log lines or
exception messages. Database errors are re-raised without the original message.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

from answers.models import CANONICAL_KEYS, Answer, Category, NewAnswer, normalise_question
from db.connection import connect, utcnow
from db.errors import Duplicate, NotFound, StoreError

logger = logging.getLogger(__name__)

KINDS = ("profile", "standing", "essay")
VALUE_TYPES = ("text", "choice", "multi_choice", "boolean", "number", "date")
SOURCES = ("manual", "import", "needs_answer")

MAX_TEXT = 10_000          # answers and questions
MAX_NAME = 200             # company names and keys
MAX_NUMBER = 10**15

# app_kv: what the profile import has already handled, so it never comes back.
_IMPORTED_KEY = "answers.imported"


class AnswersStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def list_all(self, *, kind: str | None = None,
                 category: str | None = None) -> list[Answer]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM answers WHERE (?1 IS NULL OR kind = ?1) "
                "AND (?2 IS NULL OR category = ?2) ORDER BY id",
                (kind, category),
            ).fetchall()
            aliases: dict[int, list[sqlite3.Row]] = {}
            for alias in conn.execute("SELECT * FROM answer_aliases ORDER BY id"):
                aliases.setdefault(alias["answer_id"], []).append(alias)
        return [_answer(row, aliases.get(row["id"], [])) for row in rows]

    def get(self, answer_id: int) -> Answer:
        with self._db() as conn:
            return _load(conn, answer_id)

    def find_by_key(self, key: str, company: str | None = None) -> Answer | None:
        """Exact (key, company) match; company None is the every-company answer."""
        with self._db() as conn:
            row = conn.execute(
                "SELECT id FROM answers WHERE key = ? AND ifnull(company, '') = ?",
                (key, (company or "").strip()),
            ).fetchone()
            return None if row is None else _load(conn, row["id"])

    def add(self, new: NewAnswer) -> Answer:
        """ValueError(code) on bad kind/type/category/value; Duplicate on (key, company).
        For a key in CANONICAL_KEYS, kind/value_type/category are forced to its row."""
        key = _optional_name(new.key)
        kind, value_type, category = new.kind, new.value_type, str(new.category)
        if key in CANONICAL_KEYS:
            kind, value_type, category = CANONICAL_KEYS[key]
        if kind not in KINDS or new.source not in SOURCES:
            raise ValueError("invalid_value")
        _check_category(category)
        question, norm = _question(new.question)
        value_json = _encode(new.value, value_type)
        now = utcnow()
        with self._db() as conn:
            cursor = conn.execute(
                "INSERT INTO answers (kind, key, question, question_norm, value_json, "
                "value_type, category, company, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (kind, key, question, norm, value_json, value_type, category,
                 _optional_name(new.company), new.source, now, now),
            )
            assert cursor.lastrowid is not None
            answer = _load(conn, cursor.lastrowid)
        logger.info("Stored answer %d added", answer.id)
        return answer

    def update(self, answer_id: int, *, question: str | None = None, value: Any = None,
               value_type: str | None = None, category: str | None = None,
               company: str | None = None, source: str = "manual") -> Answer:
        """None leaves a field unchanged; company "" applies the answer to every company.
        An answer whose question or value was changed gets `source`, so that the
        profile import leaves what the owner edited alone."""
        with self._db() as conn:
            old = _load(conn, answer_id)
            new_type = old.value_type if value_type is None else value_type
            new_category = str(old.category) if category is None else str(category)
            if old.key in CANONICAL_KEYS:
                _, new_type, new_category = CANONICAL_KEYS[old.key]
            _check_category(new_category)
            text, norm = _question(old.question if question is None else question)
            value_json = _encode(old.value if value is None else value, new_type)
            new_company = old.company if company is None else _optional_name(company)
            if source not in SOURCES:
                raise ValueError("invalid_value")
            edited = text != old.question or json.loads(value_json) != old.value
            conn.execute(
                "UPDATE answers SET question = ?, question_norm = ?, value_json = ?, "
                "value_type = ?, category = ?, company = ?, source = ?, updated_at = ? "
                "WHERE id = ?",
                (text, norm, value_json, new_type, new_category, new_company,
                 source if edited else old.source, utcnow(), answer_id),
            )
            answer = _load(conn, answer_id)
        logger.info("Stored answer %d updated", answer_id)
        return answer

    def delete(self, answer_id: int) -> None:
        with self._db() as conn:
            if not conn.execute("DELETE FROM answers WHERE id = ?", (answer_id,)).rowcount:
                raise NotFound(f"answer {answer_id}")
        logger.info("Stored answer %d deleted", answer_id)

    def delete_all(self) -> int:
        with self._db() as conn:
            count = conn.execute("DELETE FROM answers").rowcount
            conn.commit()
            # Older copies of the rows are still in the write-ahead log.
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        logger.info("Deleted all stored answers (%d)", count)
        return count

    def add_alias(self, answer_id: int, question: str, accepted: bool) -> None:
        """Remember another wording as accepted or rejected; the latest decision wins."""
        _, norm = _question(question)
        with self._db() as conn:
            _load(conn, answer_id)
            conn.execute(
                "INSERT INTO answer_aliases (answer_id, question_norm, accepted, created_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT (answer_id, question_norm) "
                "DO UPDATE SET accepted = excluded.accepted",
                (answer_id, norm, int(accepted), utcnow()),
            )
        logger.info("Alias recorded for stored answer %d", answer_id)

    def imported_markers(self) -> set[str]:
        """What the profile import has handled before (opaque markers)."""
        with self._db() as conn:
            row = conn.execute(
                "SELECT value FROM app_kv WHERE key = ?", (_IMPORTED_KEY,)).fetchone()
        return set() if row is None else set(json.loads(row["value"]))

    def add_imported_markers(self, markers: set[str]) -> None:
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT value FROM app_kv WHERE key = ?", (_IMPORTED_KEY,)).fetchone()
            known = set() if row is None else set(json.loads(row["value"]))
            if markers <= known:
                return
            conn.execute(
                "INSERT INTO app_kv (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (_IMPORTED_KEY, json.dumps(sorted(known | markers))))

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        try:
            with connect(self.db_path) as conn:
                yield conn
        except sqlite3.IntegrityError as error:
            if "UNIQUE" in str(error):
                raise Duplicate("answer already exists") from None
            raise StoreError(type(error).__name__) from None
        except sqlite3.Error as error:
            raise StoreError(type(error).__name__) from None


def _load(conn: sqlite3.Connection, answer_id: int) -> Answer:
    row = conn.execute("SELECT * FROM answers WHERE id = ?", (answer_id,)).fetchone()
    if row is None:
        raise NotFound(f"answer {answer_id}")
    aliases = conn.execute(
        "SELECT * FROM answer_aliases WHERE answer_id = ? ORDER BY id", (answer_id,)
    ).fetchall()
    return _answer(row, aliases)


def _answer(row: sqlite3.Row, aliases: list[sqlite3.Row]) -> Answer:
    try:
        value = json.loads(row["value_json"])
    except ValueError:
        raise StoreError(f"unreadable value in answer {row['id']}") from None
    return Answer(
        id=row["id"], kind=row["kind"], key=row["key"], question=row["question"],
        value=value, value_type=row["value_type"], category=Category(row["category"]),
        company=row["company"], source=row["source"],
        aliases=tuple(a["question_norm"] for a in aliases if a["accepted"]),
        rejected=tuple(a["question_norm"] for a in aliases if not a["accepted"]),
        created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _check_category(category: str) -> None:
    if category not in tuple(Category):
        raise ValueError("invalid_category")


def _is_text(value: object, limit: int) -> bool:
    """A non-blank string SQLite can store (no lone surrogates)."""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return False
    return not any("\ud800" <= char <= "\udfff" for char in value)


def _question(question: object) -> tuple[str, str]:
    if not isinstance(question, str) or not _is_text(question, MAX_TEXT):
        raise ValueError("invalid_value")
    norm = normalise_question(question)
    if not norm:
        raise ValueError("invalid_value")
    return question.strip(), norm


def _optional_name(name: object) -> str | None:
    """A company or key: None and blank mean absent."""
    if name is None or (isinstance(name, str) and not name.strip()):
        return None
    if not isinstance(name, str) or not _is_text(name, MAX_NAME):
        raise ValueError("invalid_value")
    return name.strip()


def _encode(value: Any, value_type: object) -> str:
    """Validate `value` against `value_type` and return it as JSON."""
    if value_type not in VALUE_TYPES:
        raise ValueError("invalid_value_type")
    if value_type == "boolean":
        valid = isinstance(value, bool)
    elif value_type == "number":
        valid = (
            isinstance(value, (int, float)) and not isinstance(value, bool)
            and (isinstance(value, int) or math.isfinite(value))
            and abs(value) <= MAX_NUMBER
        )
    elif value_type == "multi_choice":
        valid = (
            isinstance(value, list) and bool(value)
            and all(_is_text(item, MAX_TEXT) for item in value)
            and sum(len(item) for item in value) <= MAX_TEXT
        )
    elif value_type == "date":
        valid = _is_date(value)
    else:
        valid = _is_text(value, MAX_TEXT)
    if not valid:
        raise ValueError("invalid_value")
    return json.dumps(value, ensure_ascii=False)


def _is_date(value: object) -> bool:
    """YYYY-MM-DD and a real calendar day."""
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False
