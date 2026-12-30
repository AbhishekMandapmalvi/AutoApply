# SAD-TASK-032: Career-Site Monitoring and One-Click Apply

**Requirements**: `SRS-TASK-032-career-site-monitoring.md`
**Audience**: the agents building #129, #130, wave C and wave F in parallel.

## 0. How to use this document

- This document is the contract. Build against it, not against another issue's code.
- A Python block starting `# file: path` is the public surface of that file. Names,
  signatures, field names and exceptions are fixed. `...` is the body the owner writes.
  Private helpers are free. A block marked `(add)` is appended to an existing file.
- "Shared" files are written **completely** by the scaffold (#130) and then frozen.
  "Owned" files are stubbed by #130 (same signatures, bodies raise `NotImplementedError`,
  constructors store their arguments and do nothing else) and implemented by one issue.
- In tests, never rely on another issue's implementation. Pass a fake.
- If a contract here cannot work, do not edit a shared file: report it.

## 1. Architecture

```
routes/*  (Flask blueprints)          static/js/*  (one module per screen)
     |  current_app.extensions["autoapply"]      ^ socket events + polling
     v                                           |
app_services.build_services()  -- wires everything once -->  core.events.EventBus
     |
     +-- monitor/    watchlist -> resolver, poller -> feed readers -> postings store
     +-- answers/    answers store -> matcher -> coverage ; legal ; resume file
     +-- applyflow/  queue service -> browser session -> preparer -> evidence
     |
core.request_guard.RequestGuard  <-- the only way out to the network
db/*  SQLite (WAL), one short-lived connection per operation
```

Dependency direction: `routes -> monitor|answers|applyflow -> db, core`. No package in
`monitor/`, `answers/`, `applyflow/` imports Flask, `app`, `app_state` or `core.ai_engine`.

### 1.1 Threads (mandatory)

The server is gevent **without** monkey patching. A blocking call in a route or socket
handler freezes the whole server.

- Route handlers only read and write the local database, set flags, and return.
- Network and browser work runs on native background threads (`core.events.Worker`,
  the poller thread, the browser thread).
- Background threads never call `socketio.emit`. They call `bus.publish()`; one gevent
  task drains the bus and emits.
- Playwright's sync API is thread bound: every page operation goes through
  `BrowserSession.run()`.

## 2. Decisions

| ADR | Decision | Why / consequence |
|-----|----------|-------------------|
| 032-1 | Read published job feeds and sitemaps; do not scrape search results | No browser, no model, within bot rules. Platforms without a feed wait. |
| 032-2 | The owner signs in; the app reuses the browser-profile session | No passwords stored or typed. Sessions expire and need the owner. |
| 032-3 | One click per application is the main path; unattended submit is an optional gate | Forms carry human checks. Preparers never click Submit. |
| 032-4 | robots.txt per RFC 9309: **4xx = allowed (401 and 403 included); 5xx, 429, timeout, network error or a human-check page = refuse**. Cache 24 h; a failure is cached 5 min and then refetched. An expired cache is never used to allow. User-Agent **`job-feed-probe/0.1`** | Cautious on doubt, generic identification, no personal data. |
| 032-5 | 'applied' is enforced by database triggers on the queue, not only by code | No code path can record success without an evidence row. |
| 032-6 | Per-platform readers and preparers are found by module name (§9) | Wave F adds files without editing shared ones. |
| 032-7 | Background threads publish to an in-process bus; a gevent task emits | Safe with unpatched gevent. Every screen also polls. |

### 2.1 Request guard behaviour (#129)

- `User-Agent: job-feed-probe/0.1`; robots group matched on the token `job-feed-probe`,
  else `*`. No matching group means allowed.
- Rule matching per RFC 9309: longest matching rule wins, `Allow` wins a tie, `*` and `$`
  supported, path plus query compared, percent-encoding normalised. `urllib.robotparser`
  does not do this; do not use it.
- **All** groups that match are merged, rules and `Crawl-delay` alike (jobs.lever.co has two
  `*` groups, the delay in the second). Unknown lines (`Content-Signal`) are ignored.
- robots.txt is fetched per scheme+host+port, up to 5 redirects, first 500 KiB parsed,
  one attempt (no retry).
- robots.txt status handling, in this order:
  1. challenge (below): refuse;
  2. 429, 5xx, timeout, network error: refuse;
  3. other 4xx: allow. **401 and 403 too** (api.ashbyhq.com answers 401);
     `urllib.robotparser` would refuse everything, another reason not to use it;
  4. 2xx with an HTML body (a check or error page, not a rules file): refuse;
  5. 2xx otherwise: parse.
- **Human-check (challenge) responses** are a refusal, on robots.txt and on any request,
  and take precedence over every rule above. Detected by a `Cf-Mitigated: challenge` header
  on any status, or a non-2xx HTML body with challenge markers (`challenges.cloudflare.com`,
  `cf-chl`, `Just a moment`); for robots.txt, any HTML body on a 429. The guard raises
  `ChallengeBlocked` at once: no retry, no other User-Agent, URL or client, and the host is
  refused from memory for 24 h. A 200 application page that merely loads a CAPTCHA widget
  is not a challenge.
- Interval per host: `max(1.0, Crawl-delay)` seconds, shared by all threads.
- Only `http`/`https`. Hosts resolving to private, loopback, link-local or reserved
  addresses are refused (injected resolver makes this testable).
- Redirects are followed by hand (max 5), each hop checked like a new request.
- Retries (never for a challenge): 429, 500-599 and network errors, 3 attempts, waits 2 s then 4 s, or
  `Retry-After` capped at 60 s. Other 4xx raise at once.
- Timeouts: connect 10 s, read 30 s (caller may raise it; Ashby uses 90 s).
- Body limit `max_bytes` (default 32 MiB); over it raises, never truncates.
- One log line per decision, logger `autoapply.guard`: host, path (no query), rule, outcome.
- The browser keeps its own User-Agent; the guard still checks and paces each top-level
  navigation the app starts.

## 3. State machine

```
                    open                 filled                 owner clicks Submit
   +---------+   ---------> preparing ---------> ready ---------> submitted
   | prepared| <---------      |  |               |  |               |  |  |
   +---------+   restart       |  |  <------------+  |               |  |  +--> applied  (evidence)
      ^  ^  ^                  |  |    release       |               |  +-----> failed
      |  |  |                  |  +--> failed        +--> unknown <--+--------> unknown
      |  |  +---- retry -------+--------- failed, unknown
      |  +------- sign-in done ---------- needs_signin  (from prepared, preparing)
      +---------- restore --------------- dismissed     (from prepared, ready, failed, unknown, needs_signin)
```

The table is authoritative (`applyflow/states.py`):

| From | Allowed to |
|------|-----------|
| prepared | preparing, needs_signin, dismissed |
| preparing | ready, failed, needs_signin, prepared |
| ready | submitted, prepared, failed, unknown, dismissed |
| submitted | applied, failed, unknown |
| unknown | applied, failed, prepared, dismissed |
| failed | applied, prepared, dismissed |
| needs_signin | prepared, dismissed |
| dismissed | prepared |
| applied | (none) |

- `prepared`: answers complete, waiting. `ready`: form open and filled, stopped at Submit.
- `applied` is written only by `QueueStore.mark_applied(item_id, evidence_id, ...)`.
- At most one item is in `preparing`, `ready` or `submitted` (unique index).
- Restart recovery: `preparing -> prepared`; `ready -> unknown`; `submitted -> unknown`
  (the owner may already have clicked Submit, so it is never silently requeued).
- `failed -> applied`: the owner fixes a validation error on the open page and resubmits.

## 4. Database

`db/database.py` (#130 only). Append the DDL to `SCHEMA_SQL`; **remove** the
`CREATE UNIQUE INDEX ... idx_dedup` line from `SCHEMA_SQL`; put the column additions and
index changes at the end of `_migrate`, using the existing `PRAGMA table_info` pattern.
All new timestamps are UTC text `YYYY-MM-DDTHH:MM:SSZ`.

```sql
CREATE TABLE IF NOT EXISTS watched_companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    careers_url TEXT,
    platform TEXT CHECK (platform IN ('greenhouse','ashby','lever','workday')),
    board_id TEXT,
    status TEXT NOT NULL DEFAULT 'resolving'
        CHECK (status IN ('resolving','supported','not_yet_supported','not_monitored_rules')),
    reason_code TEXT,
    needs_sign_in INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    unattended_submit INTEGER NOT NULL DEFAULT 0,
    etag TEXT,
    last_modified TEXT,
    last_polled_at TEXT,
    last_poll_ok INTEGER,
    last_error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wc_name ON watched_companies(lower(name));
CREATE UNIQUE INDEX IF NOT EXISTS idx_wc_board ON watched_companies(platform, board_id)
    WHERE board_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS postings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES watched_companies(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    board_id TEXT NOT NULL,
    posting_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    description_text TEXT NOT NULL DEFAULT '',
    salary_text TEXT,
    remote INTEGER,
    published_at TEXT,
    updated_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    closed_at TEXT,
    missed_polls INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'new' CHECK (state IN ('new','seen','closed')),
    decision TEXT NOT NULL DEFAULT 'none' CHECK (decision IN ('none','dismissed','applied')),
    score INTEGER NOT NULL DEFAULT 0,
    matches INTEGER NOT NULL DEFAULT 0,
    skip_reason TEXT,
    UNIQUE (platform, board_id, posting_id)
);
CREATE INDEX IF NOT EXISTS idx_postings_company ON postings(company_id);
CREATE INDEX IF NOT EXISTS idx_postings_list ON postings(matches, decision, state, first_seen_at);

CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('profile','standing','essay')),
    key TEXT,
    question TEXT NOT NULL,
    question_norm TEXT NOT NULL,
    value_json TEXT NOT NULL,
    value_type TEXT NOT NULL
        CHECK (value_type IN ('text','choice','multi_choice','boolean','number','date')),
    category TEXT NOT NULL CHECK (category IN ('general','eligibility','legal','demographic')),
    company TEXT,
    source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','import','needs_answer')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_answers_key ON answers(key, ifnull(company, ''))
    WHERE key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_answers_norm ON answers(question_norm);

CREATE TABLE IF NOT EXISTS answer_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    answer_id INTEGER NOT NULL REFERENCES answers(id) ON DELETE CASCADE,
    question_norm TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (answer_id, question_norm)
);

CREATE TABLE IF NOT EXISTS legal_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employer TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','withdrawn')),
    first_seen_at TEXT NOT NULL,
    approved_at TEXT,
    withdrawn_at TEXT,
    UNIQUE (employer, text_hash)
);

CREATE TABLE IF NOT EXISTS posting_questions (
    posting_id INTEGER PRIMARY KEY REFERENCES postings(id) ON DELETE CASCADE,
    posting_version TEXT NOT NULL,
    questions_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posting_coverage (
    posting_id INTEGER PRIMARY KEY REFERENCES postings(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('complete','gaps','unknown','error')),
    required_total INTEGER NOT NULL DEFAULT 0,
    required_filled INTEGER NOT NULL DEFAULT 0,
    legal_pending_json TEXT NOT NULL DEFAULT '[]',
    error_code TEXT,
    computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS coverage_gaps (
    posting_id INTEGER NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    question_key TEXT NOT NULL,
    field_name TEXT NOT NULL,
    question TEXT NOT NULL,
    field_type TEXT NOT NULL,
    category TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    suggestion_answer_id INTEGER REFERENCES answers(id) ON DELETE SET NULL,
    suggestion_confidence REAL,
    PRIMARY KEY (posting_id, field_name)
);
CREATE INDEX IF NOT EXISTS idx_gaps_key ON coverage_gaps(question_key);

CREATE TABLE IF NOT EXISTS application_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
    company_id INTEGER REFERENCES watched_companies(id) ON DELETE SET NULL,
    platform TEXT NOT NULL,
    board_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'prepared' CHECK (state IN
        ('prepared','preparing','ready','submitted','applied','failed','unknown',
         'needs_signin','dismissed')),
    reason_code TEXT,
    reason_detail TEXT,
    unfilled_json TEXT NOT NULL DEFAULT '[]',
    human_check TEXT,
    submitted_by TEXT CHECK (submitted_by IN ('owner','app')),
    application_id INTEGER REFERENCES applications(id),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (platform, board_id, external_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_queue_one_active
    ON application_queue((state IN ('preparing','ready','submitted')))
    WHERE state IN ('preparing','ready','submitted');

CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER REFERENCES application_queue(id) ON DELETE CASCADE,
    application_id INTEGER REFERENCES applications(id),
    kind TEXT NOT NULL CHECK (kind IN ('confirmation','owner_statement')),
    confirmation_text TEXT,
    screenshot_path TEXT,
    url TEXT,
    note TEXT,
    captured_at TEXT NOT NULL,
    CHECK (queue_id IS NOT NULL OR application_id IS NOT NULL),
    CHECK (kind <> 'confirmation' OR
           (length(trim(ifnull(confirmation_text, ''))) > 0
            AND length(ifnull(screenshot_path, '')) > 0))
);

CREATE TRIGGER IF NOT EXISTS trg_queue_applied_update
BEFORE UPDATE OF state ON application_queue
WHEN NEW.state = 'applied'
     AND NOT EXISTS (SELECT 1 FROM evidence WHERE queue_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'applied requires evidence'); END;

CREATE TRIGGER IF NOT EXISTS trg_queue_applied_insert
BEFORE INSERT ON application_queue
WHEN NEW.state = 'applied'
BEGIN SELECT RAISE(ABORT, 'applied requires evidence'); END;

CREATE TABLE IF NOT EXISTS account_sessions (
    company_id INTEGER PRIMARY KEY REFERENCES watched_companies(id) ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'unknown'
        CHECK (state IN ('no_session','signed_in','expired','unknown')),
    first_seen_at TEXT,
    expired_at TEXT,
    checked_at TEXT,
    history_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS app_kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

Migration statements for `applications` (in `_migrate`; run each `ALTER` only when the
column is missing):

```sql
ALTER TABLE applications ADD COLUMN source TEXT NOT NULL DEFAULT 'bot';
ALTER TABLE applications ADD COLUMN posting_id INTEGER;
DROP INDEX IF EXISTS idx_dedup;
CREATE UNIQUE INDEX IF NOT EXISTS idx_dedup_active ON applications(external_id, platform)
    WHERE status NOT IN ('failed', 'unknown', 'error');
```

`source` is `bot` | `manual` | `queue`. #130 also adds `source: str = "bot"` and
`posting_id: int | None = None` to `db.models.Application`, and `failed`, `unknown` to
`app_state.VALID_APP_STATUSES`.

**Baseline left by wave A** (build on it, do not undo it): the `portal_credentials` table,
its purge aside, and every credential endpoint are gone; `PortalAuthManager` keeps only
static detection helpers. `BotConfig.enabled_platforms` defaults to `[]` and the old bot
refuses to start; the monitor uses neither. The DDL above never references them.

## 5. Python contracts

### 5.1 Shared foundations (#129 guard and clock; #130 the rest)

```python
# file: core/clock.py
from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...          # timezone-aware UTC
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class FakeClock:
    """Test clock: sleep() advances time and records the duration."""
    sleeps: list[float]

    def __init__(self, start: datetime | None = None) -> None: ...
    def now(self) -> datetime: ...
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...
    def advance(self, seconds: float) -> None: ...
```

```python
# file: core/request_guard.py
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from core.clock import Clock

USER_AGENT = "job-feed-probe/0.1"
ROBOTS_TOKEN = "job-feed-probe"


class GuardError(Exception):
    """Base. `code` is a translation key suffix under common.errors."""
    code = "request_failed"


class DisallowedByRules(GuardError):
    code = "disallowed_by_rules"


class RulesUnavailable(GuardError):
    code = "rules_unavailable"


class BlockedAddress(GuardError):
    code = "blocked_address"


class ChallengeBlocked(GuardError):
    """The host answered with a human check. Never retried or worked around."""
    code = "challenge_page"


class RequestFailed(GuardError):
    code = "request_failed"

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class ResponseTooLarge(RequestFailed):
    code = "response_too_large"


@dataclass(frozen=True)
class Decision:
    url: str
    host: str
    path: str
    allowed: bool
    rule: str        # matched rule text, or "no_rule", "robots_4xx", "robots_unavailable",
    #                  "challenge"
    crawl_delay: float


@dataclass(frozen=True)
class GuardResponse:
    status: int                      # 2xx or 304
    url: str                         # final URL after redirects
    headers: Mapping[str, str]       # keys lower-cased
    content: bytes
    not_modified: bool = False

    def text(self) -> str: ...
    def json(self) -> Any: ...       # raises ValueError


class Transport(Protocol):
    """One HTTP GET without redirects: (status, headers, body). Injected in tests."""
    def __call__(self, url: str, headers: Mapping[str, str], timeout: float,
                 max_bytes: int) -> tuple[int, Mapping[str, str], bytes]: ...


class RequestGuard:
    def __init__(
        self,
        *,
        transport: Transport | None = None,
        clock: Clock | None = None,
        resolve_host: Callable[[str], list[str]] | None = None,
    ) -> None: ...

    def check(self, url: str) -> Decision:
        """Decide from robots rules. Fetches them if needed. Never raises for a refusal
        by rules; raises BlockedAddress for a bad scheme or address."""
        ...

    def require(self, url: str) -> Decision:
        """check(), raising DisallowedByRules, RulesUnavailable or ChallengeBlocked."""
        ...

    def wait_turn(self, url: str) -> None:
        """Block until this host may be hit again. Call before browser navigation."""
        ...

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 30.0,
        max_bytes: int = 32 * 1024 * 1024,
    ) -> GuardResponse:
        """require + wait_turn + request. A challenge raises ChallengeBlocked; any other
        status >= 400 raises RequestFailed(status)."""
        ...
