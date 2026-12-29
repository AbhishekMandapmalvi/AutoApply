# Real fixtures

Saved responses from real, public endpoints. Tests that read a job feed, a bot
rule file or an application page use these, never hand-written mock pages.

## Layout

```
tests/fixtures/real/
  manifest.json          one entry per fixture, including ones not captured
  <platform>/<name>.<ext>
```

Load one with the helper in `tests/real_fixtures.py`:

```python
from tests.real_fixtures import load_fixture

feed = load_fixture("greenhouse", "jobs_figma")  # .json is parsed
rules = load_fixture("lever", "robots_api")      # anything else is text
```

## Manifest entry

| Field | Meaning |
|---|---|
| `platform`, `name` | Lookup key, unique together |
| `status` | `captured` or `not captured: rules` |
| `file` | Path below this folder, or `null` when not captured |
| `url` | Exact source URL |
| `captured` | Date of the capture, or of the rule check if not captured |
| `http_status` | Status of the saved response, or `null` if never requested |
| `robots` | `url`, `http_status` and `result` of the bot-rule check |
| `notes` | What was trimmed or removed, and anything surprising |

## Capturing within each site's rules

1. Fetch the host's `robots.txt` first, and request only paths it allows for a
   generic crawler. Record the outcome in `robots`.
2. If the rules disallow the path, do not request it. Add an entry with status
   `not captured: rules`. Saving the `robots.txt` itself is always fine.
3. A missing `robots.txt` (404) restricts nothing. When the answer is 401 or 403,
   RFC 9309 also treats the rules as unavailable; record that status so the
   request guard can decide what it does with such a host.
4. At most one request per second, with the User-Agent `job-feed-probe/0.1`.
   No cookies, no login, no browser automation.
5. Nothing may solve, defeat or hide from a human-verification check. If a page
   shows one, stop and record it. Never submit an application form.

## Stripping and trimming

- Capture only public job data. Never save a page or response that holds an
  applicant's data, and never capture while signed in.
- Remove third-party API keys, tokens, CSRF values and session identifiers,
  replacing each value with `REDACTED`. Remove names, email addresses and phone
  numbers of real people (for example recruiter contacts in a description).
- Trim long feeds by dropping whole postings. Keep the structure, field names and
  the postings that remain exactly as the server sent them.
- Keep every file under 200 KB.
- Describe each change in `notes`.

`tests/test_real_fixtures_manifest.py` checks the manifest against the files.
