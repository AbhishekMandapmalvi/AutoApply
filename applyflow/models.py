"""Apply-flow models (SAD 5.6)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from answers.models import MatchResult, Question, QuestionSet


class ItemState(StrEnum):
    PREPARED = "prepared"
    PREPARING = "preparing"
    READY = "ready"
    SUBMITTED = "submitted"
    APPLIED = "applied"
    FAILED = "failed"
    UNKNOWN = "unknown"
    NEEDS_SIGNIN = "needs_signin"
    DISMISSED = "dismissed"


ACTIVE_STATES = (ItemState.PREPARING, ItemState.READY, ItemState.SUBMITTED)


@dataclass(frozen=True)
class NewQueueItem:
    posting_id: int | None
    company_id: int | None
    platform: str
    board_id: str
    external_id: str             # PostingRecord.posting_id
    company: str
    title: str
    apply_url: str


@dataclass(frozen=True)
class QueueItem(NewQueueItem):
    id: int = 0
    state: ItemState = ItemState.PREPARED
    reason_code: str | None = None
    reason_detail: str | None = None
    unfilled: tuple[dict, ...] = ()      # {"field_name","label"}
    human_check: str | None = None
    submitted_by: str | None = None      # owner|app
    application_id: int | None = None
    attempts: int = 0
    created_at: str = ""
    updated_at: str = ""
    limit_override: int = 0              # the owner chose to exceed the company's limit


@dataclass(frozen=True)
class PrepareRequest:
    item: QueueItem
    url: str                              # already allowed and paced by the guard
    resume_path: Path
    resolve: Callable[[Question], MatchResult]     # also for questions found on the page
    is_approved: Callable[[str], bool]             # exact legal text, this employer;
    #                                                an unseen text is queued as pending
    is_allowed: Callable[[str], bool]              # robots rules, for redirect and frame URLs
    questions: QuestionSet | None = None


class PrepareOutcome(StrEnum):
    READY = "ready"                  # filled; stopped before Submit
    INCOMPLETE = "incomplete"        # stopped before Submit, some required fields empty
    HUMAN_CHECK = "human_check"      # a check prevents filling; left untouched
    SIGN_IN_REQUIRED = "sign_in_required"
    FAILED = "failed"


@dataclass(frozen=True)
class PrepareResult:
    outcome: PrepareOutcome
    filled: tuple[str, ...] = ()                  # field names only, never values
    unfilled_required: tuple[Question, ...] = ()
    discovered: tuple[Question, ...] = ()         # asked on the page, unknown before
    submit_selector: str | None = None            # for the gate; preparers never click it
    human_check: str | None = None                # name of a check seen, even if harmless
    steps: int = 1
    reason_code: str | None = None
    reason_detail: str | None = None              # no personal data
    # Reads what the owner has put into the questions left empty: text, or option labels.
    # Browser thread only. None: the page no longer shows this form. Never log it.
    typed: Callable[[], list[tuple[Question, Any]] | None] | None = field(
        default=None, compare=False, repr=False)


class EvidenceKind(StrEnum):
    CONFIRMATION = "confirmation"
    OWNER_STATEMENT = "owner_statement"


@dataclass(frozen=True)
class Evidence:
    id: int
    queue_id: int | None
    application_id: int | None
    kind: EvidenceKind
    confirmation_text: str | None
    screenshot_path: str | None
    url: str | None
    note: str | None
    captured_at: str


class PageSignal(StrEnum):
    FORM_OPEN = "form_open"
    CONFIRMED = "confirmed"
    VALIDATION_ERROR = "validation_error"
    FORM_GONE = "form_gone"          # no form, no confirmation


@dataclass(frozen=True)
class Detection:
    signal: PageSignal
    text: str = ""                   # confirmation or error message
    url: str = ""


@dataclass(frozen=True)
class GateInput:
    result: PrepareResult
    coverage_complete: bool          # every required answer came from the store
    legal_pending: bool
    company_opted_in: bool
    human_check: str | None
    human_check_known: bool          # False when no detector is installed


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    conditions: dict[str, bool] = field(default_factory=dict)
    # keys: no_human_check, answers_from_store, legal_approved, opted_in


class SessionState(StrEnum):
    NO_SESSION = "no_session"
    SIGNED_IN = "signed_in"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SessionStatus:
    company_id: int
    state: SessionState
    first_seen_at: str | None = None
    expired_at: str | None = None
    checked_at: str | None = None


Page = Any   # playwright.sync_api.Page