```

```python
# file: core/events.py
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

Payload = dict[str, Any]


class EventBus:
    """Thread safe. Topic names are the socket event names (section 7)."""

    def subscribe(self, topic: str, handler: Callable[[Payload], None]) -> None:
        """Handlers run on the publisher's thread and must return at once."""
        ...

    def publish(self, topic: str, payload: Payload) -> None: ...

    def drain(self) -> list[tuple[str, Payload]]:
        """Take everything queued for the socket. Tests use this."""
        ...

    def pump(self, emit: Callable[[str, Payload], None], sleep: Callable[[float], None],
             stop: threading.Event) -> None:
        """Loop: drain, emit, sleep(0.5). Run as a socketio background task."""
        ...


class Worker:
    """A named daemon thread that runs `fn` when poked (pokes coalesce) and, if
    `interval` is set, at least that often. Exceptions are logged, not raised."""

    def __init__(self, name: str, fn: Callable[[], object],
                 interval: float | None = None) -> None: ...
    def start(self) -> None: ...
    def poke(self) -> None: ...
    def stop(self, timeout: float = 10.0) -> None: ...
```

```python
# file: db/connection.py
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Row factory, WAL, busy_timeout=5000, foreign_keys=ON. Commits on success,
    rolls back on error, always closes. Use this in every new store."""
    ...


def utcnow() -> str:
    """'YYYY-MM-DDTHH:MM:SSZ'."""
    ...
```

```python
# file: db/errors.py
class StoreError(Exception):
    code = "store_error"


class NotFound(StoreError):
    code = "not_found"


class Duplicate(StoreError):
    code = "duplicate"
```

### 5.2 Monitoring models (#130, shared)

```python
# file: monitor/models.py
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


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
```

```python
# file: monitor/protocols.py
from __future__ import annotations

from typing import Protocol

from monitor.models import FeedResult, Platform, PostingRecord, ScoreResult


class FeedReader(Protocol):
    platform: Platform

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        """Raises BoardNotFound (404; Lever also on an empty list), FeedFormatError,
        FeedError; GuardError passes through unchanged."""
        ...


class Scorer(Protocol):
    def __call__(self, record: PostingRecord, company_name: str) -> ScoreResult: ...
```

### 5.3 Monitoring modules (owned)

Each reader module exposes `create_reader(guard)`. Endpoints used:

| Platform | Feed URL |
|----------|----------|
| Greenhouse (#137) | `https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true` |
| Ashby (#138) | `https://api.ashbyhq.com/posting-api/job-board/{board}` |
| Lever (#139) | `https://api.lever.co/v0/postings/{board}?mode=json` |

Verify each against the fixtures of #127 (`load_fixture(platform, name)` in
`tests/real_fixtures.py`); the fixtures win on response shape. The saved Greenhouse job
lists were fetched without `content=true`, so `content` and `departments` are optional to
the parser. Ashby gives `publishedAt` only (no update time).

```python
# file: monitor/feeds/greenhouse.py
from __future__ import annotations

from core.request_guard import RequestGuard
from monitor.models import FeedResult, Platform


class GreenhouseReader:
    platform = Platform.GREENHOUSE

    def __init__(self, guard: RequestGuard) -> None: ...
    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult: ...


def create_reader(guard: RequestGuard) -> GreenhouseReader:
    return GreenhouseReader(guard)
```

```python
# file: monitor/feeds/ashby.py
from __future__ import annotations

from core.request_guard import RequestGuard
from monitor.models import FeedResult, Platform


class AshbyReader:
    platform = Platform.ASHBY

    def __init__(self, guard: RequestGuard) -> None: ...
    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult: ...


def create_reader(guard: RequestGuard) -> AshbyReader:
    return AshbyReader(guard)
```

```python
# file: monitor/feeds/lever.py
from __future__ import annotations

from core.request_guard import RequestGuard
from monitor.models import FeedResult, Platform


class LeverReader:
    platform = Platform.LEVER

    def __init__(self, guard: RequestGuard) -> None: ...
    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult: ...


def create_reader(guard: RequestGuard) -> LeverReader:
    return LeverReader(guard)
```

```python
# file: monitor/resolver.py
from __future__ import annotations

from collections.abc import Collection

from core.request_guard import RequestGuard
from monitor.models import Resolution


class InvalidTarget(ValueError):
    code = "invalid_url"


class Resolver:
    def __init__(self, guard: RequestGuard, supported: Collection[str]) -> None:
        """`supported` = platform names that have a feed reader. A detected platform
        not in it is 'not_yet_supported' (Workday: needs_sign_in=True,
        reason 'workday_from_m6'). Unknown sites: reason 'unknown_platform'."""
        ...

    @staticmethod
    def validate(name_or_url: str) -> str:
        """Pure, no network: trimmed input, or InvalidTarget for a non-http(s) URL,
        a private/loopback literal, or an empty or over-long value."""
        ...

    def resolve(self, name_or_url: str) -> Resolution:
        """Network; never raises. A URL is parsed first; a bare name is tried as a board slug on
        Greenhouse, Ashby, Lever in that order. GuardError: status
        'not_yet_supported', reason = the error's code."""
        ...
```

```python
# file: monitor/poller.py
from __future__ import annotations

import random
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from core.clock import Clock
from core.events import EventBus
from monitor.models import Company, PollResult
from monitor.protocols import FeedReader, Scorer


class Poller:
    def __init__(
        self,
        watchlist: Any,                       # db.watchlist_store.WatchlistStore
        postings: Any,                        # db.postings_store.PostingsStore
        readers: Mapping[str, FeedReader],
        scorer: Scorer,
        bus: EventBus,
        clock: Clock,
        config_loader: Callable[[], Any],     # config.settings.load_config; may give None
        rng: random.Random | None = None,
    ) -> None: ...

    def next_poll_at(self, company: Company) -> datetime:
        """last_polled_at + 24h/polls_per_day +/- jitter; now if never polled."""
        ...

    def poll_company(self, company: Company) -> PollResult:
        """Fetch, score, apply, record. Never raises. DisallowedByRules sets the
        company to not_monitored_rules. Publishes postings_updated on change."""
        ...

    def run_once(self, *, force: bool = False) -> list[PollResult]:
        """Poll every enabled, supported company that is due (all if force)."""
        ...

    def run_forever(self, stop: threading.Event, paused: threading.Event,
                    wake: threading.Event, force: threading.Event) -> None:
        """Until stop: unless paused, run_once(force=force was set); then wait on
        wake until the next company is due."""
        ...
```

```python
# file: monitor/service.py
from __future__ import annotations

from pathlib import Path

from core.events import EventBus
from monitor.models import MonitorStatus
from monitor.poller import Poller


class MonitorService:
    def __init__(self, db_path: Path, poller: Poller, watchlist, bus: EventBus,
                 config_loader) -> None: ...
    def start(self) -> None: ...            # idempotent; starts the poller thread
    def stop(self, timeout: float = 10.0) -> None: ...
    def pause(self) -> None: ...            # persisted as app_kv 'monitor.paused'
    def resume(self) -> None: ...
    def wake(self) -> None: ...             # poll whatever is due, now
    def run_now(self) -> None: ...          # poll every company; returns at once
    def status(self) -> MonitorStatus: ...
```

```python
# file: db/watchlist_store.py
from __future__ import annotations

from pathlib import Path

from monitor.models import Company, Resolution

STARTING_FILE = Path(__file__).resolve().parent.parent / "monitor" / "starting_watchlist.json"
# format: {"companies": [{"name": str, "platform": str|null, "board_id": str|null,
#                         "careers_url": str|null}]}


