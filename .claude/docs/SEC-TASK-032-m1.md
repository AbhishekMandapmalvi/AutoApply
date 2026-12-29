# Security Review: TASK-032 M1 (Monitor)

Issue #169, part of #118.
Scope: every outbound call path, watchlist URL validation, the new endpoints and
the screens that show feed text.

## Verdict: PASS

No high or medium finding is specific to M1. The application-wide findings that
affect these endpoints are fixed; see `SEC-TASK-032-m0.md`.

## Outbound calls

All feed, question and resolver requests go through `core/request_guard.py`.
`tests/test_outbound_calls.py` reads the source of `answers/`, `applyflow/`,
`core/`, `db/`, `monitor/` and `routes/` and fails on any other HTTP, socket or
model client, on browser-side request APIs and on shell-outs. Its allow list has
three entries: the guard, the frozen model-provider module, and the resolver's
use of `socket.inet_aton`, which the test limits to that one function.

The check is static. It does not see a client reached through a dependency or a
module name built at run time.

## Careers address input

- Private and loopback literals are refused, including integer and hexadecimal
  spellings.
- The typed address is never fetched. Only the published job feeds are, with a
  board name limited to letters, digits, `_`, `.` and `-`.
- A public name that resolves to a private address is refused by the guard at
  connection time.
- Proof: `test_a_careers_address_is_never_requested`, `test_resolver.py`,
  `test_request_guard.py`.

## Endpoints

Watchlist, postings, monitor and report endpoints need the token, share the
application rate limits, check the types of their input and use parameterised
SQL. Column names built into statements come from constants.

## Feed text

Posting titles, locations, company names and addresses are untrusted. The M1
screens build them as text nodes and accept only `http` and `https` links.
Descriptions are converted to plain text before storage. The application CSV
export prefixes cells that a spreadsheet would read as formulas.

The older resume library did not escape quotes in attributes, so a company name
could add an event handler (medium, **fixed**: the shared escaping helper now
escapes quotes; `test_a_company_name_cannot_add_attributes_to_the_resume_library`).

## Open, low

| ID | Finding |
|----|---------|
| M1-L1 | A response with status 200 that is a human check and lacks the `cf-mitigated` header is not recognised as one. It then fails as an unreadable feed, with no bypass, but the host is not blocked for the day. |
