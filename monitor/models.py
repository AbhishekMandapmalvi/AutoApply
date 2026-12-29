"""Monitoring data models (SAD 5.2)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

# How a company's job board was found (watched_companies.found_by).
FOUND_BY_URL = "url"
FOUND_BY_NAME_GUESS = "name_guess"
FOUND_BY_OWNER = "confirmed"        # a guess the owner has confirmed


class Platform(StrEnum):
    GREENHOUSE = "greenhouse"
    ASHBY = "ashby"
    LEVER = "lever"
    WORKDAY = "workday"


@dataclass(frozen=True)
class PostingRecord:
    platform: Platform
    board_id: str               # greenhouse/ashby/lever slug; workday "host/site"
    posting_id: str             # stable within the board
    title: str
    url: str                    # public posting page
    apply_url: str              # where a person applies
    location: str = ""
    department: str = ""
    published_at: str | None = None    # UTC 'YYYY-MM-DDTHH:MM:SSZ'
    updated_at: str | None = None
    description_text: str = ""         # plain text, HTML removed
    salary_text: str | None = None
    remote: bool | None = None


@dataclass(frozen=True)
class FeedResult:
    postings: tuple[PostingRecord, ...] = ()
    not_modified: bool = False
    etag: str | None = None
    last_modified: str | None = None
    partial: bool = False     # the list may be cut off: a missing posting may still be open


class FeedError(Exception):
    code = "feed_error"


class BoardNotFound(FeedError):
    code = "board_not_found"


class FeedFormatError(FeedError):
    """Malformed or truncated response. Never return a partial list."""
    code = "feed_format"


@dataclass(frozen=True)
class ScoreResult:
    score: int
    matches: bool
    skip_reason: str | None = None     # common.reason.* code


@dataclass(frozen=True)
class Company:
    id: int
    name: str
    careers_url: str | None
    platform: Platform | None
    board_id: str | None
    status: str                  # resolving|supported|not_yet_supported|not_monitored_rules
    reason_code: str | None
    needs_sign_in: bool
    enabled: bool
    unattended_submit: bool
    etag: str | None
    last_modified: str | None
    last_polled_at: str | None
    last_poll_ok: bool | None
    last_error_code: str | None
    created_at: str
    updated_at: str
    found_by: str = ""              # FOUND_BY_*, "" if not known
    lookup_attempts: int = 0        # temporary lookup failures so far
    retry_at: str | None = None     # when the lookup is tried again
    limit_count: int | None = None  # applications in limit_days days; None: default
    limit_days: int | None = None

    @property
    def board_unconfirmed(self) -> bool:
        """The board was guessed from the name and the owner has not checked it."""
        return self.board_id is not None and self.found_by == FOUND_BY_NAME_GUESS


@dataclass(frozen=True)
class Resolution:
    platform: Platform | None
    board_id: str | None
    status: str
    needs_sign_in: bool = False
    reason_code: str | None = None


@dataclass(frozen=True)
class Posting:
    id: int
    company_id: int
    company_name: str            # joined from watched_companies
    record: PostingRecord
    first_seen_at: str
    last_seen_at: str
    closed_at: str | None
    state: str                   # new|seen|closed
    decision: str                # none|dismissed|applied
    score: int
    matches: bool
    skip_reason: str | None
    fits: bool = True            # fits the owner's saved filter


@dataclass(frozen=True)
class PollCounts:
    new: int = 0
    updated: int = 0
    closed: int = 0
    seen: int = 0                # postings present in this poll


@dataclass(frozen=True)
class PollResult:
    company_id: int
    ok: bool
    counts: PollCounts = field(default_factory=PollCounts)
    error_code: str | None = None


@dataclass(frozen=True)
class MonitorStatus:
    running: bool
    paused: bool
    polls_per_day: int
    companies: tuple[dict, ...] = ()   # keys as in GET /api/monitor/status
