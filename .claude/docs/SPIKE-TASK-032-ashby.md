# SPIKE: Ashby rules and source of form questions (TASK-032-M4.1, #162)

Checked 2026-12-28. **This is not legal advice.** "Fact" below means text or markup that was
read; "Reading" means our interpretation of it.

## 1. Verdict

| Activity | Verdict |
|---|---|
| (a) Monitoring through the public job-board feed | **Go** |
| (b) Filling a form in the owner's local, visible browser; the owner clicks Submit | **Go, with the limits in section 4** |
| (c) Unattended submit | **No-go** |
| Question list before preparation, without a browser | **Not possible** |
| Question list from the page rendered during preparation, no extra request by us | **Possible in principle; control markup not yet verified** (section 5) |

## 2. How this was checked

Every live read went through `core.request_guard.RequestGuard` (robots rules, pacing,
User-Agent `job-feed-probe/0.1`). Nothing was submitted or signed in to, no script was run
and no `/api/` path was requested. Two application pages were requested: one posting of
Ashby's embed demo board (HTTP 404, not retried) and one posting from the saved
`jobs_notion` fixture (HTTP 200). No new fixture was saved: that page adds nothing to
`tests/fixtures/real/ashby/application_page_linear.html`.

## 3. Rules and terms

### 3.1 Robots rules (fact)

- <https://jobs.ashbyhq.com/robots.txt>: `User-Agent: *`, `Disallow: /meeting/`,
  `Disallow: /b/`, `Disallow: /api/`. Posting and application pages are not disallowed.
- <https://api.ashbyhq.com/robots.txt>: HTTP 401, so no rules are available (RFC 9309;
  SAD 2.1 treats this as allowed).
- <https://www.ashbyhq.com/robots.txt>: `Allow: /`.

### 3.2 Terms of Service (fact)

<https://www.ashbyhq.com/resources/terms>, "Last updated September 29, 2025".

> These Terms of Service constitute an agreement (this "Agreement") by and between Ashby,
> Inc., a Delaware corporation ("Ashby") and the corporation, LLC, partnership, sole
> proprietorship, or other business entity entering into this Agreement ("Customer").

Section 1.10: "“User” means any individual who uses the Service on Customer’s behalf or
through Customer’s account or passwords."

Section 5.1 (Acceptable Use): "Customer shall not: [...] (e) use the Service in connection
with any fraudulent, illegal, deceptive, or harmful activity, including but not limited to
impersonation, unauthorized access, or dissemination of false or misleading information;
(f) attempt to circumvent or disable any security or other technological features of the
Service; or (g) use the Service in any manner that could interfere with, disrupt, negatively
affect, or inhibit other users from fully enjoying the Service, or that could damage,
disable, overburden, or impair the functioning of the Service."

Also checked: the Terms and Policies index
(<https://www.ashbyhq.com/resources/terms-and-policies>), Privacy Policy (updated
2025-09-24; says Ashby processes applicant data as processor on behalf of the employer),
Product Specific Terms (updated 2026-12-08) and Vulnerability Disclosure (2021-12-02;
applies to security research).

**Reading.** The Terms bind the employer ("Customer") and its Users. An applicant filling in
their own application is neither. We found no term addressed to applicants, and none in the
documents above that mentions form filling or autofill by an applicant. That is absence of
a rule, not permission. 5.1 (e) and (f) still describe conduct the app must avoid: false
information and getting round protections. An employer may have its own terms or notices on
a posting; those were not reviewed.

### 3.3 Spam, bot and fraud measures (fact)

- <https://docs.ashbyhq.com/job-board-application-spam-protection> (updated 2026-07-13):
  "Ashby's application spam protection verifies submitted job application forms and
  attempts to detect whether a real candidate is submitting the form or if it might be a
  bot." Employers choose the level; at rejecting levels "Candidates might experience
  problems submitting their applications".
- <https://docs.ashbyhq.com/candidate-fraud-detection-overview-and-admin-settings>:
  optional fraud detection analyses "Device", "IP address", "Email address" and "Phone
  number" of submitted applications.
