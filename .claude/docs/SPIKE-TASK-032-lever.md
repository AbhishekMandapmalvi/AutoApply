# SPIKE: Lever rules, terms and application form (TASK-032 M4.5, #163)

Date of every check below: **2026-12-28**. Feeds #179. **This is not legal advice.** It records
what was read and one engineering reading of it.

## 1. Question and decision

Question: may the finished app (ordinary software on the applicant's computer, no model
involved) open one Lever posting in the applicant's own visible browser and fill fields,
with the applicant clicking Submit?

| Capability | Decision |
|---|---|
| Monitoring (public feed on `api.lever.co`) | **Go** |
| Assisted filling on `jobs.lever.co`, applicant clicks Submit | **Go, with the limits in section 4** |
| Unattended submit | **No-go** |

Nothing read forbids assisted filling. Nothing read permits it in words either: the terms found
do not address applicants at all. The "go" rests on that silence and on the narrow design.

## 2. How this was checked

- The research was done by an AI agent. `jobs.lever.co/robots.txt` disallows AI crawlers by
  name, so **no posting or application page on `jobs.lever.co` was fetched**. Its robots file was
  read from the saved copy (`tests/fixtures/real/lever/robots_jobs.txt`, captured the same day).
- One stray request went to a nonexistent path on `jobs.eu.lever.co` (Lever's EU posting host)
  and returned 404. No page content was received.
- Pages on `www.lever.co`, `www.employinc.com`, `status.lever.co`, `raw.githubusercontent.com`
  and `www.rfc-editor.org` were read through `core.request_guard.RequestGuard`.
- `hire.lever.co` (developer documentation) was refused by the guard (robots rules unavailable)
  and was not read. `help.lever.co` allows crawlers but its articles answered 401 or rendered no
  text. Where this document uses either, it is from a web-search summary and is marked
  **(summary)**: treat it as unconfirmed.

## 3. Facts

### 3.1 robots.txt

`jobs.lever.co`, saved copy:

- First `User-agent: *` group: `Content-Signal: search=yes,ai-train=no,use=reference`, `Allow: /`.
- `Disallow: /` for named crawlers, among them `ClaudeBot`, `anthropic-ai`, `Claude-Web`,
  `GPTBot`, `CCBot`, `Google-Extended`, `meta-externalagent`, `cohere-ai`.
- A second `User-agent: *` group at the end: `Allow: /`, `Crawl-delay: 1`.
- The file's preamble defines a `no` signal as "you may not collect content for the
  corresponding use" and says restrictions are express reservations of rights under Article 4 of
  EU Directive 2019/790.

`api.lever.co` (saved copy): `User-agent: *`, `Allow: /`, `Crawl-delay: 1`.

[RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.txt): the protocol is for service owners to
control access "by automatic clients known as crawlers"; "These rules are not a form of access
authorization."

### 3.2 Terms

[Lever Terms of Service](https://www.lever.co/legal/terms-of-service), "Last updated August 25,
2023":

- "These Terms of Service govern a customer's acquisition and use of Lever, Inc. ... software
  and/or services. By mutually executing an Order Form with Lever that references these Terms of
  Service or by using the Lever website, a customer agrees to these Terms of Service and the
  applicable Order Form"
- "Lever's direct competitors are prohibited from accessing the software and/or services
  provided by Lever, except with Lever's prior express written consent. In addition, the software
  and services may not be accessed for the exclusive purpose of monitoring performance, or
  functionality, or for any other benchmarking or competitive purposes."
- §1.2 begins "Customer will not, and will not permit any third party to: reverse engineer, ..."

[Employ Terms of Service](https://www.employinc.com/terms-of-service) (Employ is Lever's owner),
"last updated February 19, 2025":

- "These Terms of Service govern a customer's acquisition and use of Employ, Inc. ... software
  and/or services."
- Its competitor and benchmarking clause matches Lever's.
- The page footer reads "By accessing and using this page, you agree to Terms and Conditions."
  The footer's "Terms of Use" link leads to this same customer agreement.

Also read, with nothing about automated access or job applicants:
[SMS Text, Chatbot, and Acceptable Use Policy Addendum](https://www.lever.co/agreements/text-addendum)
(April 24, 2023; about text messaging),
[Developer Sandbox Terms](https://www.employinc.com/developer-sandbox-terms),
[general](https://www.employinc.com/privacy-notice-general) and
[services](https://www.employinc.com/privacy-notice-services) privacy notices.
[Lever's legal centre](https://www.lever.co/legal) lists its documents "for Lever customers and
partners"; none is addressed to applicants.

### 3.3 Lever's public developer documentation

[Postings API README](https://github.com/lever/postings-api/blob/master/README.md):

- "All published job postings are also automatically viewable via your Lever-hosted job site"
- "Note that all job postings in the `published` state are publicly viewable. These jobs may be
  scraped by third parties."
- "directing candidates to Lever's hosted application form is considered a best practice."
- Submitting through the API needs a key that "a Super Admin of your account can generate", so
  an applicant's app cannot use it.
- The API does not "Expose custom questions built into your job postings."

### 3.4 Human checks

- [Lever status feed](https://status.lever.co/history.atom), incident of December 8, 2026:
  applicants on some Lever-hosted career sites got an error "even after completing the captcha
  verification"; the cause was "our third-party captcha verification provider (hCaptcha)" raising
  "suspicious scores for some traffic". So hCaptcha checks submissions and scores visitors.
- **(summary)** The help article
  [Configuring your Lever application form](https://help.lever.co/hc/en-us/articles/20087243347741-Configuring-your-Lever-application-form)
  indicates that a visitor judged suspicious must solve hCaptcha before the Current Location
  list works.

## 4. Reading and limits

This section is interpretation.

- The named disallow rules and `ai-train=no` address AI and training crawlers. The app is not
  one: no model reads the page, it opens one posting the applicant chose, when the applicant
  asks, and does not collect pages. The guard checks as `job-feed-probe`, which falls under `*`:
  allowed, one request per second.
- The terms bind Lever's customers. The website clause also speaks of "a customer". No applicant
  term against automation was found. A court or Lever could read the website wording more widely.
- The competitor clause matters only if the publisher of this app were a Lever competitor. An
  applicant's form filler is not an applicant tracking system.
- hCaptcha shows that Lever does not want submissions made by software. That decides unattended
  submit.

Limits for assisted filling. If one cannot be met, apply by hand through the posting link.

1. Only on the applicant's action, one posting at a time, in a visible browser. Never headless.
2. The only `jobs.lever.co` traffic is that browser's visit to the chosen form. No background
   fetching, crawling or harvesting of pages or form definitions.
3. The guard checks the URL and keeps at least 1 s between navigations.
4. The applicant clicks Submit. The preparer never clicks it, presses Enter in the form or calls
   a submit method.
5. Nothing solves, defeats, clicks or hides from hCaptcha: no solving service, stealth plugin,
   fingerprint or User-Agent change. A visible check means stop and hand over (`human_check`).
6. No text from a `jobs.lever.co` page is sent to a model or used for training.
7. Legal, consent and self-identification fields are filled only from the applicant's own
   approved answers, otherwise left empty.
8. If Lever's rules or terms change to disallow this, or a page shows terms that do, Lever goes
   back to monitor-only.

Unattended submit: **no-go**. The Lever preparer must never be eligible. #181 should exclude
`lever` by platform rather than rely on detecting a widget that may be invisible. #179 should
also return `submit_selector=None`.

## 5. Application form, for #179

### 5.1 What public sources say

URL: the feed gives `applyUrl`, the posting URL plus `/apply`
(`https://jobs.lever.co/{board}/{posting_id}/apply`), as seen in the saved Palantir feed.

The README says the POST API "is modeled off our hosted jobs form. Required fields and url
fields can be customized per account."

| Field on the form | Kind | Required | Name in the POST API (not proven to be the HTML name) |
|---|---|---|---|
| Resume | file | per employer | `resume` |
| Full name | text | yes | `name` |
| Email | email | yes | `email` |
| Phone | text | per employer | `phone` |
| Current company | text | per employer | `org` |
| Links (LinkedIn, GitHub, portfolio, other) | text, one per link the employer set | per employer | `urls[<label>]` |
| Additional information | paragraph | per employer | `comments` |
| Marketing and data-storage consent | checkbox | per employer | `consent[marketing]`, `consent[store]` |

**(summary)** from the help article:

- Current location is a suggestion list, not free text, and may be pre-filled from the resume.
- Link labels get "URL" appended. A pronouns field is optional.
- Custom question types: single-line text, paragraph, dropdown, multiple choice, checkboxes,
  university picker, file upload. Any can be required.
- Developer documentation also mentions optional equal-opportunity (self-identification) questions.

Lever's authenticated API lists a posting's form questions
(`/v1/postings/:posting/apply`) **(summary)**. It needs the employer's access, so the app cannot
use it: questions are known only once the page is open.

### 5.2 How to build and test without a fetched page

- Find fields by their visible label and control type first; use `name` attributes only as a
  fallback. Anything unrecognised is left empty and reported in `unfilled_required` or
  `discovered`. Never guess.
- `form_urls`: `item.apply_url` (ending in `/apply`); add nothing on `jobs.eu.lever.co`, which
  the resolver does not support.
- Upload the resume first, wait, then fill, and re-read values: the page may overwrite them.
- Location: type, pick a suggestion that matches exactly, else leave it for the applicant.
- Detect an hCaptcha widget or challenge and report it. A widget that merely loads is not a
  reason to stop filling; a challenge or a blocked control is.
- Tests can use a hand-written local page built from the table above, run in a real browser. It
  proves the filling logic only. The issue's ground rules say mock pages are **not evidence**.

#179's criterion "fills every field type found on saved real pages" **cannot be met yet**: there
are no saved real pages and an AI agent must not fetch one. A person needs to open a few Lever
application forms in their own browser, save them (complete page), remove personal data, and add
them as fixtures. Until then Lever filling should be described as unverified.

## 6. Unverified

- The HTML of any posting or application page: field names, ids, labels, `data-` attributes,
  custom-question markup, form count and layout.
- Whether posting pages link to further terms or notices (Lever's or the employer's) that bear
  on automated filling. **A person should look once before release.**
- Whether a Playwright-driven browser is challenged or refused by hCaptcha, and whether an
  applicant's own click then succeeds. If it fails, the applicant must apply in their normal
  browser.
- The post-submit confirmation page and error messages (confirmation detection for Lever).
- The help article and developer documentation items marked **(summary)**.
- The EU instance.

## 7. Watchlist

Palantir (`lever`, board `palantir`) is added to `monitor/starting_watchlist.json`. Its feed
answered 200 with postings on 2026-12-28 (`tests/fixtures/real/lever/jobs_palantir.json`).