class WatchlistStore:
    def __init__(self, db_path: Path) -> None: ...
    def add(self, name: str, careers_url: str | None = None,
            unattended_submit: bool = False) -> Company:
        """status 'resolving'. Raises db.errors.Duplicate, ValueError."""
        ...
    def get(self, company_id: int) -> Company: ...          # NotFound
    def list_all(self) -> list[Company]: ...                # ordered by name
    def list_resolving(self) -> list[Company]: ...
    def update(self, company_id: int, *, name: str | None = None,
               careers_url: str | None = None, enabled: bool | None = None,
               unattended_submit: bool | None = None) -> Company:
        """A changed careers_url (or name without one) returns to 'resolving'."""
        ...
    def delete(self, company_id: int) -> None: ...          # NotFound
    def apply_resolution(self, company_id: int, resolution: Resolution) -> Company:
        """A board already watched becomes not_yet_supported / duplicate_company."""
        ...
    def set_status(self, company_id: int, status: str, reason_code: str | None) -> None: ...
    def record_poll(self, company_id: int, *, ok: bool, at: str,
                    error_code: str | None = None, etag: str | None = None,
                    last_modified: str | None = None) -> None:
        """Store etag/last_modified only when ok."""
        ...
    def load_starting_file(self, path: Path = STARTING_FILE) -> tuple[int, int]:
        """(added, skipped). Entries with platform and board_id are stored as
        supported without a network call."""
        ...
```

```python
# file: db/postings_store.py
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from monitor.models import FeedResult, PollCounts, Posting, ScoreResult

CLOSE_AFTER_MISSES = 2


class PostingsStore:
    def __init__(self, db_path: Path) -> None: ...

    def apply_poll(self, company_id: int, result: FeedResult,
                   scores: Mapping[str, ScoreResult], at: str) -> PollCounts:
        """One transaction, idempotent. `scores` is keyed by posting_id. Present:
        upsert, missed_polls=0, reopen if closed. Absent: missed_polls+1, close at 2.
        not_modified: rows with missed_polls=0 are touched, the others miss again.
        Call only for a successful poll."""
        ...

    def get(self, posting_id: int) -> Posting: ...          # row id; NotFound
    def list_page(self, *, state: str | None = None, decision: str | None = None,
             matching: bool | None = None, company_id: int | None = None,
             limit: int = 50, offset: int = 0) -> tuple[list[Posting], int]:
        """Newest first_seen_at first."""
        ...
    def list_actionable(self) -> list[Posting]:
        """matches, not closed, decision 'none'."""
        ...
    def new_count(self) -> int: ...
    def mark_seen(self, ids: list[int]) -> int: ...         # new -> seen
    def set_decision(self, posting_id: int, decision: str) -> Posting: ...
```

```python
# file: core/filter.py (add)
def score_posting(
    record: "PostingRecord", company_name: str, config: "AppConfig | None",
) -> "ScoreResult":
    """#130 also adds PostingRecord and ScoreResult (both monitor.models) to this
    module's existing `if TYPE_CHECKING:` imports."""
    ...
```

**Scoring (#142).** Weights: title 35, location 20, salary 20, keywords 25.
`score = round(100 * earned / possible)`, where `possible` sums only criteria that are
both configured and knowable: title if `job_titles`; location if `locations` or
`remote_only`; salary if `salary_min` and the posting's salary parses; keywords if
`keywords_include`. `possible == 0` gives 0. Partial title credit stays 20/35.
`matches = score >= bot.min_match_score` (default stays 75). Excluded keyword
(title+description) or blacklisted company gives 0 with `excluded_keyword` /
`blacklisted`. `config is None` gives 0 with `not_configured`. Keep the existing
`score_job` signature for legacy callers but remove its database duplicate check.
Document the formula in `docs/guides/scoring.md`.

### 5.4 Answer models (#130, shared)

```python
# file: answers/models.py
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
```

```python
# file: answers/protocols.py
from __future__ import annotations

from typing import Protocol

from answers.models import QuestionSet


class QuestionReader(Protocol):
    platform: str

    def fetch(self, board_id: str, posting_id: str) -> QuestionSet:
        """Raises monitor.models.FeedError; GuardError passes through."""
        ...
```

### 5.5 Stored information (owned)

```python
# file: db/answers_store.py
from __future__ import annotations

from pathlib import Path
from typing import Any

from answers.models import Answer, NewAnswer


class AnswersStore:
    def __init__(self, db_path: Path) -> None: ...
    def list_all(self, *, kind: str | None = None,
                 category: str | None = None) -> list[Answer]: ...
    def get(self, answer_id: int) -> Answer: ...                        # NotFound
    def find_by_key(self, key: str, company: str | None = None) -> Answer | None: ...
    def add(self, new: NewAnswer) -> Answer:
        """ValueError(code) on bad kind/type/category/value; Duplicate on (key, company).
        For a key in CANONICAL_KEYS, kind/value_type/category are forced to its row."""
        ...
    def update(self, answer_id: int, *, question: str | None = None, value: Any = None,
               value_type: str | None = None, category: str | None = None,
               company: str | None = None) -> Answer: ...
    def delete(self, answer_id: int) -> None: ...
    def delete_all(self) -> int: ...
    def add_alias(self, answer_id: int, question: str, accepted: bool) -> None: ...
```

```python
# file: answers/matching.py
from __future__ import annotations

from collections.abc import Sequence

from answers.models import Answer, Category, MatchResult, Question

NEAR_THRESHOLD = 0.85     # difflib.SequenceMatcher ratio on normalised text


def classify_category(label: str, description: str, declared: Category) -> Category:
    """Return `declared` unless it is GENERAL and the text reads as eligibility
    (work authorization, sponsorship, visa, clearance, age, citizenship, export
    control) or legal (consent, acknowledge, agree, certify, privacy, terms)."""
    ...


class Matcher:
    def match(self, question: Question, answers: Sequence[Answer], *,
              company: str) -> MatchResult:
        """Pure and deterministic. Order: FIELD_KEY_MAP, then normalised question or
        accepted alias (company-specific first, then lowest id), then near (never for
        eligibility or legal -> NEEDS_ANSWER/'protected'; never a rejected pair).
        Selects: the value must equal exactly one option label or value after
        normalisation (bool -> yes/no), else NEEDS_ANSWER/'no_option'; try the next
        candidate answer first."""
        ...
```

```python
# file: answers/legal.py
from __future__ import annotations

from pathlib import Path

from answers.models import LegalApproval
from core.events import EventBus


class TextChanged(Exception):
    code = "text_changed"


def text_hash(text: str) -> str:
    """sha256 hex of NFKC text with runs of whitespace collapsed. Case sensitive."""
    ...


class LegalApprovals:
    def __init__(self, db_path: Path, bus: EventBus) -> None: ...
    def is_approved(self, employer: str, text: str) -> bool: ...
    def require(self, employer: str, text: str) -> LegalApproval:
        """Existing record, or a new 'pending' one."""
        ...
    def list_all(self, status: str | None = None) -> list[LegalApproval]: ...
    def get(self, approval_id: int) -> LegalApproval: ...                  # NotFound
    def approve(self, approval_id: int, expected_hash: str) -> LegalApproval: ...  # TextChanged
    def withdraw(self, approval_id: int) -> LegalApproval: ...
    def delete_all(self) -> int: ...
```

```python
# file: answers/resume_file.py
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

ALLOWED_SUFFIXES = (".pdf", ".docx")
MAX_BYTES = 5 * 1024 * 1024


class ResumeError(Exception):
    code = "resume_invalid"


class ResumeNotSet(ResumeError):
    code = "resume_not_set"


class ResumeFile:
    def __init__(self, config_loader: Callable[[], Any]) -> None: ...
    def path(self) -> Path:
        """config.profile.fallback_resume_path, validated. ResumeNotSet, ResumeError."""
        ...
    def available(self) -> bool: ...
```

```python
# file: answers/importer.py
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from answers.models import ImportReport


class AnswersImporter:
    def __init__(self, store, config_loader: Callable[[], Any]) -> None: ...
    def run(self) -> ImportReport:
        """From config.profile and profile.screening_answers. Never overwrites an
        existing (key, company) or (question_norm, company). Skips any key or question
        containing 'password', 'passwd', 'secret' or 'token' (reason 'secret')."""
        ...
```

```python
# file: db/coverage_store.py
from __future__ import annotations

from pathlib import Path

from answers.models import Coverage, QuestionSet


class CoverageStore:
    def __init__(self, db_path: Path) -> None: ...
    def save_questions(self, posting_id: int, version: str, questions: QuestionSet) -> None: ...
    def get_questions(self, posting_id: int, version: str) -> QuestionSet | None: ...
    def save(self, coverage: Coverage) -> None: ...         # replaces gaps
    def get(self, posting_id: int) -> Coverage | None: ...
    def open_gaps(self) -> list[dict]:
        """One per question_key over actionable postings: keys as an item of
        GET /api/needs-answer, with 'suggestion_answer_id' and
        'suggestion_confidence' in place of 'suggestion'."""
        ...
    def postings_for(self, question_key: str) -> list[int]: ...
    def summary(self) -> dict:
        """{'postings','complete','with_gaps','unknown'} over actionable postings."""
        ...
```

```python
# file: monitor/feeds/greenhouse_questions.py
from __future__ import annotations

from answers.models import QuestionSet
from core.request_guard import RequestGuard


class GreenhouseQuestionReader:
    platform = "greenhouse"

    def __init__(self, guard: RequestGuard) -> None: ...
    def fetch(self, board_id: str, posting_id: str) -> QuestionSet: ...


def create_question_reader(guard: RequestGuard) -> GreenhouseQuestionReader:
    return GreenhouseQuestionReader(guard)
```

URL: `https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}?questions=true`.
Mapping: one `Question` per question entry; of several fields take the `input_file` one,
else the first; skip `input_hidden`. Types: `input_text`->text, `textarea`->long_text,
`multi_value_single_select`->single_select, `multi_value_multi_select`->multi_select,
`input_file`->file, anything else->unsupported. Sections `questions`, `location_questions`,
`compliance[].questions`, `demographic_questions.questions` (field_name = its id) .
`data_compliance` carries consent flags but no text, so it produces nothing here: the
preparer reads the consent text on the page and passes it to `is_approved`. Any of these
sections may be null or absent. The saved fixtures cover six types (the five mapped above
plus `input_hidden`) and `demographic_questions` is null in all of them: that mapping
follows the documented shape, is unverified, and its tests must say so. Category: compliance and
demographic -> demographic; otherwise general (the matcher upgrades by text).

```python
# file: answers/coverage.py
from __future__ import annotations

from collections.abc import Mapping

from answers.matching import Matcher
from answers.models import Coverage, MatchResult, Question
from answers.protocols import QuestionReader
from core.events import EventBus


class CoverageService:
    def __init__(
        self, postings, store, question_readers: Mapping[str, QuestionReader],
        answers, matcher: Matcher, legal, resume, bus: EventBus,
    ) -> None: ...
    def refresh_posting(self, posting_id: int) -> Coverage: ...
    def refresh_all(self) -> int:
        """Every actionable posting. Refetch questions only when the posting version
        (updated_at, else first_seen_at) changed. Publishes coverage_updated."""
        ...
    def resolve(self, question: Question, company: str) -> MatchResult:
        """classify_category, then match against the current store. Legal questions
        are filled only through approvals (below)."""
        ...
```

**Coverage rules.** A required question counts as filled when: the matcher says `FILLED`;
or it is a resume file field and `resume.available()`; or it is a legal question (checkbox,
or a select with exactly one option) whose text (`label`, `description`, option labels
joined by newlines) is approved for that employer. Every other required question is a gap,
including unsupported types and a required cover-letter file. A required legal text not yet
approved goes to `legal_pending` (`legal.require` queues it) and makes the status `gaps`.
A legal select with several options is an ordinary gap answered once. Platform without a
question reader: status `unknown`. Reader failure: `error` with its code.

### 5.6 Apply flow models (#130, shared)

```python
# file: applyflow/models.py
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
```

```python
# file: applyflow/protocols.py
from __future__ import annotations

from typing import Protocol

from applyflow.models import (
    GateDecision,
    GateInput,
    Page,
    PrepareRequest,
    PrepareResult,
    QueueItem,
)


class FormPreparer(Protocol):
    platform: str

    def form_urls(self, item: QueueItem) -> list[str]:
        """Candidates, best first. The queue uses the first one the guard allows."""
        ...

    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult:
        """goto(request.url), fill, stop. Runs on the browser thread. Never clicks
        Submit, never signs in, never touches a human check. No network besides
        what the page itself does."""
        ...


class SubmitGate(Protocol):
    def evaluate(self, data: GateInput) -> GateDecision: ...
```

### 5.7 Apply flow modules (owned)

```python
# file: applyflow/states.py
from __future__ import annotations

from applyflow.models import ItemState

TRANSITIONS: dict[ItemState, frozenset[ItemState]] = {}   # fill from section 3


class InvalidTransition(Exception):
    code = "invalid_transition"


class EvidenceRequired(Exception):
    code = "evidence_required"


def can_transition(current: ItemState, new: ItemState) -> bool: ...
def check_transition(current: ItemState, new: ItemState) -> None: ...
```

```python
# file: db/queue_store.py
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from applyflow.models import ItemState, NewQueueItem, QueueItem


