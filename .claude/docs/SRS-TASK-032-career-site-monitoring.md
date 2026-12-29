# SRS-TASK-032: Career-Site Monitoring and One-Click Apply (M0-M3, M6)

**Stories**: `PRD-TASK-032-career-site-monitoring.md` · **Design**: `SAD-TASK-032-career-site-monitoring.md`
M6 (account portals) is section 13; M4 and M5 requirements are written by their own issues.
Section 12 lists the few constraints M0-M3 must already respect.

Ids are `FR-032-nnn` and `NFR-032-nn`. Criteria are Given / When / Then.

## 1. Request guard and groundwork (US-001, US-002, US-003)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-001 | No request is made before a bot-rule check. Every outbound HTTP request and every top-level browser navigation of the core flow passes the request guard. | Given a host whose robots.txt disallows a path, when that URL is requested, then no request for it is sent and a refusal is logged. Given a redirect, when it points to a disallowed path, then it is not followed. |
| FR-032-002 | A missing robots.txt (4xx, including 401 and 403) allows; an unreachable one (5xx, network error, timeout, 429) refuses (RFC 9309). A human-check response (`Cf-Mitigated: challenge` or a challenge page) refuses on any request, with a typed result, and is never retried or worked around. | Given robots.txt returns 404 or 401, then the request proceeds. Given it returns 503 or times out, then the request is refused and logged. Given a challenge, then exactly one request was made and the host stays refused. |
| FR-032-003 | Requests to one host are at least max(1 s, crawl delay) apart. | Given crawl delay 5 and a fake clock, when two requests are made, then the second starts at least 5 s after the first. |
| FR-032-004 | The client identifies itself with a fixed generic User-Agent carrying no personal data. | Every request carries `job-feed-probe/0.1`. |
| FR-032-005 | 400, 401, 403, 404 fail at once; 429, 5xx and network errors retry with backoff, at most 3 attempts; a human check is never retried. Every call has a timeout and a size limit. | Given 403, one attempt. Given 503 twice then 200, three attempts and success. |
| FR-032-006 | Non-http(s) URLs and private, loopback or link-local addresses are refused. | `http://127.0.0.1/`, `file:///x` raise before any connection. |
| FR-032-007 | No portal password is stored or typed, and no account is created automatically. Old credentials are purged. | Given a database with stored portal credentials, when the app starts, then rows and keyring entries are gone. No API or screen accepts a portal password. |
| FR-032-008 | The browser keeps its default automation flags; no human-imitation typing or pauses. | The launch arguments contain no flag that hides automation. |
| FR-032-009 | Every screen that shows changing data works without the socket. | Given the socket is blocked, when data changes, then the screen shows it within one poll interval. |

## 2. Watchlist and resolution (US-004, US-009)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-010 | Companies can be created, listed, edited, removed; duplicates (name, or platform and board) are rejected. | Adding the same company twice returns `duplicate_company`. |
| FR-032-011 | The platform and board id are detected for Greenhouse, Ashby, Lever. Workday is marked needs sign-in, not yet supported; others not yet supported, with a reason. | Each saved-fixture company resolves to the expected platform and board. |
| FR-032-012 | A starting watchlist loads from a file, skipping entries already present. | Loading twice adds nothing the second time. |
| FR-032-013 | Unattended submit is a per-company switch, off by default. | A new company has it off. |
| FR-032-014 | A report counts watched companies by platform, support and sign-in need. | On a seeded list the counts match. |

## 3. Monitoring and postings (US-005, US-006, US-008)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-020 | Each supported, enabled company is polled `polls_per_day` times (default 4) with jitter; overdue companies are polled on start. | With a fake clock, polls are spaced by the interval; after simulated downtime one catch-up poll runs. |
| FR-032-021 | One company's failure does not stop the others; a failed poll changes no posting. | Given reader A raises, then B is still polled and A's postings are unchanged. |
| FR-032-022 | Postings are keyed by platform, board, posting id; upsert is idempotent; states are new, seen, closed. | Applying the same feed twice creates no duplicate. |
| FR-032-023 | A posting closes only after being absent from 2 consecutive successful polls, and reopens if it returns. | Absent once: open. Absent twice: closed. |
| FR-032-024 | An empty, unknown, malformed or truncated feed is reported as an error and logged, never read as "all postings gone". | An unknown board yields `board_not_found` and closes nothing. |
| FR-032-025 | Monitoring starts and stops with the app (including SIGINT, SIGTERM), can be paused and resumed, and reports last and next poll per company. Pause survives restart. | Given paused, when the app restarts, then nothing is polled. |

