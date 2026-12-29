# Security Review: TASK-032 M6 (Account portals: Workday)

Issue #189, part of #118.
Scope: sign-in and session tracking, the waiting list, the second browser tab,
the Workday feed reader and the Workday preparer.

## Verdict: PASS after the fix in `SEC-TASK-032-m4.md` (M4-1)

M4-1 applies to Workday too. No signed-in Workday page has ever been saved: the
preparer and the sign-in patterns are unverified, and the tests use synthetic
pages. Low findings stay open and have not been filed as issues yet.

## No credentials are stored by the application

Verified by reading the code and by the existing tests:

- The database has no column for a user name or password of a portal. The
  sign-in table holds a state and times. The old credential table is purged.
- The application never types on a sign-in or account page. The Workday preparer
  leaves out password fields and stops as soon as sign-in controls show
  (`test_preparer_workday.py`, the sign-in and create-account tests).
- The session service counts whether a few elements are visible, on the portal's
  own host only. It reads no value, text, markup or picture, and logs and events
  carry company ids, states and error types.
- A Workday page with a password field is never taken as a confirmation, so it is never
  saved as a screenshot.

What the application does keep is the browser profile in its data folder, with
the employers' session cookies. See M6-L2.

## Checked, no finding

- The next-step button, which is also Submit, is clicked only when its visible
  text is exactly one of the next-step labels and the step is recognised as one
  before the review step. The check and the click are one script. An unknown,
  translated, loading or changed page stops the run.
- Filling stays on the watched tenant's host and site path, checked before every
  step and field.
- The sitemap reader refuses document types and entity declarations, reads only
  the sitemap the site's own robots.txt names, on the same host, and stops
  monitoring on a human check or a 401/403. Every request goes through the guard.
- Human checks are reported and never touched.

## Open, low

| ID | Finding |
|----|---------|
| M6-L1 | A confirmation counts from any application address of the same employer's site. If the owner applies to another posting of that employer in the same window, the watched item is the one marked applied. |
| M6-L2 | The application does not turn off the browser's own password manager in its profile. Whether the window offers to save a password was not checked. If the owner accepts, the browser stores it in the profile, not the application. The profile and its cookies rely on the operating system account. |
| M6-L3 | The sitemap size limit is the general one (32 MB a file, up to 10 files), far above what a sitemap needs. |