class QueueStore:
    def __init__(self, db_path: Path) -> None: ...
    def enqueue(self, new: NewQueueItem) -> tuple[QueueItem, bool]:
        """Idempotent on (platform, board_id, external_id): (item, created)."""
        ...
    def get(self, item_id: int) -> QueueItem: ...                      # NotFound
    def list_items(self, states: Sequence[ItemState] | None = None) -> list[QueueItem]:
        """Oldest first."""
        ...
    def active(self) -> QueueItem | None: ...
    def next_prepared(self) -> QueueItem | None: ...
    def counts(self) -> dict[str, int]: ...             # every state, zero included
    def transition(self, item_id: int, new: ItemState, *, reason_code: str | None = None,
                   reason_detail: str | None = None, unfilled: Sequence[dict] | None = None,
                   human_check: str | None = None,
                   submitted_by: str | None = None) -> QueueItem:
        """Atomic check-and-set. new=APPLIED raises EvidenceRequired. PREPARING
        increments attempts. A second active item raises InvalidTransition."""
        ...
    def mark_applied(self, item_id: int, evidence_id: int,
                     application_id: int | None) -> QueueItem:
        """EvidenceRequired unless that evidence row belongs to this item."""
        ...
    def recover(self) -> int:
        """preparing->prepared; ready, submitted->unknown (reason 'restarted')."""
        ...
```

```python
# file: applyflow/evidence.py
from __future__ import annotations

import sqlite3
from pathlib import Path

from applyflow.models import Detection, Evidence, Page

PATTERNS_FILE = Path(__file__).with_name("confirmation_patterns.json")
# {"greenhouse": {"confirm_url": [regex], "confirm_text": [regex],
#                 "error_selectors": [css], "form_selectors": [css]}}


class ConfirmationDetector:
    def __init__(self, patterns_file: Path = PATTERNS_FILE) -> None: ...
    def classify(self, page: Page, platform: str) -> Detection:
        """Read only. CONFIRMED needs a pattern match; unsure is never CONFIRMED."""
        ...


class EvidenceStore:
    def __init__(self, db_path: Path, evidence_dir: Path) -> None: ...
    def capture(self, page: Page, queue_id: int, detection: Detection) -> Evidence:
        """CONFIRMED only. Full-page PNG to evidence_dir/<queue_id>/, then the row."""
        ...
    def add_owner_statement(self, *, queue_id: int | None = None,
                            application_id: int | None = None, note: str | None = None,
                            conn: sqlite3.Connection | None = None) -> Evidence: ...
    def get(self, evidence_id: int) -> Evidence: ...                   # NotFound
    def for_queue(self, queue_id: int) -> list[Evidence]: ...
    def link_application(self, evidence_id: int, application_id: int) -> None: ...
```

```python
# file: db/applications_store.py
from __future__ import annotations

from pathlib import Path

from applyflow.models import QueueItem


class AlreadyApplied(Exception):
    code = "already_applied"


class ApplicationsStore:
    def __init__(self, db_path: Path, evidence) -> None: ...

    def is_applied(self, platform: str, external_id: str) -> bool:
        """A row whose status is not failed, unknown or error."""
        ...

    def create_manual(self, *, job_title: str, company: str, apply_url: str = "",
                      location: str | None = None, platform: str = "manual",
                      external_id: str | None = None, posting_id: int | None = None,
                      match_score: int = 0, status: str = "applied",
                      applied_at: str | None = None, notes: str | None = None) -> int:
        """status in applied|failed|unknown. 'applied' writes the owner_statement
        evidence in the same transaction. AlreadyApplied."""
        ...

    def create_from_queue(self, item: QueueItem, status: str,
                          resume_path: str | None) -> int:
        """source 'queue'. Call for applied (after evidence), failed and unknown.
        Updates the earlier failed/unknown row of the same attempt instead of adding."""
        ...

    def set_status(self, application_id: int, status: str, notes: str | None) -> None:
        """PATCH path. Changing to 'applied' also records an owner_statement."""
        ...
```

```python
# file: applyflow/browser_session.py
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from applyflow.models import Page

T = TypeVar("T")


class BrowserError(Exception):
    code = "browser_unavailable"


class BrowserClosed(BrowserError):
    """The owner closed the page or browser while it was needed."""
    code = "page_closed"


class BrowserSession:
    def __init__(self, profile_dir: Path | None = None, *, headless: bool = False) -> None:
        """No side effects. profile_dir None -> get_data_dir()/'browser_profile',
        resolved at first use. Default automation flags; no hiding."""
        ...

    def run(self, fn: Callable[[Page], T], *, timeout: float = 120.0,
            reopen: bool = True) -> T:
        """Run fn(page) on the single browser thread and wait. Starts the browser and
        page if needed; with reopen=False a closed page raises BrowserClosed.
        Exceptions from fn propagate; closed-target errors become BrowserClosed."""
        ...

    def is_open(self) -> bool: ...
    def close(self) -> None: ...            # idempotent, safe from any thread
```

```python
# file: applyflow/preparers/greenhouse.py
from __future__ import annotations

from applyflow.models import Page, PrepareRequest, PrepareResult, QueueItem


class GreenhousePreparer:
    platform = "greenhouse"

    def form_urls(self, item: QueueItem) -> list[str]:
        """https://job-boards.greenhouse.io/{board_id}/jobs/{external_id}, then
        item.apply_url. Never an /embed/ URL: all Greenhouse hosts disallow it."""
        ...

    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult: ...


def create_preparer() -> GreenhousePreparer:
    return GreenhousePreparer()
```

```python
# file: applyflow/queue_service.py
from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from applyflow.models import Evidence, QueueItem
from applyflow.protocols import FormPreparer, SubmitGate
from core.clock import Clock
from core.events import EventBus


class QueueError(Exception):
    """code: queue_empty | queue_busy | item_awaiting_owner | unsupported_platform"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class QueueService:
    def __init__(
        self, *, store, postings, watchlist, coverage, coverage_store, legal, resume,
        applications, evidence, detector, browser, guard,
        preparers: Mapping[str, FormPreparer], gate: SubmitGate, bus: EventBus,
        clock: Clock, needs_signin=None,
        human_check: Callable[[object], str | None] | None = None,
    ) -> None: ...

    def refresh(self) -> int:
        """Enqueue actionable postings with 'complete' coverage, a preparer and no
        earlier application; dismiss prepared items whose posting closed
        ('posting_closed'), was dismissed or applied by hand. Returns added."""
        ...

    def open(self, item_id: int, *, auto_advance: bool = True) -> QueueItem:
        """Check state, resume and busy; move to preparing; hand to the queue thread;
        return at once. QueueError, ResumeError, InvalidTransition."""
        ...

    def open_next(self, *, auto_advance: bool = True) -> QueueItem: ...
    def release(self, item_id: int) -> QueueItem: ...        # ready -> prepared
    def mark_submitted(self, item_id: int) -> QueueItem: ...
    def record_outcome(self, item_id: int, outcome: str, note: str | None = None) -> QueueItem:
        """applied|failed|unknown, from ready, submitted, unknown or failed (via
        submitted when ready). 'applied' records an owner_statement."""
        ...
    def retry(self, item_id: int) -> QueueItem: ...          # -> prepared
    def dismiss(self, item_id: int) -> QueueItem: ...
    def evidence_for(self, item_id: int) -> list[Evidence]: ...
    def screenshot_path(self, item_id: int, evidence_id: int) -> Path:
        """Only inside the data directory. NotFound."""
        ...
    def approval_preview(self) -> tuple[list[int], list[int]]:
        """(unattended candidates, one click): candidates are prepared items with
        complete coverage and an opted-in company, if the gate can ever allow."""
        ...
    def approve_all(self) -> tuple[list[int], list[int]]:
        """Same split; candidates are processed one by one on the queue thread."""
        ...
    def start(self) -> None: ...            # store.recover(), queue + watcher thread
    def stop(self, timeout: float = 10.0) -> None: ...
```

**Redirects and frames.** Some boards send the hosted page on to the company's own site.
After `goto`, and before filling inside any frame, the preparer calls
`request.is_allowed(url)`; if refused (for example a form framed from `/embed/`) it returns
`FAILED` with `disallowed_by_rules` and fills nothing. The owner then applies by hand.

**Queue thread (#160).** For an opened item: pick the first `form_urls` entry that
`guard.check` allows (none: failed, `disallowed_by_rules`), `guard.wait_turn`, then
`browser.run(preparer.prepare)`. `is_approved` is
`legal.require(company, text).status == "approved"`; `is_allowed` is
`guard.check(url).allowed`, False on any `GuardError`. READY -> ready. INCOMPLETE and HUMAN_CHECK -> ready with
`unfilled` / `human_check` set and reason `incomplete` / `human_check` (the owner finishes
by hand). SIGN_IN_REQUIRED -> `needs_signin`. FAILED or an exception -> failed.
While ready or submitted, poll every 1 s with `browser.run(detector.classify, reopen=False)`:
CONFIRMED -> submitted, `evidence.capture`, `applications.create_from_queue('applied')`,
`link_application`, `store.mark_applied`, `postings.set_decision('applied')`, then the next
prepared item if `auto_advance`. VALIDATION_ERROR -> submitted then failed with the text,
and keep watching. FORM_GONE for 30 s -> submitted then unknown. BrowserClosed -> unknown
(`page_closed`). Unattended: only when `gate.evaluate(...).allowed`, click
`result.submit_selector`, set `submitted_by='app'`; the same evidence rules apply.
`SubmitGate` default:

```python
# file: applyflow/gate.py
from __future__ import annotations

from applyflow.models import GateDecision, GateInput


class Gate:
    """Scaffold and M3 behaviour: never allow. #191 implements the four conditions."""

    def evaluate(self, data: GateInput) -> GateDecision:
        return GateDecision(allowed=False)


def create_gate() -> Gate:
    return Gate()
```

### 5.8 M5 and M6 stubs (interfaces fixed now, built in wave F)

For M6, **section 13 extends and, where they differ, replaces** the blocks here and the
`/api/signin` rows of 6.2.

```python
# file: applyflow/session_status.py
from __future__ import annotations

from pathlib import Path

from applyflow.models import Page, SessionState, SessionStatus


class SessionStatusService:
    def __init__(self, db_path: Path, browser, watchlist, guard, bus) -> None: ...
    def classify(self, page: Page, platform: str) -> SessionState: ...   # read only
    def list_all(self) -> list[SessionStatus]: ...
    def get(self, company_id: int) -> SessionStatus: ...
    def record(self, company_id: int, state: SessionState) -> SessionStatus: ...
    def open_sign_in(self, company_id: int) -> None:
        """Hand the portal page to the browser thread and return at once."""
        ...
```

```python
# file: applyflow/needs_signin.py
from __future__ import annotations

from applyflow.models import QueueItem


class NeedsSignin:
    def __init__(self, store, sessions, bus) -> None: ...
    def waiting(self) -> list[QueueItem]: ...
    def resume(self, company_id: int) -> int:
        """needs_signin -> prepared for that company; returns how many."""
        ...
```

```python
# file: applyflow/session_report.py
from __future__ import annotations


class SessionReport:
    def __init__(self, sessions, watchlist) -> None: ...
    def report(self) -> list[dict]:
        """{"company_id","name","lifetimes_hours": [float], "current_state"}"""
        ...
```

`applyflow/human_check.py` (#181, not stubbed) exposes
`detect_human_check(page) -> str | None`; it is picked up by name. The Workday sitemap
reader (#164) is a normal `FeedReader` in `monitor/feeds/workday.py` with
`create_reader(guard)`: records may have an empty location and description; an employer
whose rules refuse raises `DisallowedByRules`, which the poller turns into
`not_monitored_rules`. Question readers (#178, #180) and preparers (#177, #179, #184)
implement `QuestionReader` and `FormPreparer` with the factories `create_question_reader(guard)`
and `create_preparer()`. None of them needs a change outside its own files.

## 6. API

All under the existing bearer-token check and rate limiter. JSON in and out. Every error
is `{"error": "<translated text>", "code": "<code>"}`. Common to all endpoints: 400
`request_body_json`, 401, 429, 500 `internal_error`; 404 `not_found` for unknown ids.
Lists take `limit` (1-200, default 50) and `offset` and return `{"items": [...], "total": n}`.

```python
# file: routes/common.py
from __future__ import annotations

from flask import current_app, jsonify, request

from core.i18n import t


def services():
    return current_app.extensions["autoapply"]


def api_error(code: str, status: int, **params: object):
    return jsonify({"error": t(f"common.errors.{code}", **params), "code": code}), status


def json_body() -> dict | None:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def page_args() -> tuple[int, int]:
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    return max(1, min(limit, 200)), max(0, offset)
```

### 6.1 Objects

```text
Company   {id, name, careers_url, platform, board_id, status, reason_code, reason,
           needs_sign_in, enabled, unattended_submit, last_polled_at, last_poll_ok,
           last_error_code, created_at, updated_at}
Posting   {id, company_id, company_name, platform, board_id, posting_id, title, location,
           department, url, apply_url, published_at, updated_at, first_seen_at,
           last_seen_at, closed_at, state, decision, score, matches, skip_reason}
