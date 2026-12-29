"""Stored-answer models and question normalisation (SAD 5.4)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Category(StrEnum):
    GENERAL = "general"
    ELIGIBILITY = "eligibility"
    LEGAL = "legal"
    DEMOGRAPHIC = "demographic"


class FieldType(StrEnum):
    TEXT = "text"
    LONG_TEXT = "long_text"
    SINGLE_SELECT = "single_select"
    MULTI_SELECT = "multi_select"
    BOOLEAN = "boolean"          # one checkbox
    FILE = "file"
    NUMBER = "number"
    DATE = "date"
    UNSUPPORTED = "unsupported"  # still counted; always a gap when required


def normalise_question(text: str) -> str:
    """The only normalisation used for matching, storage and keys."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"\((?:optional|required)\)", " ", text)
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


@dataclass(frozen=True)
class Option:
    label: str
    value: str


@dataclass(frozen=True)
class Question:
    field_name: str              # the form field's name or id
    label: str
    field_type: FieldType
    required: bool
    category: Category = Category.GENERAL
    options: tuple[Option, ...] = ()
    description: str = ""
    section: str = "questions"   # questions|location|compliance|demographic|data_compliance


@dataclass(frozen=True)
class LegalText:
    field_name: str
    text: str
    required: bool


@dataclass(frozen=True)
class QuestionSet:
    platform: str
    board_id: str
    posting_id: str
    questions: tuple[Question, ...]
    legal_texts: tuple[LegalText, ...] = ()


@dataclass(frozen=True)
class Answer:
    id: int
    kind: str                    # profile|standing|essay
    key: str | None              # canonical key, see CANONICAL_KEYS
    question: str
    value: Any                   # str | bool | int | float | list[str]
    value_type: str              # text|choice|multi_choice|boolean|number|date
    category: Category
    company: str | None          # None = every company
    source: str                  # manual|import|needs_answer
    aliases: tuple[str, ...]      # accepted, normalised
    rejected: tuple[str, ...]     # rejected near matches, normalised
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class NewAnswer:
    kind: str
    question: str
    value: Any
    value_type: str
    category: Category
    key: str | None = None
    company: str | None = None
    source: str = "manual"


class MatchStatus(StrEnum):
    FILLED = "filled"
    CONFIRM = "confirm"              # near match, ask once
    NEEDS_ANSWER = "needs_answer"


@dataclass(frozen=True)
class MatchResult:
    status: MatchStatus
    reason: str                      # field_map|exact|alias|near|none|protected|no_option
    confidence: float = 0.0
    value: Any = None                # for selects: the option VALUE (list for multi)
    answer_id: int | None = None


@dataclass(frozen=True)
class Gap:
    question_key: str
    field_name: str
    question: str
    field_type: FieldType
    category: Category
    options: tuple[Option, ...] = ()
    suggestion_answer_id: int | None = None
    suggestion_confidence: float | None = None


def question_key(label: str, field_type: str, options: tuple[Option, ...]) -> str:
    """Same question across postings -> same key."""
    import hashlib

    parts = [normalise_question(label), str(field_type)]
    parts += sorted(normalise_question(o.label) for o in options)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Coverage:
    posting_id: int                  # postings.id
    status: str                      # complete|gaps|unknown|error
    required_total: int = 0
    required_filled: int = 0
    gaps: tuple[Gap, ...] = ()
    legal_pending: tuple[int, ...] = ()   # legal_approvals.id
    error_code: str | None = None


@dataclass(frozen=True)
class LegalApproval:
    id: int
    employer: str
    text_hash: str
    text: str
    status: str                      # pending|approved|withdrawn
    first_seen_at: str
    approved_at: str | None
    withdrawn_at: str | None


@dataclass(frozen=True)
class ImportReport:
    imported: tuple[str, ...]                 # question labels, never values
    skipped: tuple[tuple[str, str], ...]      # (label, reason code)


# key -> (kind, value_type, category)
CANONICAL_KEYS: dict[str, tuple[str, str, str]] = {
    **{f"profile.{n}": ("profile", "text", "general") for n in (
        "first_name", "last_name", "preferred_name", "email", "phone",
        "phone_country_code", "address_line1", "address_line2", "city", "state",
        "zip_code", "country", "location", "linkedin_url", "portfolio_url",
        "github_url")},
    "standing.work_authorization": ("standing", "boolean", "eligibility"),
    "standing.requires_sponsorship": ("standing", "boolean", "eligibility"),
    "standing.salary_expectation": ("standing", "text", "general"),
    "standing.start_date": ("standing", "text", "general"),
    "standing.willing_to_relocate": ("standing", "boolean", "general"),
    "standing.years_experience": ("standing", "number", "general"),
    "demographic.gender": ("standing", "choice", "demographic"),
    "demographic.race_ethnicity": ("standing", "choice", "demographic"),
    "demographic.hispanic_latino": ("standing", "choice", "demographic"),
    "demographic.veteran_status": ("standing", "choice", "demographic"),
    "demographic.disability_status": ("standing", "choice", "demographic"),
}

# form field_name -> canonical key (exact platform fields only)
FIELD_KEY_MAP: dict[str, str] = {
    "first_name": "profile.first_name",
    "last_name": "profile.last_name",
    "preferred_name": "profile.preferred_name",
    "email": "profile.email",
    "phone": "profile.phone",
    "location": "profile.location",
}

SENSITIVE_CATEGORIES = frozenset({Category.ELIGIBILITY, Category.DEMOGRAPHIC, Category.LEGAL})
SENSITIVE_KEYS = frozenset({"standing.salary_expectation"})