## 4. Scoring (US-006)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-030 | Postings are scored 0-100 from configured criteria only; unconfigured or unknown criteria are left out of the denominator. | With no include-keywords, a full title and location match scores 100. |
| FR-032-031 | Excluded keywords and blacklisted companies score 0. Scoring does not check for earlier applications. | An excluded keyword gives 0 with a reason. |

## 5. Tracker (US-007, US-016, US-017)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-040 | A hand-made application can be recorded from a posting or free-form. | It appears in the applications list with source `manual`. |
| FR-032-041 | Statuses distinguish applied, failed, unknown. Failed and unknown do not block a new attempt. Existing rows survive migration. | Given a failed record, when the same posting is applied again, then a second row is created. |
| FR-032-042 | 'Applied' is recorded only with confirmation evidence: a captured confirmation (text and screenshot), or the owner's explicit statement, stored as its own evidence kind and shown as such. The app never infers it. | Writing `applied` to the queue without an evidence row fails at the database. Marking applied by hand creates an `owner_statement` record. Exit checks S1 count only `confirmation`. |

## 6. Stored information and matching (US-010 to US-012, US-014)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-050 | One store holds profile fields, standing answers (text, choice, multi-choice, yes/no, number, date) and essays, each with a category: general, eligibility, legal, demographic. It can be exported and deleted. | Invalid category or type is rejected. Delete-all leaves no answers. |
| FR-032-051 | Existing profile and screening answers import once; repeating changes nothing; passwords are never imported; a report lists imported and skipped. | Second run imports 0. |
| FR-032-052 | A question fills automatically only on an exact field mapping or an exact or normalised question match. A near match is offered once for confirmation. The result records confidence and reason and is deterministic. | Same input twice gives the same result. A rejected near match is not offered again. |
| FR-032-053 | Eligibility and legal questions are never guessed: no near matching, no derived or default value. | Given a near-identical eligibility question, then the result is `needs_answer`. |
| FR-032-054 | A choice answer must map to one offered option exactly (after normalisation); otherwise it needs an answer. | A value not among the options is not filled. |
| FR-032-055 | For each Greenhouse posting that passes the filter, every required question is answered from the store or listed under "Needs your answer"; none is dropped, including unsupported field types. | Coverage totals equal the number of required questions. |
| FR-032-056 | A question shared by several postings is listed once; answering it updates all of them. | One entry with `posting_count` n. |
| FR-032-057 | One resume file (PDF or DOCX, at most 5 MB) is used for every application; a missing or invalid file gives a clear translated error. | With none set, opening an application returns `resume_not_set`. |

## 7. Legal texts (US-013)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-060 | Each distinct legal text per employer (by hash) is approved once; a changed text needs a new approval; approvals can be listed and withdrawn. Nothing is accepted on a form without an approval for that exact text. | Editing one character creates a new pending entry. After withdrawal the box is left unchecked. |

## 8. Preparation, queue, evidence (US-015 to US-017)

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-070 | A visible browser on the app's own profile is reused, shut down cleanly and recovered after it or its page is closed. | Closing the window and opening the next application works. |
| FR-032-071 | The preparer fills text, long text, single-select, multi-select, checkbox and file fields, never clicks Submit, and reports each required field it could not fill. | On a saved real page no submit click occurs. |
| FR-032-072 | A human check is never solved, bypassed or hidden from; if it prevents filling, the preparer stops and reports it. | The item shows reason `human_check`. |
| FR-032-073 | Application states and transitions follow the SAD state machine; other transitions are rejected. | `prepared` to `applied` raises. |
| FR-032-074 | After the owner submits, a confirmation saves screenshot, text, URL and time; a validation error records failed with the message; anything else records unknown. | No-signal page yields `unknown`. |
| FR-032-075 | The ready queue lists applications, opens the next, records outcomes, retries, releases and dismisses, by keyboard, with live and polled updates. | The whole flow works without a mouse. |
| FR-032-076 | After a restart no item is left mid-flight: preparing returns to prepared; ready and submitted become unknown, because the owner may already have clicked Submit. | Seeded states are recovered on start. |