Answer    {id, kind, key, question, value, value_type, category, company, sensitive,
           source, aliases, created_at, updated_at}
Legal     {id, employer, text, text_hash, status, first_seen_at, approved_at, withdrawn_at}
QueueItem {id, posting_id, company_id, company, title, platform, apply_url, state,
           reason_code, reason, unfilled: [{field_name, label}], human_check,
           submitted_by, application_id, attempts, created_at, updated_at}
Evidence  {id, kind, confirmation_text, url, note, captured_at, has_screenshot}
```

`reason` is `t("common.reason." + reason_code)` or null. File paths are never returned.

### 6.2 Endpoints

| Method and path (owner) | Request | Success | Errors |
|---|---|---|---|
| GET `/api/watchlist` (#135) | - | 200 list of Company | |
| POST `/api/watchlist` | `{"name"?, "careers_url"?, "unattended_submit"?: bool}` (name or URL; name defaults to the URL host) | 201 Company with `status:"resolving"` | 400 `name_or_url_required`, `invalid_url`; 409 `duplicate_company` |
| PATCH `/api/watchlist/<id>` | `{"name"?, "careers_url"?, "enabled"?, "unattended_submit"?}` | 200 Company | 400, 404, 409 as above |
| DELETE `/api/watchlist/<id>` | - | 200 `{"success": true}` | 404 |
| POST `/api/watchlist/load-starting` | - | 200 `{"added": n, "skipped": n}` | 500 `starting_file_invalid` |
| GET `/api/postings` (#140) | query `state, decision, matching=true|false, company_id` | 200 `{"items":[Posting], "total": n, "new_count": n}` | 400 `invalid_filter` |
| GET `/api/postings/<id>` | - | 200 Posting plus `description_text` | 404 |
| POST `/api/postings/seen` | `{"ids": [int]}` (max 200) | 200 `{"updated": n}` | 400 `invalid_ids` |
| POST `/api/postings/<id>/dismiss` | - | 200 Posting | 404 |
| POST `/api/postings/<id>/restore` | - | 200 Posting (`decision:"none"`) | 404; 409 `already_applied` |
| POST `/api/applications` (#145) | `{"posting_id": int, "status"?, "applied_at"?, "notes"?}` or `{"job_title", "company", "apply_url"?, "location"?, "platform"?, "status"?, "applied_at"?, "notes"?}`; status `applied` (default), `failed`, `unknown` | 201 Application (existing fields plus `source`, `posting_id`). With `posting_id` and `applied` the posting's decision becomes `applied` | 400 `missing_fields`, `invalid_status`, `invalid_url`, `invalid_date`; 404 `posting_not_found`; 409 `already_applied` |
| PATCH `/api/applications/<id>` (existing, #145) | `{"status"?, "notes"?}` | 200 `{"success": true}` | 400, 404 |
| GET `/api/monitor/status` (#146) | - | 200 `{"running", "paused", "polls_per_day", "companies": [{"company_id", "name", "last_polled_at", "last_poll_ok", "last_error_code", "next_poll_at"}]}` | |
| POST `/api/monitor/pause`, `/resume` | - | 200 status as above | |
| POST `/api/monitor/run-now` | - | 202 status | 409 `monitor_paused` |
| GET `/api/reports/platform-split` (#147) | - | 200 `{"total", "supported", "not_yet_supported", "needs_sign_in", "platforms": [{"platform", "count", "supported", "not_yet_supported", "needs_sign_in"}]}`; no platform is `"other"` | |
| GET `/api/answers` (#148) | query `kind, category` | 200 list of Answer (no paging) | 400 `invalid_filter` |
| POST `/api/answers` | `{"kind", "question", "value", "value_type", "category", "key"?, "company"?}` | 201 Answer | 400 `invalid_category`, `invalid_value_type`, `invalid_value`; 409 `duplicate_answer` |
| PATCH `/api/answers/<id>` | `{"question"?, "value"?, "value_type"?, "category"?, "company"?}` | 200 Answer | 400, 404 |
| DELETE `/api/answers/<id>` | - | 200 `{"success": true}` | 404 |
| GET `/api/answers/export` | - | 200 attachment `{"version": 1, "answers": [Answer], "legal_approvals": [Legal]}` | |
| DELETE `/api/answers` | `{"confirm": "DELETE"}` | 200 `{"deleted": n}` (answers and approvals) | 400 `confirm_required` |
| POST `/api/answers/import` | - | 200 `{"imported": [str], "skipped": [{"question", "reason"}]}` | 409 `config_not_found` |
| GET `/api/needs-answer` (#152) | - | 200 `{"items": [{"question_key", "question", "field_type", "category", "options": [{"label","value"}], "postings": [{"id","company_name","title"}], "posting_count", "suggestion": null or {"answer_id","question","value","confidence"}}], "total", "coverage": {"postings","complete","with_gaps","unknown"}}` | |
| POST `/api/needs-answer/answer` | `{"question_key", "value", "company"?: str}` (selects: option value or list) | 200 `{"answer_id", "cleared_postings": n}` | 400 `invalid_value`; 404 `not_found` |
| POST `/api/needs-answer/confirm` | `{"question_key", "answer_id", "accept": bool}` | 200 `{"accepted", "cleared_postings": n}` | 400; 404; 409 `protected_question` |
| GET `/api/legal` (#154) | query `status` | 200 list of Legal | 400 `invalid_filter` |
| POST `/api/legal/<id>/approve` | `{"text_hash"}` | 200 Legal | 404; 409 `text_changed` |
| POST `/api/legal/<id>/withdraw` | - | 200 Legal | 404 |
| GET `/api/queue` (#160) | query `state` (repeatable) | 200 `{"items":[QueueItem], "total", "counts": {state: n}, "active_id": int|null}` | 400 `invalid_filter` |
| POST `/api/queue/refresh` | - | 200 `{"added": n}` | |
| POST `/api/queue/open-next` | `{"auto_advance"?: true}` | 202 QueueItem | 409 `queue_empty`, `queue_busy`, `item_awaiting_owner`, `resume_not_set`, `resume_invalid` |
| POST `/api/queue/<id>/open` | same | 202 QueueItem | 404; 409 as above, `invalid_transition` |
| POST `/api/queue/<id>/release`, `/submitted`, `/retry`, `/dismiss` | - | 200 QueueItem | 404; 409 `invalid_transition` |
| POST `/api/queue/<id>/outcome` | `{"outcome": "applied"|"failed"|"unknown", "note"?}` | 200 QueueItem | 400 `invalid_outcome`; 404; 409 |
| GET `/api/queue/<id>/evidence` | - | 200 `{"items":[Evidence]}` | 404 |
| GET `/api/queue/<id>/evidence/<eid>/screenshot` | - | 200 `image/png` (fetch with the token, show as blob URL) | 404 |
| GET `/api/queue/approval-preview` | - | 200 `{"unattended": [id], "one_click": [id]}` | |
| POST `/api/queue/approve-all` | `{"confirm": true}` | 202 same shape | 400 `confirm_required` |
| GET `/api/signin` (#183) | - | 200 `{"items":[{"company_id","name","platform","status","first_seen_at","expired_at","checked_at"}]}` | |
| POST `/api/signin/<company_id>/open` | - | 202 `{"success": true}` | 404; 409 `browser_unavailable` |
| GET `/api/signin/waiting` | - | 200 `{"items":[QueueItem]}` | |
| GET `/api/signin/report` | - | 200 `{"items":[{"company_id","name","lifetimes_hours","current_state"}]}` | |

The resume keeps the existing `/api/config/default-resume` endpoints. Blueprints are named
`<module>_bp` (`watchlist_bp`, `postings_bp`, `monitor_bp`, `reports_bp`, `answers_bp`,
`needs_answer_bp`, `legal_bp`, `queue_bp`, `signin_bp`).

Route tests do not import `app`:

```python
app = Flask(__name__)
app.register_blueprint(watchlist_bp)
app.extensions["autoapply"] = SimpleNamespace(watchlist=WatchlistStore(tmp_db), bus=EventBus())
```

## 7. Socket events

Server to client only; payloads carry no personal data or answer values. A client treats
an event as "refetch now". The same names are the bus topics.

| Event | Payload | Published by |
|-------|---------|--------------|
| `watchlist_updated` | `{"company_id": int, "status": str}` | watchlist routes, resolve worker |
| `postings_updated` | `{"company_id": int|null, "new": n, "updated": n, "closed": n}` | poller, postings and applications routes |
| `monitor_status` | `{"running": bool, "paused": bool}` | monitor service (state change, after each poll round) |
| `coverage_updated` | `{"postings": n}` | coverage service |
| `answers_changed` | `{}` | answers and needs-answer routes, importer route |
| `legal_updated` | `{"pending": n}` | LegalApprovals |
| `queue_updated` | `{"id": int|null, "state": str|null, "reason_code": str|null}` | queue service |
| `signin_updated` | `{"company_id": int, "status": str}` | session status service |

## 8. Frontend

`static/js/live.js` and the template are shared (#130). Each screen module owns its root.

```js
// static/js/live.js  (shared, written by #130)
export function onServerEvent(name, handler) {}
// refresh() runs on each listed event and every intervalMs, only while `screen` is visible.
export function subscribe(screen, events, refresh, intervalMs = 10000) {}
// fetch + JSON; throws ApiError {status, code, message} from the error body.
export async function apiJson(url, opts) {}

// every screen module
export function init() {}   // once at start: build static markup, bind, subscribe
export function load() {}   // each time the screen is shown
```

| Screen (`data-screen`) | Container | Module | Issue |
|---|---|---|---|
| dashboard | `#monitor-control-root` | `monitor-control.js` | #146 |
| watchlist | `#watchlist-root` | `watchlist.js` | #143 |
| watchlist | `#platform-split-root` | `platform-split.js` | #147 |
| postings | `#postings-root` | `postings.js` | #144 |
| needs-answer | `#needs-answer-root` | `needs-answer.js` | #152 |
| needs-answer | `#legal-approvals-root` | `legal-approvals.js` | #154 |
| stored-info | `#stored-info-root` | `stored-info.js` | #153 |
| queue | `#ready-queue-root` | `ready-queue.js` | #161 |
| queue | `#needs-signin-root` | `needs-signin.js` | #183 |
| queue | `#approve-all-btn` (static, disabled, outside the other roots) | `approve-all.js` | #194 |
| signin | `#signin-panel-root` | `signin-panel.js` | #165 |

- #130 adds the nav tabs (`common.nav.*`), the `#screen-<name>` sections, a `<link>` for
  every CSS file below, imports and `init()`/`load()` wiring in `app.js` and
  `navigation.js`, and hides (keeps in the DOM) the legacy Start/Stop bot card.
- Modules build DOM with `textContent`/`escHtml`; no inline `onclick`, no new globals.
- The stored-info screen masks values where `sensitive` until a reveal button is pressed.
- Retrying an `unknown` queue item asks for confirmation first (double-submit risk).
- Accessibility: semantic elements, labelled controls, full keyboard use, `:focus-visible`,
  one `aria-live="polite"` status region per screen, focus kept across refreshes (update
  rows in place), `prefers-reduced-motion` respected in each CSS file.
- CSS classes are prefixed with the area name; reuse `main.css` variables and components.

**UI tests.** #130 writes `tests/ui_harness.py`:
`open_ui(page, api: dict[str, object]) -> list[tuple[str, str, object]]` serves the rendered
template and `static/` to a headless Playwright page under `http://ui.test/` by route
interception, stubs the CDN scripts, answers `"GET /api/x"` keys from `api` (others `{}`)
and returns the requests made; `emit(page, name, payload)` fires a socket event. Skip when
no browser is installed.

### 8.1 Translations

Area files `static/locales/{en,es}/<area>.json` are merged under the top-level key
`<area>`: `watchlist.json` `{"title": ...}` is `t('watchlist.title')`.

- `core/i18n.py`: `_load_locale(locale)` merges `static/locales/<locale>/*.json` into the
  main dictionary. `static/js/i18n.js`: fetches the main file and every name in
  `const AREAS = [...]`; a missing area file is ignored.
- Areas: `common, watchlist, postings, monitor, reports, needs-answer, stored-info, legal,
  ready-queue, signin, approve-all`.
- `common.json` is **shared**: #130 writes `common.nav.*`, `common.approve_all`, and
  `common.errors.<code>` / `common.reason.<code>` for every code below, in en and es.
  Issues without a locale file use only these.
- #130 adds a test for en/es key parity across every area file, and adds `status.failed`,
  `status.unknown` labels plus the two options to the applications screen.

