# Security Review: TASK-032 M3 (Greenhouse end to end)

Issue #175, part of #118.
Scope: what is typed where, confirmation and evidence, human checks.

## Verdict: PASS after the fixes below, for the parts that are built

Sign-in tracking and the needs-sign-in queue are placeholders, and the submit
gate refuses everything, so none of them was reviewed. The owner presses Submit.
Confirmation patterns are still marked unverified against a real confirmation
page.

## Fixed in this review

| ID | Severity | Finding | Fix | Proof |
|----|----------|---------|-----|-------|
| M3-1 | Medium | Stored answers and the resume were typed into any page or frame that had a matching form, for example after a redirect to an unrelated site. | The form must be on the job board's page for this company and job, or on the host of the posting's apply address. | `test_a_form_that_is_not_the_employers_is_left_empty` |
| M3-2 | Medium | Any page with a "thank you for applying" line, opened in the same window, marked the application as applied and was saved as its screenshot. | A confirmation counts only from the same pages. Otherwise the outcome becomes unknown and the owner records it. | `test_thanks_on_another_page_is_not_proof` |

## Checked, no finding

- No code clicks Submit or a button, presses Enter, or touches a human check.
  Widgets are skipped when the form is read, and a blocking check stops filling.
- The browser runs with the default automation flags.
- "Applied" needs evidence, enforced by database triggers. A statement by the
  owner is recorded as such.
- Screenshots are served only for the matching queue item and only from inside
  the data directory. Evidence holds the confirmation text, its address and a
  picture of the confirmation page.
- Events and log lines carry ids, states and field names, not values.

## Open, low

| ID | Finding |
|----|---------|
| M3-L1 | Redirect hops and page resources are loaded by the browser before the rules are checked. Only the final page and the form frame are checked, and then nothing is filled. |
| M3-L2 | The form's address is checked once before filling. A script that navigates that frame during filling is not noticed. |
| M3-L3 | An employer whose form lives on a host other than its apply address is refused and must be applied to by hand. |
| M3-L4 | A stored job description from the earlier flow is served as HTML without a sandbox policy. It needs the token, so the dashboard's plain link does not open it at all. |
| M3-L5 | The page's validation message is kept with the queue item and may repeat a typed value. It is not logged or returned by the API. |