- <https://docs.ashbyhq.com/application-limits>: employers can automatically block
  excessive applications.
- Both saved and fetched application pages carry `recaptchaUniversalPublicSiteKey` and
  `.grecaptcha-badge` styling, so reCAPTCHA is loaded by the page.

Third-party report, not verified by us:
<https://github.com/career-ops-hq/career-ops/issues/4269> (2026-09-17) says that in a
visible Playwright Chromium window Ashby answered "Your application submission was flagged
as possible spam" even when a person clicked Submit, while the same data sent from an
ordinary browser was accepted.

## 4. Decisions

### (a) Monitoring: go

`GET https://api.ashbyhq.com/posting-api/job-board/{board}` is Ashby's documented public
Job Postings API (<https://developers.ashbyhq.com/docs/public-job-posting-api>). Keep the
guard's pacing and the existing reader (`monitor/feeds/ashby.py`).

### (b) Fill, owner clicks Submit: go with limits

1. Never click Submit, never press Enter in the form, one application at a time, only on
   the owner's action.
2. Never touch reCAPTCHA. A visible challenge ends preparation (`human_check`).
3. No stealth: do not mask `navigator.webdriver`, add anti-detection launch arguments or
   change the User-Agent to get past spam protection. The linked report suggests this;
   AutoApply must not do it.
4. The submission may be rejected as possible spam. Show the owner a fallback: open the
   posting in their normal browser and copy the answers there. A rejection is never
   recorded as applied.
5. Do not use the "Autofill from resume" box. The organisation data carries
   `showAutofillApplicationsBox`.
6. Attaching a file may send it to Ashby before Submit (expected, not observed; Ashby's
   submit API uses a separate upload step). Attach only for an item the owner asked to
   prepare.
7. Fill only the owner's true stored answers; consent and legal boxes only when approved.

**Reading on `/api/`.** A rendered page calls paths under `/api/` itself (per the issue
brief; not observed here). We treat those as the ordinary loading of a page the owner is
viewing, not as AutoApply crawling `/api/` (SAD 2.1 checks top-level navigations). The app
itself must never request, replay or intercept-and-reuse those calls. The owner can
overrule this reading; then only manual applying remains.

### (c) Unattended submit: no-go

Ashby states that its protection exists to tell a real candidate from a bot (3.3). An
unattended submit is what it is built to stop, and passing it would need evasion. For
Ashby, `PrepareResult.human_check` should always name the check (for example
`recaptcha`), so the gate of SAD 5.6 cannot allow an automatic submit.

## 5. Question lists and DOM structure (for #177 and #178)

### 5.1 What the server sends (fact)

The HTML has an empty `<div id="root">` and `window.__appData`, with top-level keys
`organization`, `posting`, `jobBoard`, `routerPrefix`, `recaptchaUniversalPublicSiteKey`
and a few more. There is **no form, input or field definition** in it (checked on both
pages). The public feed has no questions either. `jobPosting.info`, which returns a form
definition, needs the employer's API key (`jobsRead`). So a guard-only
`QuestionReader.fetch(board_id, posting_id)` cannot be built.

### 5.2 Reading the rendered page

The form is built into the DOM by the page's own scripts, so reading the DOM during
preparation adds no request. Do not call the internal API, and do not capture its
responses.

Consequences for #178: provide a pure "DOM to `Question`" function used by the preparer
(`PrepareResult.discovered` / `unfilled_required`). Do not ship a
`create_question_reader` that fetches. Coverage before preparation stays `unknown`, which
`answers/coverage.py` already does when no reader exists. Today nothing stores
`discovered`, so showing Ashby questions in coverage afterwards needs a change outside both
issues.

### 5.3 Documented class hooks (fact)

From Ashby's own embed example,
<https://www.ashbyhq.com/job_board_example_css/application-form-only.css> (linked from
<https://www.ashbyhq.com/job-board-embed-examples/application-form-only>):

| Selector | Ashby's description |
|---|---|
| `.ashby-application-form-container` | the application form |
| `.ashby-application-form-section-container` | a section; all questions are inside sections |
| `.ashby-application-form-section-header-title`, `-description` | optional section heading |
| `.ashby-application-form-field-entry` | label and input of one question |
| `.ashby-application-form-question-title` | question label |
| `.ashby-application-form-question-description` | optional description |
| `.ashby-survey-form-container` | surveys (for example EEOC) attached to the form |
| `.ashby-application-form-submit-button` | Submit; never click |
| `.ashby-application-form-success-container` | success message |
| `.ashby-application-form-failure-container` | failure message |

Use these, not the hashed CSS-module class names.

### 5.4 Documented field types and paths (fact, API level)

<https://developers.ashbyhq.com/docs/creating-a-custom-careers-page> lists the types
`String`, `Email`, `Phone`, `File`, `LongText`, `Date`, `Number`, `Boolean`,
`ValueSelect`, `MultiValueSelect`, `Score` and `SocialLink`, and the system paths
`_systemfield_name`, `_systemfield_email`, `_systemfield_resume`.

Suggested mapping: `String`/`Email`/`Phone`/`SocialLink` to `TEXT`; `LongText` to
`LONG_TEXT`; `File`, `Date`, `Number`, `Boolean` to their namesakes; `ValueSelect` to
`SINGLE_SELECT`; `MultiValueSelect` to `MULTI_SELECT`; `Score` and anything unrecognised to
`UNSUPPORTED`.

### 5.5 Not verified: needs a rendered page

Unofficial projects report `id="_systemfield_resume"` on the real resume input, an earlier
file input belonging to the autofill box, and a `data-field-path` attribute (for example
<https://github.com/silentashish/huntgry/pull/66>,
<https://github.com/Ameyashan/crew2.0/pull/147>). Treat these as hints.

Unknown: markup of each control type, option lists, yes/no controls, the location
type-ahead, the required marker, and the success and failure texts.

**Open step before #177 and #178 can meet "saved real form":** the owner opens one or more
Ashby application pages in their normal browser, saves the **rendered** DOM without typing
anything, and it is added under `tests/fixtures/real/ashby/` (scripts, keys and tokens
stripped) with a manifest entry whose notes say it was saved by hand. Pick postings that
together cover the types in 5.4. Until then, control-level selectors are guesses.

### 5.6 Other notes for #177

- `form_urls`: the feed's `applyUrl` (`jobs.ashbyhq.com/{board}/{id}/application`).
- `organization.theme.applicationSubmittedSuccessMessage` in `__appData` is the
  employer's own confirmation text.
- `applyflow/confirmation_patterns.json` has no `ashby` entry; confirmation detection
  needs one (not owned by #177's file list).

## 7. Update, 2026-12-30 (#258)

- **Markup now read (fact).** Ashby's public page script was run offline: the page and script
  files were served locally, `/api/` was answered by a stand-in with made-up questions, and
  everything else was refused. No live form was opened and no `/api/` request was made. This replaces
  the guesses of 5.5. The script itself is not in this repository.
- Each question is `[data-field-path]`; the required mark is a `_required_` class with a `*` in
  `::after`. Yes/no is two `button[data-option]` with `aria-pressed`. Lists of more than 8 choices
  and places are `role="combobox"` with a popup of `role="option"`. There is no `<form>` element.
- **Each entry is saved with Ashby as it is made**, and a file is uploaded when it is attached.
- Success replaces the form with `.ashby-application-form-success-container` at the same address; the
  text is the employer's choice, so the container counts, not the wording. Refusals appear in
  `-failure-container` or `-blocked-application-container`. For a low reCAPTCHA score the page suggests,
  among other things, pausing browser extensions.
- **Framing (fact).** Application pages send `X-Frame-Options: DENY` and `frame-ancestors *`. Browsers
  follow `frame-ancestors` where both are present (CSP Level 2), so any site may show the page. No
  header is changed or removed.
- Section 4 still applies: the helper works in the owner's browser on the owner's action and never submits.
- **Unproven:** a real submission through the helper.