Error codes: `request_body_json, not_found, request_failed, disallowed_by_rules,
rules_unavailable, blocked_address, challenge_page, response_too_large, store_error, duplicate, feed_error,
board_not_found, feed_format, name_or_url_required, invalid_url, duplicate_company,
starting_file_invalid, invalid_filter, invalid_ids, already_applied, posting_not_found,
missing_fields, invalid_status, invalid_date, monitor_paused, invalid_category,
invalid_value_type, invalid_value, duplicate_answer, confirm_required, config_not_found,
protected_question, text_changed, resume_not_set, resume_invalid, queue_empty, queue_busy,
item_awaiting_owner, unsupported_platform, invalid_transition, evidence_required,
invalid_outcome, browser_unavailable, page_closed, internal_error`.

Reason codes: `workday_from_m6, unknown_platform, duplicate_company, disallowed_by_rules,
rules_unavailable, blocked_address, challenge_page, request_failed, excluded_keyword, blacklisted,
below_threshold, not_configured, incomplete, human_check, page_closed,
restarted, posting_closed, posting_dismissed, applied_by_hand, validation_error,
no_confirmation, prepare_failed, browser_unavailable, secret, exists`.

## 9. Wiring (dependency injection)

`app_services.py` is the only place that constructs services. Per-platform modules are
loaded by name, so later platforms add files only.

```python
# file: app_services.py
from __future__ import annotations

import importlib
import logging
import threading
from dataclasses import dataclass, field
from typing import Any

from answers.coverage import CoverageService
from answers.importer import AnswersImporter
from answers.legal import LegalApprovals
from answers.matching import Matcher
from answers.resume_file import ResumeFile
from applyflow.browser_session import BrowserSession
from applyflow.evidence import ConfirmationDetector, EvidenceStore
from applyflow.gate import create_gate
from applyflow.needs_signin import NeedsSignin
from applyflow.queue_service import QueueService
from applyflow.session_report import SessionReport
from applyflow.session_status import SessionStatusService
from config import settings
from core import filter as job_filter
from core.clock import SystemClock
from core.events import EventBus, Worker
from core.request_guard import RequestGuard
from db.answers_store import AnswersStore
from db.applications_store import ApplicationsStore
from db.coverage_store import CoverageStore
from db.postings_store import PostingsStore
from db.queue_store import QueueStore
from db.watchlist_store import WatchlistStore
from monitor.models import Platform
from monitor.poller import Poller
from monitor.resolver import Resolver
from monitor.service import MonitorService

logger = logging.getLogger(__name__)


def _plugin(module: str, name: str) -> Any:
    """Attribute `name` of module, or None if the module does not exist."""
    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError as e:
        if e.name != module:
            raise
        return None
    return getattr(mod, name)


def _per_platform(pattern: str, factory: str, *args: Any) -> dict[str, Any]:
    """{platform: factory(*args)} for every platform module that exists."""
    found = {p.value: _plugin(pattern.format(p.value), factory) for p in Platform}
    return {name: make(*args) for name, make in found.items() if make is not None}


@dataclass
class Services:
    bus: EventBus
    guard: RequestGuard
    watchlist: WatchlistStore
    postings: PostingsStore
    applications: ApplicationsStore
    answers: AnswersStore
    legal: LegalApprovals
    coverage_store: CoverageStore
    coverage: CoverageService
    resume: ResumeFile
    importer: AnswersImporter
    resolver: Resolver
    poller: Poller
    monitor: MonitorService
    browser: BrowserSession
    evidence: EvidenceStore
    queue_store: QueueStore
    queue: QueueService
    sessions: SessionStatusService
    needs_signin: NeedsSignin
    session_report: SessionReport
    resolve_worker: Worker
    coverage_worker: Worker
    queue_worker: Worker
    _stop: threading.Event = field(default_factory=threading.Event)

    def start(self, socketio: Any) -> None:
        """Call once, on the serving thread, just before socketio.run()."""
        socketio.start_background_task(self.bus.pump, socketio.emit, socketio.sleep, self._stop)
        for part in (self.resolve_worker, self.coverage_worker, self.queue_worker,
                     self.queue, self.monitor):
            try:
                part.start()
            except NotImplementedError:
                logger.warning("Not built yet: %s", type(part).__name__)
        self.resolve_worker.poke()

    def stop(self) -> None:
        """Idempotent; called by app.graceful_shutdown()."""
        self._stop.set()
        for close in (self.monitor.stop, self.queue.stop, self.browser.close,
                      self.resolve_worker.stop, self.coverage_worker.stop,
                      self.queue_worker.stop):
            try:
                close()
            except Exception as e:
                logger.warning("Shutdown step failed: %s", e)


def build_services() -> Services:
    """Construct everything. No threads, no network, no browser."""
    data_dir = settings.get_data_dir()
    db_path = data_dir / "autoapply.db"
    clock, bus, guard = SystemClock(), EventBus(), RequestGuard()
    load = settings.load_config

    watchlist = WatchlistStore(db_path)
    postings = PostingsStore(db_path)
    answers = AnswersStore(db_path)
    legal = LegalApprovals(db_path, bus)
    coverage_store = CoverageStore(db_path)
    resume = ResumeFile(load)
    evidence = EvidenceStore(db_path, data_dir / "evidence")
    applications = ApplicationsStore(db_path, evidence)

    readers = _per_platform("monitor.feeds.{}", "create_reader", guard)
    resolver = Resolver(guard, frozenset(readers))
    poller = Poller(
        watchlist, postings, readers,
        lambda record, company: job_filter.score_posting(record, company, load()),
        bus, clock, load,
    )
    monitor = MonitorService(db_path, poller, watchlist, bus, load)
    coverage = CoverageService(
        postings, coverage_store,
        _per_platform("monitor.feeds.{}_questions", "create_question_reader", guard),
        answers, Matcher(), legal, resume, bus,
    )
    browser = BrowserSession()
    queue_store = QueueStore(db_path)
    sessions = SessionStatusService(db_path, browser, watchlist, guard, bus)
    needs_signin = NeedsSignin(queue_store, sessions, bus)
    queue = QueueService(
        store=queue_store, postings=postings, watchlist=watchlist, coverage=coverage,
        coverage_store=coverage_store, legal=legal, resume=resume,
        applications=applications, evidence=evidence, detector=ConfirmationDetector(),
        browser=browser, guard=guard,
        preparers=_per_platform("applyflow.preparers.{}", "create_preparer"),
        gate=create_gate(), bus=bus, clock=clock, needs_signin=needs_signin,
        human_check=_plugin("applyflow.human_check", "detect_human_check"),
    )

    def resolve_pending() -> None:
        for company in watchlist.list_resolving():
            done = watchlist.apply_resolution(
                company.id, resolver.resolve(company.careers_url or company.name))
            bus.publish("watchlist_updated", {"company_id": done.id, "status": done.status})
            monitor.wake()

    resolve_worker = Worker("resolve", resolve_pending, interval=300)
    coverage_worker = Worker("coverage", coverage.refresh_all, interval=300)
    queue_worker = Worker("queue-refresh", queue.refresh, interval=60)

    bus.subscribe("watchlist_updated", lambda p: (
        resolve_worker.poke() if p.get("status") == "resolving" else None))
    for topic in ("postings_updated", "answers_changed", "legal_updated"):
        bus.subscribe(topic, lambda p: coverage_worker.poke())
    bus.subscribe("coverage_updated", lambda p: queue_worker.poke())

    return Services(
        bus=bus, guard=guard, watchlist=watchlist, postings=postings,
        applications=applications, answers=answers, legal=legal,
        coverage_store=coverage_store, coverage=coverage, resume=resume,
        importer=AnswersImporter(answers, load), resolver=resolver, poller=poller,
        monitor=monitor, browser=browser, evidence=evidence, queue_store=queue_store,
        queue=queue, sessions=sessions, needs_signin=needs_signin,
        session_report=SessionReport(sessions, watchlist), resolve_worker=resolve_worker,
        coverage_worker=coverage_worker, queue_worker=queue_worker,
    )
```

Edits #130 makes so this is used:

- `app.create_app()`: after `Database(...)`,
  `flask_app.extensions["autoapply"] = build_services()`; register the new blueprints;
  also set `app_state.services` to the same object, and `graceful_shutdown()` calls
  `app_state.services.stop()` when it is not None. `create_app` never calls `start()`, so
  tests that import `app` start nothing.
- `run.py` (headless) and `shell/main.py` (`_run_flask`):
  `app.extensions["autoapply"].start(socketio)` before `socketio.run`.
- `config/settings.py`: `class MonitorConfig(BaseModel): polls_per_day: int = Field(4,
  ge=1, le=24); jitter_minutes: int = Field(15, ge=0, le=60)` and
  `AppConfig.monitor: MonitorConfig = MonitorConfig()`.
- `pyproject.toml`: add `monitor*`, `answers*`, `applyflow*` (and `app_services`) to the
  package and isort lists. Each new package and `monitor/feeds/`, `applyflow/preparers/`
  has an empty `__init__.py`.

## 10. File ownership

### 10.1 Wave B

| Issue | Files |
|---|---|
| #129 | `core/request_guard.py`, `core/clock.py`, `tests/test_request_guard.py` |
| #130 | everything in 10.2; all stubs |

**#129 merges before #130** (the scaffold imports the guard and the clock).

### 10.2 Shared files: written by #130, edited by no wave-C issue

`app.py`, `app_state.py`, `app_services.py`, `run.py`, `shell/main.py`, `pyproject.toml`,
`config/settings.py`, `db/database.py`, `db/models.py`, `db/connection.py`, `db/errors.py`,
`core/events.py`, `core/i18n.py`, `monitor/__init__.py`, `monitor/feeds/__init__.py`,
`monitor/models.py`, `monitor/protocols.py`, `answers/__init__.py`, `answers/models.py`,
`answers/protocols.py`, `applyflow/__init__.py`, `applyflow/preparers/__init__.py`,
`applyflow/models.py`, `applyflow/protocols.py`, `routes/common.py`, `templates/index.html`,
`static/js/app.js`, `static/js/navigation.js`, `static/js/i18n.js`, `static/js/live.js`,
`static/js/socket.js` (only to feed `onServerEvent`), `static/js/applications.js`,
`static/css/main.css`, `static/locales/en.json`, `es.json`, `en/common.json`,
`es/common.json`, `tests/ui_harness.py`, `tests/test_scaffold.py`.

`core/filter.py` gets only the `score_posting` stub from #130, then belongs to #142.

### 10.3 Wave C (one owner per file; "stub" = created by #130)

| Issue | Source files (stubbed) | Tests and other files (created by the owner) |
|---|---|---|
| #135 | `db/watchlist_store.py`, `routes/watchlist.py` | `monitor/starting_watchlist.json` (the plan's starting list), `tests/test_watchlist_store.py`, `tests/test_watchlist_api.py` |
| #136 | `monitor/resolver.py` | `tests/test_resolver.py` |
| #137 | `monitor/feeds/greenhouse.py` | `tests/test_feed_greenhouse.py` |
| #138 | `monitor/feeds/ashby.py` | `tests/test_feed_ashby.py` |
| #139 | `monitor/feeds/lever.py` | `tests/test_feed_lever.py` |
| #140 | `db/postings_store.py`, `routes/postings.py` | `tests/test_postings_store.py`, `tests/test_postings_api.py` |
| #141 | `monitor/poller.py` | `tests/test_poller.py` |
| #142 | `core/filter.py` | `tests/test_filter.py`, `docs/guides/scoring.md` |
| #143 | `static/js/watchlist.js`, `static/css/watchlist.css`, `static/locales/en/watchlist.json`, `es/watchlist.json` | `tests/test_watchlist_ui.py` |
| #144 | `static/js/postings.js`, `static/css/postings.css`, `static/locales/en/postings.json`, `es/postings.json` | `tests/test_postings_ui.py` |
| #145 | `routes/applications.py`, `db/applications_store.py` | `tests/test_app_manual_entry.py` |
| #146 | `monitor/service.py`, `routes/monitor.py`, `static/js/monitor-control.js`, `static/locales/en/monitor.json`, `es/monitor.json` | `tests/test_monitor_service.py`, `docs/guides/background-running.md` |
| #147 | `routes/reports.py`, `static/js/platform-split.js`, `static/locales/en/reports.json`, `es/reports.json` | `tests/test_platform_split.py` |
| #148 | `db/answers_store.py`, `routes/answers.py` | `tests/test_answers_store.py`, `tests/test_answers_api.py` |
| #149 | `answers/importer.py` | `tests/test_answers_importer.py` |
| #150 | `answers/matching.py` | `tests/test_matching.py` |
| #151 | `monitor/feeds/greenhouse_questions.py`, `answers/coverage.py`, `db/coverage_store.py` | `tests/test_greenhouse_questions.py`, `tests/test_coverage.py`, `tests/test_coverage_store.py` |
| #152 | `routes/needs_answer.py`, `static/js/needs-answer.js`, `static/css/needs-answer.css`, `static/locales/en/needs-answer.json`, `es/needs-answer.json` | `tests/test_needs_answer.py` |
| #153 | `static/js/stored-info.js`, `static/css/stored-info.css`, `static/locales/en/stored-info.json`, `es/stored-info.json` | `tests/test_stored_info_ui.py` |
| #154 | `answers/legal.py`, `routes/legal.py`, `static/js/legal-approvals.js`, `static/locales/en/legal.json`, `es/legal.json` | `tests/test_legal_approvals.py` |
| #155 | `answers/resume_file.py` | `tests/test_resume_file.py` |
| #156 | `applyflow/states.py`, `db/queue_store.py` | `tests/test_apply_states.py`, `tests/test_queue_store.py` |
| #157 | `applyflow/browser_session.py` | `tests/test_browser_session.py` |
| #158 | `applyflow/preparers/greenhouse.py` | `tests/test_preparer_greenhouse.py`; deletes `bot/apply/greenhouse.py` (see 10.4) |
| #159 | `applyflow/evidence.py` | `applyflow/confirmation_patterns.json`, `tests/test_evidence.py` |
| #160 | `applyflow/queue_service.py`, `routes/queue.py` | `tests/test_queue_api.py`, `tests/test_queue_service.py` |
| #161 | `static/js/ready-queue.js`, `static/css/ready-queue.css`, `static/locales/en/ready-queue.json`, `es/ready-queue.json` | `tests/test_ready_queue_ui.py` |

