"""Cached question lists, coverage results and their gaps (SAD 4 and 5.5)."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from pathlib import Path

from answers.models import (
    Category,
    Coverage,
    FieldType,
    Gap,
    LegalText,
    Option,
    Question,
    QuestionSet,
)
from db.connection import connect, utcnow

logger = logging.getLogger(__name__)

# The same postings as PostingsStore.list_actionable().
_ACTIONABLE = "p.matches = 1 AND p.fits = 1 AND p.state <> 'closed' AND p.decision = 'none'"


def _options(items: list[dict]) -> tuple[Option, ...]:
    return tuple(Option(label=o["label"], value=o["value"]) for o in items)


def _load_questions(text: str) -> QuestionSet:
    data = json.loads(text)
    questions = tuple(
        Question(**{**q, "field_type": FieldType(q["field_type"]),
                    "category": Category(q["category"]),
                    "options": _options(q["options"])})
        for q in data["questions"]
    )
    return QuestionSet(
        platform=data["platform"], board_id=data["board_id"],
        posting_id=data["posting_id"], questions=questions,
        legal_texts=tuple(LegalText(**item) for item in data["legal_texts"]),
    )


class CoverageStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def save_questions(self, posting_id: int, version: str, questions: QuestionSet) -> None:
        with connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO posting_questions"
                " (posting_id, posting_version, questions_json, fetched_at)"
                " VALUES (?, ?, ?, ?)",
                (posting_id, version, json.dumps(asdict(questions)), utcnow()),
            )

    def get_questions(self, posting_id: int, version: str) -> QuestionSet | None:
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT questions_json FROM posting_questions"
                " WHERE posting_id = ? AND posting_version = ?",
                (posting_id, version),
            ).fetchone()
        if row is None:
            return None
        try:
            return _load_questions(row["questions_json"])
        except (ValueError, KeyError, TypeError) as e:
            logger.warning("Cached questions of posting %s are unreadable: %s",
                           posting_id, type(e).__name__)
            return None

    def save(self, coverage: Coverage) -> None:         # replaces gaps
        with connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO posting_coverage"
                " (posting_id, status, required_total, required_filled,"
                "  legal_pending_json, error_code, computed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (coverage.posting_id, coverage.status, coverage.required_total,
                 coverage.required_filled, json.dumps(list(coverage.legal_pending)),
                 coverage.error_code, utcnow()),
            )
            conn.execute("DELETE FROM coverage_gaps WHERE posting_id = ?",
                         (coverage.posting_id,))
            # The sub-select drops a suggestion whose answer was deleted meanwhile.
            conn.executemany(
                "INSERT INTO coverage_gaps"
                " (posting_id, question_key, field_name, question, field_type,"
                "  category, options_json, suggestion_answer_id, suggestion_confidence)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, (SELECT id FROM answers WHERE id = ?), ?)",
                [(coverage.posting_id, g.question_key, g.field_name, g.question,
                  str(g.field_type), str(g.category),
                  json.dumps([asdict(o) for o in g.options]),
                  g.suggestion_answer_id, g.suggestion_confidence)
                 for g in coverage.gaps],
            )

    def get(self, posting_id: int) -> Coverage | None:
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM posting_coverage WHERE posting_id = ?",
                               (posting_id,)).fetchone()
            if row is None:
                return None
            gaps = conn.execute(
                "SELECT * FROM coverage_gaps WHERE posting_id = ? ORDER BY rowid",
                (posting_id,)).fetchall()
        return Coverage(
            posting_id=posting_id,
            status=row["status"],
            required_total=row["required_total"],
            required_filled=row["required_filled"],
            gaps=tuple(
                Gap(question_key=g["question_key"], field_name=g["field_name"],
                    question=g["question"], field_type=FieldType(g["field_type"]),
                    category=Category(g["category"]),
                    options=_options(json.loads(g["options_json"])),
                    suggestion_answer_id=g["suggestion_answer_id"],
                    suggestion_confidence=(None if g["suggestion_answer_id"] is None
                                           else g["suggestion_confidence"]))
                for g in gaps
            ),
            legal_pending=tuple(json.loads(row["legal_pending_json"])),
            error_code=row["error_code"],
        )

    def open_gaps(self) -> list[dict]:
        """One per question_key over actionable postings: keys as an item of
        GET /api/needs-answer, with 'suggestion_answer_id' and
        'suggestion_confidence' in place of 'suggestion'."""
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT g.*, p.title AS title, w.name AS company_name"
                " FROM coverage_gaps g"
                " JOIN postings p ON p.id = g.posting_id"
                " JOIN watched_companies w ON w.id = p.company_id"
                f" WHERE {_ACTIONABLE}"  # nosec B608 - constant text
                " ORDER BY g.posting_id, g.rowid"
            ).fetchall()

        items: dict[str, dict] = {}
        for row in rows:
            item = items.setdefault(row["question_key"], {
                "question_key": row["question_key"],
                "question": row["question"],
                "field_type": row["field_type"],
                "category": row["category"],
                "options": json.loads(row["options_json"]),
                "postings": [],
                "posting_count": 0,
                "suggestion_answer_id": None,
                "suggestion_confidence": None,
            })
            # A protected category on any posting protects the shared entry.
            if item["category"] == Category.GENERAL:
                item["category"] = row["category"]
            if all(p["id"] != row["posting_id"] for p in item["postings"]):
                item["postings"].append({"id": row["posting_id"],
                                         "company_name": row["company_name"],
                                         "title": row["title"]})
                item["posting_count"] += 1
            if item["suggestion_answer_id"] is None and row["suggestion_answer_id"] is not None:
                item["suggestion_answer_id"] = row["suggestion_answer_id"]
                item["suggestion_confidence"] = row["suggestion_confidence"]
        for item in items.values():
            # Eligibility and legal questions are never near-matched.
            if item["category"] in (Category.ELIGIBILITY, Category.LEGAL):
                item["suggestion_answer_id"] = item["suggestion_confidence"] = None
        return sorted(items.values(),
                      key=lambda i: (-i["posting_count"], i["question"].casefold()))

    def asked_by_company(self) -> dict[str, list[dict]]:
        """Company name -> the questions of its saved forms, as stored (dicts with
        'label', 'field_type' and 'options'). Closed postings are left out."""
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT w.name AS company_name, q.questions_json AS questions"
                " FROM posting_questions q JOIN postings p ON p.id = q.posting_id"
                " JOIN watched_companies w ON w.id = p.company_id"
                " WHERE p.state <> 'closed'").fetchall()
        found: dict[str, list[dict]] = {}
        for row in rows:
            try:
                found.setdefault(row["company_name"], []).extend(
                    json.loads(row["questions"])["questions"])
            except (ValueError, KeyError, TypeError) as e:
                logger.warning("Saved questions are unreadable: %s", type(e).__name__)
        return found

    def postings_for(self, question_key: str) -> list[int]:
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT DISTINCT g.posting_id FROM coverage_gaps g"
                " JOIN postings p ON p.id = g.posting_id"
                f" WHERE g.question_key = ? AND {_ACTIONABLE}"  # nosec B608
                " ORDER BY g.posting_id",
                (question_key,),
            ).fetchall()
        return [row["posting_id"] for row in rows]

    def summary(self) -> dict:
        """{'postings','complete','with_gaps','unknown'} over actionable postings.
        A posting not computed yet, or in error, counts as unknown."""
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS postings,"
                " COALESCE(SUM(c.status = 'complete'), 0) AS complete,"
                " COALESCE(SUM(c.status = 'gaps'), 0) AS with_gaps"
                " FROM postings p LEFT JOIN posting_coverage c ON c.posting_id = p.id"
                f" WHERE {_ACTIONABLE}"  # nosec B608
            ).fetchone()
        return {
            "postings": row["postings"],
            "complete": row["complete"],
            "with_gaps": row["with_gaps"],
            "unknown": row["postings"] - row["complete"] - row["with_gaps"],
        }
