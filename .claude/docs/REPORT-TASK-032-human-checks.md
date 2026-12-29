# TASK-032 M5.1: human checks on the watched application forms

Issue #181. Measured 2026-12-28 with `applyflow/human_check.py`. Input for the decision in #187.

## Result

**No watched form was found without a human check: 0 of 5 measured.** Counting an unmeasured
form as having one, as the detector does, the share is 0 of 9 feed-platform companies (0%),
below the 10% rule.

**Recommendation for #187: skip unattended submit.** Close M5.3 and M5.4 as not planned.

| Company | Platform | Page loaded | Result |
|---|---|---|---|
| Anthropic | Greenhouse | `job-boards.greenhouse.io/anthropic/jobs/5505736008` | Form served. reCAPTCHA (Turnstile key also present) |
| Figma | Greenhouse | `job-boards.greenhouse.io/figma/jobs/6238015004` | Form served. reCAPTCHA (Turnstile key also present) |
| Stripe | Greenhouse | `job-boards.greenhouse.io/stripe/jobs/8419657` | **Not measured**: 302 to `stripe.com/jobs/search` |
| Databricks | Greenhouse | `job-boards.greenhouse.io/databricks/jobs/8584144002` | **Not measured**: 302 to `databricks.com/company/careers/open-positions/job` |
| Coinbase | Greenhouse | `job-boards.greenhouse.io/coinbase/jobs/8173991` | **Not measured**: 302 to `www.coinbase.com/careers/positions/8173991` |
| OpenAI | Ashby | `jobs.ashbyhq.com/openai/8fb1615c-34bf-47c4-a1d1-b7b2f836bbd3/application` | reCAPTCHA |
| Notion | Ashby | `jobs.ashbyhq.com/notion/939da8ac-3f55-4e23-8b13-ed4867a8f4e0/application` | reCAPTCHA |
| Linear | Ashby | `jobs.ashbyhq.com/linear/d3bc1ced-3ce4-4086-a050-555055dbb1ff/application` | reCAPTCHA |
| Palantir | Lever | none | Not loaded. Unattended submit already no-go (hCaptcha, Lever spike) |
| NVIDIA | Workday | none | Not loaded. Never submitted unattended |
| Adobe | Workday | none | Not loaded. Never submitted unattended |

What the pages showed:

- Greenhouse: the page loads `recaptcha/enterprise.js` and configures an invisible reCAPTCHA
  key. It also carries a Turnstile site key, with `use_cloudflare_turnstile` set to `false`.
- Ashby: the page configures a reCAPTCHA site key and styles the reCAPTCHA badge.
- No page showed a visible challenge; none was looked for by running scripts.

## Against the 10% rule

| Reading | Without a check | Share |
|---|---|---|
| Measured forms only | 0 of 5 | 0% |
| All feed-platform companies, unmeasured counted as having one | 0 of 9 | 0% |
| Platforms where unattended submit is not ruled out (Greenhouse), measured | 0 of 2 | 0% |

Ashby and Lever are no-go for unattended submit, so only Greenhouse could ever contribute.
The three redirecting companies are unknown, not proven to have a check: if all three had
none, the share would be 3 of 9. That is unlikely to help. Their forms are on company sites,
which were not loaded, and the app has no evidence it may or can fill them.

The expectation that other hosted Greenhouse boards also carry reCAPTCHA is an inference from
two companies (and the saved fixture) sharing one front end, not a measurement.

Revisit only if a later run of the detector finds hosted forms that answer "none".

## Finding for the Greenhouse preparer

Only 2 of the 5 watched Greenhouse companies serve the form on `job-boards.greenhouse.io`.
The other 3 redirect to their own site. `form_urls` offers the hosted address first and
robots rules allow it, so `apply_url` is not tried. The preparer then lands on the company
site, where (from the code, not observed here):

- the company site's own robots rules apply to the final address;
- a form in a Greenhouse `/embed/` frame is refused (`disallowed_by_rules`), because that
  path is disallowed;
- submit detection and fill support on the company's markup are unverified.

This needs its own follow-up before Greenhouse preparation can be said to work for these three.

## Method

- One public application page per company, plain GET through `core.request_guard.RequestGuard`
  (User-Agent `job-feed-probe/0.1`, robots rules checked first). No browser, no script run, no
  cookie, no form interaction.
- Every request sent, robots files included, was at least 5.5 s after the one before.
- 14 requests sent: 4 robots files, 2 public job feeds (to pick a Coinbase and an OpenAI
  posting; other posting ids came from the saved fixtures) and 8 application pages.
- A wrapper around the guard's transport allowed only `job-boards.greenhouse.io`,
  `boards-api.greenhouse.io`, `jobs.ashbyhq.com` and `api.ashbyhq.com`, so no redirect to a
  company site was followed (not even its robots file). It would also have stopped a host at a
  401, 403, 429 or challenge answer. No host gave one, apart from `api.ashbyhq.com/robots.txt`
  answering 401, which the guard treats as no rules (as recorded for the saved fixture).

## Limits

- One posting per company, one day. A company can set checks differently per posting or change
  them at any time.
- Server HTML only. A check added by a script at run time would be missed here, which could
  only make a form look free of one; no measured form did. Ashby's form itself is drawn by
  script.
- "A check is present" means the page loads or configures it. Whether a given visitor is ever
  shown a challenge was not tested, and must not be: that would need submitting.
- The sample is the starting watchlist, not the user's own list of companies.

## The detector

`detect_human_check(page)` reads frame addresses, markup and three window names, and changes
nothing. It returns a name (`challenge`, `recaptcha`, `hcaptcha`, `turnstile`, `arkose`,
`datadome`, `perimeterx`, `geetest`, `friendlycaptcha`), `unknown`, or `None`. `None` needs
every frame read, an application form present and no sign of a check. Saved real pages with a
check are detected (Greenhouse, Ashby, Workday challenge). No saved real page is free of one,
so the `None` answer is tested only on a real page with its scripts removed.