## 9. Non-functional

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| NFR-032-01 | Zero model calls in find, prepare and submit. | Static import test over `monitor/`, `answers/`, `applyflow/`. |
| NFR-032-02 | All new endpoints require the API token, validate input, and are rate limited. Errors carry no stack traces. | Request without token returns 401. |
| NFR-032-03 | Answer values, resume content and legal answers never appear in logs, socket events or fixtures. | Log capture test. |
| NFR-032-04 | All user-visible strings are translated (en, es). | Locale parity test per area file. |
| NFR-032-05 | New screens are keyboard operable, labelled, with visible focus, live regions and reduced-motion support. | Frontend tests. |
| NFR-032-06 | SQLite in WAL mode with busy timeout; shared stores are thread safe. | 10 threads x 1000 iterations for postings and queue stores. |
| NFR-032-07 | Route handlers do no network or browser work; long work runs on background threads. | Watchlist add and open-next return at once. |
| NFR-032-08 | New modules have no import-time side effects and resolve the data directory through `config.settings.get_data_dir()` at call time. | Importing them with a patched data directory creates no file. |
| NFR-032-09 | Coverage at least 90% line, 85% branch on new code. | CI report. |

## 10. Ambiguities and resolutions

| Question | Resolution |
|----------|------------|
| "Mark applied" (M1) against "applied only with evidence" | The owner's explicit statement is evidence of kind `owner_statement`, always distinguishable from a captured `confirmation` (FR-032-042). |
| "Prepared" and "ready" | `prepared`: answers complete, waiting in the queue. `ready`: form open, filled, stopped at Submit. |
| Posting states new/seen/closed against dismiss and applied | Feed lifecycle is `state`; the owner's choice is a separate `decision`. |
| "Consecutive successful polls" | Two. A not-modified response counts as a successful poll with the same content. |
| Is 429 on robots.txt "4xx, allow"? | No: treated as unreachable (refuse), the cautious reading. |
| Lever returns an empty list | Reported as `board_not_found` (issue #139); nothing is closed. |
| Required field of an unsupported type | A gap; the owner fills it by hand after opening. |
| Retrying an `unknown` application may submit twice | The screen asks for confirmation before retrying `unknown`. |

## 11. Traceability seeds

| Story | Requirements |
|-------|--------------|
| US-001 | FR-032-009 |
| US-002 | FR-032-001 to 006, 008 |
| US-003 | FR-032-007 |
| US-004 | FR-032-010 to 013 |
| US-005 | FR-032-020 to 024 |
| US-006 | FR-032-022, 030, 031 |
| US-007 | FR-032-040 to 042 |
| US-008 | FR-032-025 |
| US-009 | FR-032-014 |
| US-010 | FR-032-050 |
| US-011 | FR-032-051 |
| US-012 | FR-032-052 to 056 |
| US-013 | FR-032-060 |
| US-014 | FR-032-057 |
| US-015 | FR-032-070 to 072, 075 |
| US-016 | FR-032-042, 073, 074 |
| US-017 | FR-032-041, 075, 076 |
| US-018 to US-020 | Written in the M4/M5 issues |
| US-021 | FR-032-102 to 108, 113, 114 |
| US-022 | FR-032-109 to 112 |
| US-023 | FR-032-100, 101 |

## 12. Constraints M0-M3 already respect for M4-M6

- Feed readers, question readers and preparers are interchangeable per platform.
- A posting may carry only an id, URL and title (sitemap sources).
- A preparer may discover questions on the page, span several steps, and report that sign-in is needed.
- No stored passwords and no automatic account creation, on every platform.
- Unattended submit needs all four: no human check, every required answer from the store, legal text approved, company opted in; 'applied' still needs a captured confirmation.

## 13. Account portals: Workday (M6; US-021, US-022, US-023)

Design: SAD section 13. An "account portal" is an employer that needs the owner to have an
account and be signed in to apply (`needs_sign_in`).

| ID | Requirement | Acceptance criteria |
|----|-------------|---------------------|
| FR-032-100 | Each Workday employer is monitored only from a sitemap that its own robots.txt names for that site, and only where those rules allow it. | Given rules that list `/{site}/siteMap.xml`, then postings are read from it through the guard. Given no such line, or a disallow, then no sitemap request is sent and the company is `not_monitored_rules`. |
| FR-032-101 | A tenant that refuses (human check on any request, or 401/403) is marked not monitored, is not polled again, and is left to the owner by a link to its careers page. A 5xx, timeout, plain 429 or network error is a failed poll, retried at the next interval. | Given a challenge on robots.txt, then exactly one request is made, the status is `not_monitored_rules` with reason `challenge_page`, and the company row and sign-in panel show the careers link. Given a 503, the status stays `supported`. |
| FR-032-102 | No portal password is stored, read or typed by the app. | No code reads the value of, fills, focuses or clicks a password field; no table, file, log or API field holds one. A page with a password field is reported as sign-in needed. |
| FR-032-103 | No account is created by the app. | No code clicks a create-account link or button; a create-account page is reported as sign-in needed. |
| FR-032-104 | A session is created only by the owner signing in, in the app's visible browser. The app reuses that browser profile and no other. | "Sign in" opens the employer's careers page in the app's browser. It works without a system Chrome. The app clicks and types nothing on it. |
| FR-032-105 | Each account-portal employer shows one of: no session, signed in, expired, or unknown. "Signed in" needs a positive marker on the employer's own host; doubt is never "signed in". | A sign-in page gives no session (expired if a session was seen before). An unrecognised page changes nothing. |
| FR-032-106 | Opening or watching a sign-in does not disturb an application that is open in the queue. | Given a `ready` item, when Sign in is used, then its page is unchanged. |
| FR-032-107 | The status updates on screen after the owner signs in, without a reload, and also without the socket. | The panel shows `signed_in` within 10 s of the marker appearing. |
| FR-032-108 | For each employer the app records when a session was first seen, last seen working, and found expired, and reports the observed lifetimes. The app does not visit a portal just to measure. | On seeded data the report gives, per ended session, a lower bound (last seen) and an upper bound (found expired). |
| FR-032-109 | An application that needs sign-in moves to a "needs sign-in" list, with the same employer's other waiting applications, and the queue continues with the rest. | Given items for employers A and B, when A needs sign-in, then A's items are `needs_signin`, B's opens (with auto-advance), and A is not navigated again. |
| FR-032-110 | After sign-in the waiting applications return to the queue as the same items. The owner can also return them by hand when the app does not notice the sign-in. | Ids are unchanged, state `prepared`. |
| FR-032-111 | Matching Workday postings enter the queue without a coverage result, because their questions are only visible inside the application. | A matching Workday posting becomes `prepared`; a Greenhouse posting still needs `complete`. |
| FR-032-112 | The needs-sign-in list and sign-in panel are translated (en, es), keyboard operable and labelled, with a live region. | Frontend tests. |
| FR-032-113 | The preparer fills each step from stored information inside the signed-in session and never submits. It moves on only with a button whose visible label is on an allow list; anything else stops it for the owner. Values the portal already holds are kept. | No click on any control labelled Submit, on any page. Given a button with an unknown label, then it is not clicked and the item is `ready` with reason `incomplete`. |
| FR-032-114 | The preparer stops at a human check or a sign-in page and leaves the page untouched. Workday applications are never submitted unattended. | Outcomes `human_check` and `sign_in_required`; `submit_selector` is always none. |

### 13.1 Verification limits

We cannot capture signed-in Workday pages, create an account, or (for two of three watchlist
employers) read the rules at all. Tests of signed-in behaviour use hand-written pages
(`tests/fixtures/synthetic/`): they prove the safety rules (FR-032-102, 103, 113, 114), **not**
that real pages are recognised or filled. FR-032-105, 113 and the confirmation detection stay
**unverified** until the owner saves real pages (SAD 13.9) or uses them for the first time.

