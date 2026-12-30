"""Employers' application limits (#207).

A company takes at most ``count`` applications in ``days`` days. Everything recorded
for the company counts, whichever way it was sent. Holds are worked out from the
database on every call, so they survive a restart. Nothing here blocks recording an
application: it already happened.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from applyflow.models import ACTIVE_STATES, ItemState
from db.connection import connect

logger = logging.getLogger(__name__)

DEFAULT_COUNT = 5
DEFAULT_DAYS = 30
MAX_COUNT = 100
MAX_DAYS = 730

# Application rows that are not an application the employer received.
# "unknown" counts: such an application may well have reached the employer.
_NOT_RECEIVED = ("failed", "error", "skipped", "saved", "manual_required")
# Items the owner may still send, so a hold matters to them.
_HOLDABLE = (ItemState.PREPARED, ItemState.FAILED, ItemState.UNKNOWN)
_SUFFIXES = {"inc", "llc", "ltd", "limited", "corp", "corporation", "gmbh"}

_NUMBER = r"(?:\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|twelve|twenty)"
_WHAT = r"(?:\s+[\w-]+){0,2}?\s+(?:applications?|roles|positions|jobs|openings)\b"
_STATEMENTS = (
    re.compile(rf"\b(?:up to|at most|no more than|a maximum of|maximum of|limit of)\s+"
               rf"{_NUMBER}{_WHAT}", re.I),
    re.compile(rf"\blimit\w*\b[^.]{{0,60}}?\b{_NUMBER}{_WHAT}", re.I),
)
# The sentence must be about applying: "serves up to 10 applications" is not.
_APPLYING = re.compile(r"\b(?:you|apply|applying|applicants?|candidates?|submit\w*)\b"
                       r"|\bapplications?\s+(?:in|per|every|within|during)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|[\r\n]+")
_STATEMENT_LIMIT = 500


@dataclass(frozen=True)
class Hold:
    until: str          # UTC 'YYYY-MM-DDTHH:MM:SSZ': the earliest it can be sent
    used: int           # applications in the window now
    count: int
    days: int

    @property
    def reached(self) -> bool:
        """False: places are left, but higher-ranked postings come first."""
        return self.used >= self.count


def company_key(name: str) -> str:
    words = re.sub(r"[.,]", " ", name.casefold()).split()
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)


def stated_limit(description: str) -> str | None:
    """The first sentence of a description that states an application limit."""
    for sentence in _SENTENCE.split(description or ""):
        if _APPLYING.search(sentence) and any(p.search(sentence) for p in _STATEMENTS):
            return sentence.strip()[:_STATEMENT_LIMIT]
    return None


def when(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat((value or "").strip())
    except ValueError:
        logger.debug("Not a date: %r", value)
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _free_at(times: list[datetime], count: int, window: timedelta,
             now: datetime) -> datetime | None:
    """When one more application after `times` (oldest first) may go; None: now."""
    if len(times) < count:
        return None
    free = times[len(times) - count] + window
    return free if free > now else None


@dataclass
class _Company:
    count: int
    days: int
    times: list[datetime]        # applications inside the window, oldest first


class ApplicationLimits:
    def __init__(self, db_path: Path,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 priority: Callable[[], Mapping[int, int]] | None = None) -> None:
        self.db_path = db_path
        self.now = now
        self.priority = priority        # {queue item id: how well it fits}, see ranking (#256)

    def holds(self) -> dict[int, Hold]:
        """{queue item id: Hold} for every item that may not be sent yet.

        Prepared items take the places left: the best fit first, then the highest
        score, then the newest. An item the owner overrode is never held but still takes a place.
        """
        now = self.now()
        rank = self.priority() if self.priority is not None else {}
        with connect(self.db_path) as conn:
            items = conn.execute(
                "SELECT q.id, q.company, q.state, q.limit_override, w.name AS watched,"
                " p.score, p.published_at, p.first_seen_at FROM application_queue q"
                " LEFT JOIN watched_companies w ON w.id = q.company_id"
                " LEFT JOIN postings p ON p.id = q.posting_id"
            ).fetchall()
            companies = self._companies(conn, now)
        groups: dict[str, list] = {}
        for row in items:
            groups.setdefault(company_key(row["watched"] or row["company"]), []).append(row)

        held: dict[int, Hold] = {}
        for key, rows in groups.items():
            company = companies.get(key) or _Company(DEFAULT_COUNT, DEFAULT_DAYS, [])
            window = timedelta(days=company.days)
            # An open form takes a place until its outcome is recorded.
            times = company.times + [now for r in rows if r["state"] in ACTIVE_STATES]
            used = len(times)

            for row in rows:
                if (row["state"] in _HOLDABLE and row["state"] != ItemState.PREPARED
                        and not row["limit_override"]
                        and (free := _free_at(times, company.count, window, now))):
                    held[row["id"]] = Hold(_stamp(free), used, company.count, company.days)

            prepared = [r for r in rows if r["state"] == ItemState.PREPARED]
            oldest = datetime.min.replace(tzinfo=UTC)
            prepared.sort(key=lambda r: (
                bool(r["limit_override"]), rank.get(r["id"], 0), r["score"] or 0,
                when(r["published_at"]) or when(r["first_seen_at"]) or oldest, -r["id"],
            ), reverse=True)
            planned = list(times)
            for row in prepared:
                free = (None if row["limit_override"]
                        else _free_at(planned, company.count, window, now))
                if free:
                    held[row["id"]] = Hold(_stamp(free), used, company.count, company.days)
                planned.append(free or now)
        return held

    def reached(self, names: Iterable[str]) -> dict[str, Hold]:
        """{name: Hold} for the companies among `names` whose limit is reached."""
        now = self.now()
        with connect(self.db_path) as conn:
            companies = self._companies(conn, now)
        result = {}
        for name in set(names):
            company = companies.get(company_key(name))
            if company and len(company.times) >= company.count:
                free = company.times[len(company.times) - company.count]
                result[name] = Hold(_stamp(free + timedelta(days=company.days)),
                                    len(company.times), company.count, company.days)
        return result

    def _companies(self, conn, now: datetime) -> dict[str, _Company]:
        """Limit and recent applications by company key."""
        companies: dict[str, _Company] = {}
        for row in conn.execute("SELECT name, limit_count, limit_days FROM watched_companies"):
            companies[company_key(row["name"])] = _Company(
                row["limit_count"] or DEFAULT_COUNT, row["limit_days"] or DEFAULT_DAYS, [])
        rows = conn.execute(
            "SELECT a.company, a.applied_at, w.name AS watched FROM applications a"
            " LEFT JOIN postings p ON p.id = a.posting_id"
            " LEFT JOIN watched_companies w ON w.id = p.company_id"
            f" WHERE a.status NOT IN ({', '.join('?' * len(_NOT_RECEIVED))})",  # noqa: S608
            _NOT_RECEIVED,
        ).fetchall()
        for row in rows:
            key = company_key(row["watched"] or row["company"])
            company = companies.setdefault(key, _Company(DEFAULT_COUNT, DEFAULT_DAYS, []))
            # An unreadable date counts as today: better to wait than to exceed.
            applied = when(row["applied_at"]) or now
            if applied > now - timedelta(days=company.days):
                company.times.append(applied)
        for company in companies.values():
            company.times.sort()
        return companies
