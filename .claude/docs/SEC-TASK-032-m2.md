# Security and Privacy Review: TASK-032 M2 (Stored information)

Issue #172, part of #118.
Scope: storage and handling of profile fields, standing answers, essays and
legal approvals.

## Verdict: PASS after the fix below, for the parts that are built

The "needs answer" endpoints are still a placeholder that answers 501, so they
were **not reviewed**. Review them when they land.

## Fixed in this review

| ID | Severity | Finding | Fix | Proof |
|----|----------|---------|-----|-------|
| M2-1 | Medium | After "delete all", answer and question texts were still readable in the database files. | New connections overwrite deleted data, and "delete all" empties the write-ahead log. | `test_delete_all_answers_leaves_nothing_in_the_database_files` |

## Checked, no finding

- Answers stay in the local database. The only component that sends data out,
  the request guard, has no path from the answer store. The core flow calls no
  model.
- Log lines in the store, importer, matcher, legal approvals and answer routes
  carry ids, counts and error types. Database and route errors are re-raised or
  logged without their message. Events carry no values.
- The importer skips anything that names a password, secret or token.
- Eligibility and legal questions are never filled from a near match. A legal
  choice counts only for the company it was answered for, and an approval is tied
  to the company and the exact text.
- Export returns all stored answers and legal approvals. Delete all needs an
  explicit confirmation and removes both.
- The stored-information and approval screens render texts as text nodes.

## Open, low

| ID | Finding |
|----|---------|
| M2-L1 | "Delete all" does not clear the profile and screening answers in the configuration file, from which an import can restore them, nor evidence files or queue notes. The screen should say so. |
| M2-L2 | An invalid configuration file is logged with the validation error, which can quote the offending value. |
| M2-L3 | Database files, the configuration and evidence are not encrypted and rely on the operating system account. |
