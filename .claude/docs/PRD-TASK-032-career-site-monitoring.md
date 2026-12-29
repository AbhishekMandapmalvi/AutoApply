# PRD-TASK-032: Career-Site Monitoring and One-Click Apply

**Status**: Approved for build (M0-M3); M4-M6 are conditional on their own gates
**Plan**: [PLAN-TASK-032-career-site-monitoring.md](PLAN-TASK-032-career-site-monitoring.md)
**Requirements**: `SRS-TASK-032-career-site-monitoring.md` · **Design**: `SAD-TASK-032-career-site-monitoring.md`

## 1. Goal

AutoApply finds new postings at watched companies from the companies' own career sites,
prepares each application from information stored once, and gets it submitted with at
most one click, without breaking any site's bot rules and without calling a model.

## 2. Problem

Searching aggregator sites conflicts with those sites' rules, and the apply flow was
tested against mock pages only, so it was never proven on a real application.

## 3. User

One person, running the app locally on their own computer, applying for jobs for themselves.

## 4. User stories

| ID | Milestone | As the user, I want to... | So that... | Priority |
|----|-----------|---------------------------|------------|----------|
| US-001 | M0 | see live status on the dashboard even when the live connection drops | I can trust what the screen says | Must |
| US-002 | M0 | have every request checked against the site's bot rules and logged | the app never fetches what a site disallows | Must |
| US-003 | M0 | have no portal password stored or typed by the app | a leak of my data folder exposes no account | Must |
| US-004 | M1 | add a company by name or careers URL | the app works out where its jobs are published | Must |
| US-005 | M1 | have watched companies checked several times a day, catching up after downtime | I see new postings early | Must |
| US-006 | M1 | see new matching postings with score, apply link and publish time | I can act on them | Must |
| US-007 | M1 | dismiss a posting, or mark that I applied by hand | my tracker stays accurate | Must |
| US-008 | M1 | pause and resume monitoring and see the last and next check | I control what runs | Must |
| US-009 | M1 | see how my watched companies split across platforms | I can order the later milestones | Should |
| US-010 | M2 | store my profile, standing answers and essays once | I never retype them | Must |
| US-011 | M2 | import what I already entered | I do not start from nothing | Should |
| US-012 | M2 | be asked each unanswered required question once | one answer clears every posting that asks it | Must |
| US-013 | M2 | approve each legal text once per employer, and withdraw it | nothing is agreed to in my name without my approval | Must |
| US-014 | M2 | have one resume file attached to every application | applying does not depend on the resume builder | Must |
| US-015 | M3 | open the next application already filled in, stopped at Submit | my part is one click | Must |
| US-016 | M3 | see an application marked applied only with proof | the tracker never claims what did not happen | Must |
| US-017 | M3 | retry a failed or unknown application | a failure does not lose the job | Must |
| US-018 | M4 | have the same flow on Ashby and Lever | more of my watchlist is covered | Should |
| US-019 | M5 | have applications with no human check submit themselves, per company opt-in | I spend no click where the site allows it | Could |
| US-020 | M5 | approve the whole queue at once, seeing the split first | I clear the queue quickly | Could |
| US-021 | M6 | sign in to an account portal myself and have the session reused | the app needs no password | Should |
| US-022 | M6 | have applications waiting for sign-in set aside | the rest of the queue keeps moving | Should |
| US-023 | M6 | monitor Workday employers where their rules allow | account portals are not left out | Should |

## 5. Success measures

| # | Measure | Target | How it is measured |
|---|---------|--------|--------------------|
| S1 | Real applications submitted and correctly recorded | First one in M3 | Queue items in state `applied` whose evidence kind is `confirmation`, from the owner's real run; screenshot checked by eye |
| S2 | Time from publication to dashboard | Within one polling interval | For each new posting in the M1 exit window, `first_seen_at - published_at` compared with `24h / polls_per_day` plus jitter. Postings older than the company's first poll are excluded; feeds without a publish time are reported separately |
| S3 | Model calls in find, prepare, submit | Zero | Static test that `monitor/`, `answers/`, `applyflow/` import neither `core.ai_engine` nor an LLM client; the guard log shows no model-provider host during the exit run |
| S4 | Requests to a disallowed path | Zero | Request-guard decision log: every outbound request has a preceding `allow` decision; count of requests made after a `refuse` is zero |
| S5 | Applications recorded as applied without evidence | Zero | Query: `applied` queue items with no evidence row (the database also refuses the write) |

## 6. Scope

**Core**

- Watchlist of companies, with automatic detection of each company's hiring platform
- Feed monitoring and new-posting detection
- Scoring against the owner's titles and locations (existing filter, recalibrated)
- One store of pre-fed information: profile, standing answers, essay answers, approvals of legal texts
- Form preparation per platform, stopping at Submit
- Ready queue with one click per application; unattended submit only where a site allows it
- Sign-in by the owner with session reuse, for account portals
- Request guard: bot-rule checks, rate limits, honest identification
- Dashboard screens for the above

**Frozen (code stays, no work, not part of the core flow)**

| Area | What is frozen | What the core flow uses instead |
|---|---|---|
| Resume builder | Per-job tailored resumes, knowledge-base assembly, builder screens, ATS scoring, presets, LaTeX templates, resume versions and comparison, cover-letter generation | One uploaded resume file for every application (the existing default-resume upload) |
| Desktop app | PyWebView window, tray icon, installers, release builds, code signing, auto-update | `python run.py`, with the dashboard in a normal browser tab |

Frozen items get a fix only if they block the core flow. Issue #19 (AI resume tailoring) stays deferred.

**Retired (removed)**

- LinkedIn and Indeed search and apply. Both conflict with the bot-rules requirement.
- Stored portal passwords, automatic login by typing them, and automatic account creation.
- Browser flags that hide automation, and typing that imitates a human.

**Out of scope**

- Solving, defeating or hiding from any human-verification check.
- iCIMS, Taleo, SuccessFactors, SmartRecruiters and big-company portals (issue #15). Revisit after M6.
- Analytics, locales and accessibility work beyond keeping new screens to the existing standard.

## 7. Release criteria

Each milestone is done only when its exit check in the plan passes on a real run. Tests
against mock pages are not evidence.
