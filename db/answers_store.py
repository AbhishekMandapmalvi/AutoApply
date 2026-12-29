"""Scaffold stub (#130); implemented by #148. Contract: SAD-TASK-032."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from answers.models import Answer, NewAnswer


class AnswersStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def list_all(self, *, kind: str | None = None,
                 category: str | None = None) -> list[Answer]:
        raise NotImplementedError

    def get(self, answer_id: int) -> Answer:                        # NotFound
        raise NotImplementedError

    def find_by_key(self, key: str, company: str | None = None) -> Answer | None:
        raise NotImplementedError

    def add(self, new: NewAnswer) -> Answer:
        """ValueError(code) on bad kind/type/category/value; Duplicate on (key, company).
        For a key in CANONICAL_KEYS, kind/value_type/category are forced to its row."""
        raise NotImplementedError

    def update(self, answer_id: int, *, question: str | None = None, value: Any = None,
               value_type: str | None = None, category: str | None = None,
               company: str | None = None) -> Answer:
        raise NotImplementedError

    def delete(self, answer_id: int) -> None:
        raise NotImplementedError

    def delete_all(self) -> int:
        raise NotImplementedError

    def add_alias(self, answer_id: int, question: str, accepted: bool) -> None:
        raise NotImplementedError
