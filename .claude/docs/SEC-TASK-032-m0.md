# Security Review: TASK-032 M0 (Groundwork)

Issue #132, part of #118. Reviewed on the integrated code of waves A to C.
Scope: origin handling, API and socket authentication, the outbound request
path, the credential purge, removal of automation hiding, dependencies.

## Verdict: PASS after the fixes below

Low findings stay open. They have not been filed as issues yet.

## Fixed in this review

| ID | Severity | Finding | Fix | Proof |
|----|----------|---------|-----|-------|
| M0-1 | High | `/` returns the API token and any `Host` header was accepted, so a website whose name is re-pointed at 127.0.0.1 (DNS rebinding) could read it and call every endpoint. | Only the host names `localhost` and `127.0.0.1` are served. | `test_security_review.py::test_a_foreign_host_name_gets_nothing` |
| M0-2 | Medium | The socket checks `Origin` only when one is sent, and asked for no token. A client without the header received the bot status, which can hold the text of the application under review, and every later event. | The connection needs the API token. | `test_socket_origin.py::test_no_status_without_the_token` |
| M0-3 | Medium | After the credential purge, user names and password hashes changed or deleted by earlier versions were still readable in the database file. | The file is rewritten once after the purge. | `test_security_review.py::test_purge_leaves_no_remnant_of_earlier_credentials` |
| M0-4 | Medium | The dashboard, which holds the token, loaded two scripts from a CDN without an integrity hash. | Both are pinned by SHA-512. | `test_security_review.py::test_third_party_scripts_are_pinned_by_hash` |

## Checked, no finding

- Every `/api/` route except `/api/health` answers 401 without the token
  (`test_every_api_route_needs_the_token`). Authentication is by header, so a
  cross-site form post cannot act.
- The server binds 127.0.0.1 in both start paths.
- The request guard: every redirect hop is checked against the rules, the
  connection goes to the address that was just verified, non-public addresses
  are refused, and a human check blocks the host without a retry.
- No direct HTTP client use outside the guard (`test_outbound_calls.py`).
  The one exception is the frozen model-provider module `core/ai_engine.py`.
- No automation-hiding flags or scripts anywhere in the tree.
- Credential purge on a copy of an old-format database: no rows, no keyring
  entry and no remnant in the file.

## Open, low

| ID | Finding |
|----|---------|
| M0-L1 | Any program that can reach the loopback port can read the token from `/`, including another account on a shared computer. Changing this means changing how the desktop shell and headless mode hand the token to the page. |
| M0-L2 | `AUTOAPPLY_DEV` set to any value, even `0`, turns off authentication, the socket token and rate limits. |
| M0-L3 | There is no `Content-Security-Policy` header. |
| M0-L4 | An authenticated configuration update can point the default resume at any PDF or DOCX file, which the delete action then removes. |
| M0-L5 | The legacy login route opens the system browser on two retired platforms' sites, outside the guard. It acts only on the owner's click. |

## Dependency scan (`pip-audit` 2.10.1, installed environment)

- `pillow 13.0.0`: CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), a crash in `ImageMath`.
  The application does not use `ImageMath`. No fixed version was listed, so the
  strict scan in CI is expected to fail until the pin can move or the advisory
  is ignored explicitly.
- `pip 24.2`: several advisories. It is a build tool and is not shipped. Upgrade
  it on build machines.
- No advisory for any other package. No package was changed by this review.
