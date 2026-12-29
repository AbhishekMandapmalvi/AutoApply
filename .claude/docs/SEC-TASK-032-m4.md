# Security Review: TASK-032 M4 (Ashby and Lever)

Issue #186, part of #118. Reviewed on the integrated code of wave F.
Scope: the Ashby and Lever preparers and their shared helpers, confirmation and
evidence, questions read from a page, and the screens and endpoints that joined
since the M0 to M3 reviews.

## Verdict: PASS after the fix below

Neither preparer has been run against a real form. The tests use pages written
for them, so this review says what the code can do, not that real forms are read
correctly. Low findings stay open and have not been filed as issues yet.

## Fixed in this review

| ID | Severity | Finding | Fix | Proof |
|----|----------|---------|-----|-------|
| M4-1 | Medium | A posting's description page shows no application form. If its wording had a line such as "Thank you for applying", going back to read it marked the application as applied, with a screenshot as proof, although nothing had been sent. The same held for Workday. | On Ashby, Lever and Workday the wording counts only on an address of the application flow, not on a description page. | `test_security_review.py::test_the_text_of_a_posting_page_does_not_mark_it_applied` |

## Checked, no finding

- Neither preparer clicks a button, presses Enter or reports a submit control, so
  nothing can submit. Lever's location box takes only a suggestion that is not a
  link or a button; Ashby clicks a combobox option only if it cannot submit.
- Both fill only after the address is checked to be this company's and this
  posting's page. Ashby reads only the employer's form container.
- Legal texts are filled only after approval of the exact text, and a question
  about an unnamed place is filled only once its label says which place.
- Human checks are detected and reported. Nothing solves, clicks or hides from
  one, and the browser runs with its default automation flags.
- Per-field errors are logged with their type only, so a typed value does not
  reach the log.
- Posting titles, questions and addresses are shown as text nodes or escaped, and
  links are limited to `http` and `https`.
- "Show in folder" passes the saved resume's path to a fixed program without a
  shell. The page opened in the owner's browser comes from the database and must
  be an `http` or `https` address.
- A restart moves a filled or submitted application to "unknown", and reopening
  it asks the owner first. Nothing is submitted by the application at any point.
- The outbound-call checks (`test_outbound_calls.py`) pass.

## Open, low

| ID | Finding |
|----|---------|
| M4-L1 | A submission the owner makes while the form is still being filled, followed by a crash, is not noticed: the item returns to "prepared" and reopens without a warning. |
| M4-L2 | A field's name on the page decides which profile value a new answer is stored as. A form that names an unrelated question `phone` or `location` can get the owner's answer saved as that profile value, if none is stored yet. |
| M4-L3 | A page label that itself contains the "(job location: ...)" marker is taken as naming the place, so the answer stored for that exact wording is filled. |
| M4-L4 | The number and length of questions read from a page are not limited. |
| M4-L5 | The address is checked once before filling; a page that navigates during filling is not noticed (as M3-L2). |
| M4-L6 | The page opened in the owner's browser may be any web address the feed gives, including one on the local network. It opens only on the owner's click. |
| M4-L7 | `/api/login/open` is no longer used by the dashboard. It still opens any `http` or `https` address, outside the request guard, on the profile that holds the employer sign-ins. It needs the API token. |