Wave F stubs created by #130: `routes/signin.py` (#183), `applyflow/needs_signin.py` (#183),
`static/js/needs-signin.js` (#183), `applyflow/gate.py` (#191, complete "never" version),
`applyflow/session_status.py` (#182), `applyflow/session_report.py` (#188),
`static/js/signin-panel.js`, `static/css/signin-panel.css`, `static/locales/{en,es}/signin.json`
(#165), `static/js/approve-all.js`, `static/locales/{en,es}/approve-all.json` (#194).
Other wave-F files are new and need no stub.

### 10.4 Conflicts between issue texts, resolved here

| Conflict | Resolution |
|---|---|
| #158 deletes the old Greenhouse applier, but `bot/bot.py` and shared test files import it | #158 also makes the smallest edit in `bot/` and `tests/` needed to drop `GreenhouseApplier` references and its mock tests. No other wave-C issue touches those lines. |
| #144 "Mark applied" and #145 hand entry, against "applied requires evidence" | Both use `POST /api/applications`, which records `owner_statement` evidence (#145). #144 adds no endpoint. |
| #156 lists "prepared, ready, submitted by owner" | State `submitted` with `submitted_by` `owner` or `app`; plus `preparing`, `needs_signin`, `dismissed` (section 3). |
| #159 "patterns live in configuration", but `config/settings.py` is shared | `applyflow/confirmation_patterns.json`, owned by #159. |
| #160 and #161 need an orchestrator that no issue listed | `applyflow/queue_service.py` belongs to #160. |
| #151 needs a coverage store that no issue listed | `db/coverage_store.py` belongs to #151. |
| #142 wants the formula "in the guide"; no guide file listed | `docs/guides/scoring.md` belongs to #142. |
| #145 "existing rows survive the migration" and new statuses, but the schema is shared | #130 does the migration, statuses and labels; #145 tests them. |
| #146 "replaces Start/Stop bot", template is shared | #130 hides the old card; #146 renders into `#monitor-control-root`. |
| #146 "stops with the app, including signals" | Already routed: `graceful_shutdown() -> services.stop()`. #146 tests `MonitorService.stop`. |
| #161 shows "Approve all" disabled; #194 enables it | Static button in the template; only #194 binds it. |
| #149 has no route | `POST /api/answers/import` is in `routes/answers.py` (#148), calling `services.importer`. |
| #135 "starting watchlist loads from a file" | `POST /api/watchlist/load-starting`, file owned by #135. |
| #136 resolves synchronously, but routes must not block | The add endpoint stores `resolving`; the resolve worker (§9) calls the resolver. |

## 11. Test isolation (every issue)

- No import-time side effects: no file, database, thread, network or keyring access when a
  module is imported.
- Data directory only via `from config import settings` and `settings.get_data_dir()` at
  call time (not `from config.settings import get_data_dir`), so one patch isolates tests.
- Stores take `db_path`; tests pass `tmp_path / "t.db"` after `Database(path)` creates the
  schema.
- Network: fake `Transport` and `resolve_host` for the guard; fake guard elsewhere. Browser
  tests serve fixture files by Playwright route interception or a local server, with a fake
  guard. Fixtures load with `tests.real_fixtures.load_fixture`.
- Time: `FakeClock`; no real sleeps.

## 12. Cross-cutting (CLAUDE.md section 8)

- **Security**: bearer token on all endpoints; validate types, lengths (names 200, URLs
  2000, answers 10 000 characters) and enums; parameterised SQL only; guard blocks private
  addresses; screenshot paths resolved and checked to be inside the data directory; feed
  and form text is untrusted (stored as text, rendered with `textContent`); open external
  links with `rel="noopener noreferrer"` and only for http(s) URLs; evidence and the
  database stay local; no passwords anywhere.
- **Resilience**: guard timeouts and retries; per-company failure isolation; workers catch
  and log; idempotent upsert and enqueue; restart recovery; graceful stop with timeouts.
- **Logging**: `logging.getLogger(__name__)`; guard decisions under `autoapply.guard`; one
  INFO line per poll (company, result, counts); ids and counts only for answers, legal
  texts and queue items; no silent `except`.
- **Translation**: section 8.1. **Accessibility**: section 8.

## 13. M6: account portals (Workday) (#131)

**Removed by #242**, except monitoring (13.3): the Ashby, Lever and Workday preparers, the Sign-ins
screen, `needs_signin` and session tracking. The app fills hosted Greenhouse forms only.

Requirements: SRS section 13. Builders: #164, #165, #166, #182, #183, #184, #188. Sections 0,
1, 2.1, 3, 11 and 12 apply unchanged. The state machine and the database schema do **not**
change (`account_sessions` already exists).

### 13.1 Decisions

| ADR | Decision | Why / consequence |
|-----|----------|-------------------|
| 032-8 | A Workday tenant is listed only from the `Sitemap:` line its robots.txt gives for the watched site | Permission is per employer. No Workday JSON endpoint and no search page is called. |
| 032-9 | A human check or 401/403 from a tenant ends monitoring (`not_monitored_rules`); the owner uses the careers link and hand entry | Two of three watchlist tenants answered robots.txt with 429 and a check. Never retried around. |
| 032-10 | Sign-in happens in a second tab of the app's `BrowserSession`, same profile. `routes/login.py` is not used | It needs a system Chrome (often absent; BrowserSession falls back to Playwright's Chromium), and a second browser process would lock the profile. |
| 032-11 | Session state is observed, never probed: when the owner presses Sign in and when an application is prepared | No extra traffic. Lifetimes are bounds, not exact. |
| 032-12 | Workday items skip coverage and are never unattended | Questions are only visible inside the signed-in application. |

### 13.2 Files: what exists and who owns it

"Stub" exists on the integration branch and raises `NotImplementedError` (or is an empty
module or catalog). "New" does not exist yet.

| Issue | File | Now |
|---|---|---|
| #164 | `monitor/feeds/workday.py`, `tests/test_feed_workday.py` | new |
| #164 | `db/watchlist_store.py`, `tests/test_watchlist_store.py` (13.3 only) | built |
| #165 | `static/js/signin-panel.js`, `static/css/signin-panel.css`, `static/locales/{en,es}/signin.json` | stub |
| #165 | `tests/test_signin_panel_ui.py` | new |
| #166 | `tests/fixtures/real/workday/**`, the `workday` entries of `tests/fixtures/real/manifest.json` | robots files exist |
| #182 | `applyflow/session_status.py` | stub |
| #182 | `applyflow/browser_session.py`, `tests/test_browser_session.py` (add `run_tab`) | built |
| #182 | `applyflow/session_patterns.json`, `tests/test_session_status.py`, `tests/fixtures/synthetic/workday_session/**` | new |
| #183 | `applyflow/needs_signin.py`, `routes/signin.py`, `static/js/needs-signin.js` | stub |
| #183 | `applyflow/queue_service.py`, `tests/test_queue_service.py` (13.6 only) | built |
| #183 | `tests/test_needs_signin.py` | new |
| #184 | `applyflow/preparers/workday.py`, `tests/test_preparer_workday.py`, `tests/fixtures/synthetic/workday_apply/**` | new |
| #184 | `applyflow/confirmation_patterns.json`, `tests/test_evidence.py` (add the `workday` entry) | built |
| #184 | delete `bot/apply/workday.py` and its mock tests (13.8) | built |
| #188 | `applyflow/session_report.py` | stub |
| #188 | `tests/test_session_report.py` | new |
| #167 | **new** `core/chrome.py`: `def find_system_chrome() -> str \| None` (moved from `bot/browser.py`); change the one import in `applyflow/browser_session.py` | before #182 |

Already wired, edit nothing: `app_services.py` (builds the three services; finds
`monitor.feeds.workday.create_reader(guard)` and `applyflow.preparers.workday.create_preparer()`
by name), `signin_bp`, `templates/index.html` (`#screen-signin`, `#signin-panel-root`,
`#needs-signin-root`, nav tab, CSS link), `navigation.js`, `live.js` (`signin_updated`),
`common.json`.

Order: #167 merges before #182. Everything else is parallel. `tests/test_scaffold.py` asserts
the reader and preparer sets; the lead adds `workday` to them when merging #164 and #184.

### 13.3 Monitoring (#164)

```python
# file: monitor/feeds/workday.py
from __future__ import annotations

from core.request_guard import DisallowedByRules, RequestGuard
from monitor.models import FeedResult, Platform


class TenantRefused(DisallowedByRules):
    """The tenant will not be read. `code` becomes the company's reason_code."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code          # challenge_page | request_failed


class WorkdayReader:
    platform = Platform.WORKDAY

    def __init__(self, guard: RequestGuard) -> None: ...
    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult: ...


def create_reader(guard: RequestGuard) -> WorkdayReader:
    return WorkdayReader(guard)
```

`board_id` is `host/site`, or `host/recruiting/tenant/site` (resolver). `site` is the last
segment; `host` must end in `myworkdayjobs.com` or `myworkdaysite.com`, else `FeedError`.

1. `guard.get("https://{host}/robots.txt")`; read its `Sitemap:` lines.
2. Take the line that is `https`, on `host`, with a path ending `/{site}/siteMap.xml`
   (compare without case). No such line: raise `DisallowedByRules`. A rules file that cannot
   be fetched never gets this far: the guard raises (see Refusals below; a 404 is a
   `RequestFailed`, so a failed poll).
3. `guard.get(that_url, etag=..., last_modified=...)`; 304 gives `FeedResult(not_modified=True)`.
4. Parse with `xml.etree.ElementTree`, ignoring namespaces. Content containing `<!DOCTYPE` or
   `<!ENTITY`, or that does not parse: `FeedFormatError`. A `sitemapindex` is followed one
   level (same host, at most 10 children); any child failing fails the whole fetch.
5. Keep `<loc>` URLs on `host` whose path contains `/{site}/job/`. None kept:
   `FeedFormatError` (never "all postings gone").

| `PostingRecord` field | From the URL `.../{site}/job/[{Place}/]{Slug}_{ReqId}` |
|---|---|
| `posting_id` | text after the last `_` of the last segment; the whole segment if there is no `_`. First URL wins for a repeated id |
| `title` | the slug: `---` becomes ` - `, other `-` become spaces |
| `location` | `Place` with `-` as spaces, else empty |
| `url`, `apply_url` | the `<loc>` |
| `updated_at` | `<lastmod>` as `YYYY-MM-DDTHH:MM:SSZ`, else None |
| `department`, `description_text` | empty |

Refusals: catch `ChallengeBlocked` around steps 1-3 and raise
`TenantRefused(..., "challenge_page")`; `RequestFailed` with status 401 or 403 becomes
`TenantRefused(..., "request_failed")`. `DisallowedByRules` and everything else
(`RulesUnavailable`, other `RequestFailed`) passes through. The existing poller then does the
rest: it sets `not_monitored_rules` with `e.code` for any `DisallowedByRules`, and records a
failed poll otherwise. No poller, resolver or guard change.

`db/watchlist_store.py`: (a) `load_starting_file` stores Workday entries with a board as
`supported`, `needs_sign_in=1`, no reason; (b) `list_resolving()` first turns rows with
`reason_code='workday_from_m6'` and a `careers_url` into `resolving` (clearing the reason), so
companies added before M6 are picked up once.

Fixtures (from #166): `load_fixture("workday", "robots_salesforce")`,
`"sitemap_salesforce"`, and the two captured challenge pages `robots_nvidia`,
`robots_adobe` (serve as status 429 with `cf-mitigated: challenge`). The sitemap test skips if
that fixture is not there yet; edge cases use small inline XML.

### 13.4 Browser tab and session status (#182)

```python
# file: applyflow/browser_session.py (add; run() keeps its signature)
def run_tab(self, name: str, fn: Callable[[Page], T], *, timeout: float = 120.0,
            reopen: bool = True) -> T:
    """As run(), on a second page called `name` in the same context. The tab is
    brought to the front when first opened or reopened. Closing it does not affect
    run()'s page; with reopen=False a closed or never opened tab raises BrowserClosed."""
```

`run()` with `reopen=True` brings its own page to the front if any tab has been opened.

```python
# file: applyflow/session_status.py
@dataclass(frozen=True)
class SessionSpan:
    first_seen_at: str
    last_seen_at: str
    expired_at: str | None = None        # None while the session is believed to live


class SessionStatusService:
    def __init__(self, db_path: Path, browser, watchlist, guard, bus) -> None: ...
    def classify(self, page: Page, platform: str) -> SessionState: ...   # read only
    def list_all(self) -> list[SessionStatus]:     # companies with needs_sign_in
    def get(self, company_id: int) -> SessionStatus:        # NotFound; no row: NO_SESSION
    def history(self, company_id: int) -> list[SessionSpan]:     # NotFound; oldest first
    def record(self, company_id: int, state: SessionState) -> SessionStatus: ...
    def open_sign_in(self, company_id: int) -> None:
        """NotFound; DisallowedByRules if the company is not_monitored_rules;
        BrowserError after shutdown. Otherwise start a thread and return at once."""
```

`classify`, from `applyflow/session_patterns.json`
(`{"workday": {"verified": false, "signed_out_selectors": [css], "signed_in_selectors": [css]}}`):
any visible signed-out selector gives `NO_SESSION`; else any visible signed-in selector gives
`SIGNED_IN`; else `UNKNOWN`. Starting guesses, unverified: signed out
`input[type=password]`, `[data-automation-id="signInSubmitButton"]`,
`[data-automation-id="createAccountSubmitButton"]`, `[data-automation-id="signInLink"]`;
signed in `[data-automation-id="utilityButtonSignOut"]`,
`[data-automation-id="navigationItem-Candidate Home"]`.

`record(state)` updates `account_sessions` (`history_json` is the list of spans):

| Observed | Effect | Stored state |
|---|---|---|
| `SIGNED_IN` | open a span if none is open; set its `last_seen_at` | `signed_in` |
| `NO_SESSION` or `EXPIRED` | close the open span, set `expired_at` | `expired` if any span exists, else `no_session` |
| `UNKNOWN` | only `checked_at` | unchanged |

Every call sets `checked_at` and publishes `signin_updated`.

Sign-in thread (one at a time; a newer call ends the older): URL is `company.careers_url` or
`https://{board_id}`; `guard.require`, `guard.wait_turn`, `browser.run_tab("signin", goto)`;
then every 2 s `run_tab("signin", classify, reopen=False)`, for at most 15 minutes. Each call uses
`timeout=200`, because the queue may be preparing on the same browser thread. Only a
page whose host equals the URL's host is classified (single sign-on pages on other hosts are
left alone). `SIGNED_IN`: record and stop. `NO_SESSION` seen for 10 s without break: record
once, keep watching. Tab closed: stop, record nothing. `GuardError` or `BrowserError`: publish
`signin_updated` with `error: e.code` and stop. The thread only navigates once and reads: no
click, no key press. A human check on that page is the owner's to deal with.

### 13.5 API, events, objects (#183 serves all of `routes/signin.py`)

```text
GET  /api/signin?limit&offset                              200
     {"items": [{"company_id": 3, "name": "Example", "platform": "workday",
                 "status": "no_session|signed_in|expired|unknown",
                 "first_seen_at": null, "expired_at": null, "checked_at": null,
                 "available": true, "careers_url": "https://...", "reason": null}],
      "total": 1}
     available = company status is not not_monitored_rules; reason = translated
     common.reason.<reason_code> or null.
POST /api/signin/<company_id>/open                         202 {"success": true}
     404 not_found; 409 disallowed_by_rules | browser_unavailable
POST /api/signin/<company_id>/resume                       200 {"resumed": 2}
     404 not_found
GET  /api/signin/waiting?limit&offset                      200 {"items": [QueueItem], "total": 2}
     QueueItem as in 6.1 (reuse routes.queue's serialiser).
GET  /api/signin/report                                    200
     {"items": [{"company_id": 3, "name": "Example", "current_state": "expired",
                 "lifetimes_hours": [47.5], "min_lifetimes_hours": [24.0]}]}
```

Event `signin_updated`: `{"company_id": int, "status": "<state>", "error"?: "<error code>"}`.
`status` is the stored state; `error` (a `common.errors` key) only when a sign-in attempt
failed. Changes to waiting items are announced with the existing `queue_updated`
(`{"id": null, "state": "prepared"|"needs_signin", "reason_code": ...}`).

### 13.6 Needs sign-in and the queue (#183)

```python
# file: applyflow/needs_signin.py
class NeedsSignin:
    def __init__(self, store, sessions, bus) -> None:
        """Subscribes: signin_updated with status 'signed_in' -> resume(company_id)."""
    def waiting(self) -> list[QueueItem]: ...            # state needs_signin, oldest first
    def resume(self, company_id: int) -> int:
        """needs_signin -> prepared for that company; returns how many. Database only."""
    def signin_required(self, item: QueueItem) -> int:
        """sessions.record(NO_SESSION), then move the company's other prepared items to
        needs_signin (reason sign_in_required). Returns how many it moved."""
    def signed_in(self, item: QueueItem) -> None:        # sessions.record(SIGNED_IN)
```

Both do nothing for an item without `company_id`. A sessions error is logged, not raised.

Preparers may declare two class attributes, read with `getattr`:
`needs_coverage: bool = True` and `uses_account: bool = False`. Changes to `queue_service.py`:

- `refresh()`: the `complete` coverage test is skipped when `needs_coverage` is False; the
  closed/dismissed/applied sweep covers `needs_signin` as well as `prepared` items.
- `SIGN_IN_REQUIRED`: as now to `needs_signin`; then `needs_signin.signin_required(item)` if
  `uses_account`; then, with `auto_advance` and no approved items pending, `_advance()`.
- `READY` or `INCOMPLETE` from a `uses_account` preparer: `needs_signin.signed_in(item)`.

`open` of a `needs_signin` item stays `invalid_transition`. `/api/queue/<id>/retry` and
`/dismiss` already accept it.

`static/js/needs-signin.js` (root `#needs-signin-root`, hidden when empty;
`subscribe('queue', ['queue_updated', 'signin_updated'], load)`): items grouped by company;
per company "Sign in" (`open`) and "I have signed in" (`resume`); per item "Dismiss".
Announce changes in `#screen-queue-status`. It styles with `main.css` classes and uses these
keys, which **#165 writes** (en / es):

| Key | en | es |
|---|---|---|
| `signin.waiting.title` | Waiting for sign-in | Esperando inicio de sesión |
| `signin.waiting.sign_in` | Sign in | Iniciar sesión |
| `signin.waiting.resume` | I have signed in | Ya inicié sesión |
| `signin.waiting.dismiss` | Dismiss | Descartar |
| `signin.waiting.announce` | {count} applications are waiting for sign-in. | {count} solicitudes esperan inicio de sesión. |

### 13.7 Sign-in panel (#165) and report (#188)

`static/js/signin-panel.js` (root `#signin-panel-root`; `subscribe('signin',
['signin_updated', 'watchlist_updated'], load)`, so it also polls every 10 s): one row per
`GET /api/signin` item: name, translated status, last checked, and either a "Sign in" button
(`available`) or `reason` plus a careers link (`rel="noopener noreferrer"`, http(s) only).
An event with `error` shows `common.errors.<error>`. A fixed note says the owner signs in
themselves and the app never sees the password, and that accounts are created by hand.
Empty state links to the companies screen. `#screen-signin-status` announces status changes.

```python
# file: applyflow/session_report.py
class SessionReport:
    def __init__(self, sessions, watchlist) -> None: ...
    def report(self) -> list[dict]:
        """One per watched company with needs_sign_in, by name: company_id, name,
        current_state (sessions.get), lifetimes_hours (expired_at - first_seen_at) and
        min_lifetimes_hours (last_seen_at - first_seen_at), ended spans only, 2 decimals."""
```

#188 uses only `watchlist.list_all()`, `sessions.get()` and `sessions.history()`; test with a
fake whose spans have the three `SessionSpan` attributes.

### 13.8 Workday preparer (#184)

```python
# file: applyflow/preparers/workday.py
class WorkdayPreparer:
    platform = "workday"
    needs_coverage = False
    uses_account = True

    def form_urls(self, item: QueueItem) -> list[str]:      # [item.apply_url] if http(s)
    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult: ...


def create_preparer() -> WorkdayPreparer: ...
```

Flow: `goto`; `request.is_allowed(page.url)`; human check; "Apply", then "Apply Manually";
for each wizard step fill, read back, advance. `request.questions` is None.

| Situation | Outcome |
|---|---|
| password field, sign-in or create-account page, at any point | `SIGN_IN_REQUIRED` |
| visible human check | `HUMAN_CHECK`, page untouched |
| review step reached, nothing required missing | `READY` |
| inside the wizard: required field unfilled, unknown button, unknown layout, step limit (12) or 150 s used | `INCOMPLETE` (the owner finishes) |
| wizard never reached (no Apply button, unrecognised page, navigation error) | `FAILED`, `prepare_failed` |
| redirect or frame refused by rules | `FAILED`, `disallowed_by_rules` |

`READY` and `INCOMPLETE` are returned **only** once inside the signed-in wizard (13.6 relies
on it). `submit_selector` is always None; `steps` counts steps visited; `reason_detail` holds
no values.

Safety rules, each with a test:

1. The only clicks: the Apply and Apply Manually controls, form controls (options,
   checkboxes, radios, file input), and the next-step button **only if** its normalised
   visible text is exactly `next`, `save and continue` or `continue`. The same element is
   Workday's Submit button on the review step, so the label is checked immediately before
   every click and the review step is never advanced. No `press("Enter")`, no
   `form.submit()`.
2. Never touch a password field, a sign-in control or a create-account control.
3. Never overwrite a non-empty value or attach a second resume.
4. Questions go through `request.resolve`; legal texts through `request.is_approved` with the
   exact text; no default or guessed values. Unanswered required questions are returned in
   `unfilled_required` (field_name, label, type, options).

`confirmation_patterns.json`, `workday` entry: `"verified": false`;
`form_selectors`: `[data-automation-id="bottom-navigation-next-button"]`,
`[data-automation-id="applyFlowPage"]`, `input[type="password"]`;
`error_selectors`: **empty** (a step's validation message while the owner is still working
must not mark the application failed); `confirm_url`: empty; `confirm_text`:
`^\s*thank you for applying\b`, `^\s*your application has been submitted\b` (anchored: a
candidate's home page lists past applications). Without this entry every Workday item would
become `unknown` after 30 s. If nothing matches after submitting, the item becomes `unknown`
and the owner marks it applied (`owner_statement`).

Old applier: delete `bot/apply/workday.py`, its registration in `bot/bot.py` if #167 has not
already removed the file, the Workday classes in `tests/test_appliers_coverage.py` and
`tests/test_appliers_workday_ashby.py`, and its path in `tests/test_quick_wins.py`. #177
edits the same test files for Ashby; the lead merges one after the other.

### 13.9 Fixtures (#166) and how signed-in behaviour is tested

#166 captures with plain GET, within each tenant's rules (README): `sitemap_salesforce`
(`.xml`, trimmed by whole entries under 200 KB) and `job_salesforce` (one public posting
page; expect a script shell). NVIDIA and Adobe are **not** retried: their saved challenge
pages are the evidence.

Signed-in pages can only come from the owner, by hand: DevTools, copy the outer HTML of
`<html>` (or "Save page as, complete"), scripts and styles removed, **all personal data,
tokens, employer and tenant names replaced**. Fixed names, each optional:
`page_signed_out`, `page_signed_in`, `page_my_information`, `page_my_experience`,
`page_questions`, `page_disclosures`, `page_self_identify`, `page_review`,
`page_confirmation`. Manifest: `url` on `https://tenant.wd0.myworkdayjobs.com/`, `robots`
`{"url": ".../robots.txt", "http_status": 0, "result": "owner-saved, not requested"}`.
#166 documents these steps in the manifest notes and README is left unchanged.

| Level | What | Proves |
|---|---|---|
| Synthetic pages (`tests/fixtures/synthetic/`), real browser | wizard steps, review page with a Submit-labelled next button, password page, check page | the safety rules and control flow only. Not evidence of real Workday |
| Owner-saved pages (tests `pytest.skip` when absent) | classify, fill, confirmation patterns | recognition of those saved pages |
| Owner's first real use (M6 exit check) | the whole flow | everything else |

**Unverified until first real use**: every Workday selector and label above; the sitemap URL
shape (until `sitemap_salesforce` is saved) and whether it lists all open postings; whether
sessions survive an app restart (session cookies may end with the browser); single sign-on
tenants; non-English tenants (the preparer stops at the first button); the confirmation text.
Until then #182 "correct on saved real pages" and #184 "fills each step on saved real pages"
are **not met**, and the PRs must say so.
