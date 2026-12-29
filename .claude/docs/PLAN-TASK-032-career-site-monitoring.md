# Career-Site Monitoring and One-Click Apply — Project Plan (TASK-032)

**Status**: DRAFT v0.3 — decisions D1 and D2 settled by the owner on 2026-12-28. Issues #118–#199 created the same day. No branch opened and nothing committed yet.
**Date**: 2026-12-28
**Task ID**: TASK-032 · **Type**: feature (re-architecture) · **Priority**: P1
**Scope**: XL, decomposed into milestones M0–M6, each Large or smaller (per `role-project-manager` SOP-3)

---

## 1. Context

The old flow is not proven: its search, apply and bot tests run against mock pages, so passing
tests say nothing about real submissions.

The owner's direction (2026-12-28):

- Monitor each target company's own career site several times a day, instead of searching LinkedIn and Indeed.
- Fill every application from information stored once ("pre-fed"), on all major platforms.
- Automate everything a site allows. Where a site wants a human, keep the human step to one click.
- Obey every site's rules for bots and stay legal. Use little or no model usage.
- For now, limit the resume builder and the desktop app, and focus on the core flow.

Checks run on 2026-12-28 that this plan relies on (one posting or employer each, nothing submitted):

| Finding | Consequence for the plan |
|---|---|
| Greenhouse, Ashby and Lever publish job feeds that need no login | Monitoring needs no browser and no model (M1) |
| Greenhouse's feed includes each application form's questions | Answers can be matched before any browser opens (M2) |
| Greenhouse and Ashby application pages load Google reCAPTCHA | One click per application is the main path; unattended submit is conditional (M5) |
| Three Workday employers' bot rules (NVIDIA, Adobe, Salesforce) allow their career sites and list sitemaps | Workday can be monitored within the rules, per employer (M6) |
| The SmartRecruiters feed host disallows generic bots | Not in this plan until its terms are checked |
| Issue #114 independently reports the Socket.IO origin bug | Fixed first (M0) |

---

## 2. Goal and success measures

**Goal**: AutoApply finds new postings at watched companies from the companies' own career
sites, prepares each application from stored information, and gets it submitted with at
most one click, without breaking any site's bot rules and without calling a model.

| # | Measure | Target |
|---|---|---|
| S1 | Real applications submitted and correctly recorded | First one in M3 |
| S2 | Time from a posting's publication to it appearing on the dashboard | Within one polling interval |
| S3 | Model calls in the find, prepare and submit flow | Zero |
| S4 | Requests to a path that a site's bot rules disallow | Zero, shown by the request-guard log |
| S5 | Applications recorded as applied without confirmation evidence | Zero |

---

## 3. Scope

**Core (this plan)**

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

---

## 4. Target flow

```
Watchlist (company -> platform + board id)
   | poll N times a day through the request guard; no browser, no model
   v
Postings store (new / seen / closed)
   v
Score against titles and locations
   v
Match form questions to stored information --> "Needs your answer" (once per question)
   v
Prepare: open form, fill every field, attach resume, stop at Submit
   v
Ready queue --> owner clicks the site's Submit --> confirmation evidence --> Applied
      '-- unattended submit only where the form has no human check and the company is opted in (M5)
```

---

## 5. Milestones

| # | Milestone | Delivers | Size |
|---|---|---|---|
| M0 | Groundwork | Working live dashboard, request guard, policy conflicts removed | M |
| M1 | Monitor | New matching postings from Greenhouse, Ashby and Lever on the dashboard | L |
| M2 | Stored information | Pre-fed store and question matching | L |
| M3 | Prepare and submit on Greenhouse | First real end-to-end application | L |
| M4 | Ashby, then Lever | Same flow on two more platforms | L (M each) |
| M5 | Unattended submit | Conditional on a measurement; may be skipped | M |
| M6 | Account portals: Workday | Sign-in handling and the first login-required platform | L |

Sizes follow SOP-3 (M = 2–8 hours, L = 1–3 days, all roles included). Exit checks need
real postings and the owner's time, so elapsed time will be longer than build time.

### M0 — Groundwork

- Fix dashboard live updates: build the Socket.IO allowed-origin list from the real host and port, and add a status poll so no screen depends on the socket alone (issue #114, item 1).
- Add the request guard: read a host's bot rules before any request, honour its crawl delay, identify the client honestly, log every allow and refuse.
- Remove stored-password login, automatic account creation, automation-hiding browser flags and typing imitation.
- Switch off LinkedIn and Indeed (deleted in M1).
- Change the test approach: saved real feeds and pages as fixtures; a "real-run evidence" section in the PR template.
- PRs #115–#117 stay open and unmerged (owner decision, see D2). TASK-032 work does not build on them.

**Exit evidence**: in a real session the dashboard shows live status with zero rejected socket requests in the log; the guard refuses and logs a request to a host whose rules disallow it; `python run.py` runs without the desktop app.

### M1 — Monitor (Greenhouse, Ashby, Lever)

- Watchlist screen: add a company by name or careers URL; the resolver works out its platform and board id; companies on other platforms are listed as "not yet supported".
- Feed readers for the three platforms; a poller that runs N times a day and catches up on start.
- Postings store with first-seen, last-seen and closed states.
- Scoring with the existing filter, recalibrated. Today the maximum score without include-keywords is 75, which equalled the old default threshold.
- Dashboard: New postings list with apply link and "Mark applied", so the tracker accepts hand-made entries.
- Delete LinkedIn and Indeed search and apply code and tests. Items 2 and 3 of issue #114 close as obsolete.
- Platform-split report: how many watched companies are on each platform and how many need login.

**Starting watchlist** (owner asked for ten top companies picked at random, 2026-12-28). Eight were drawn from 13 companies whose feeds responded that day, and two from 3 Workday employers whose bot rules were read.

| Company | Platform | Board or site | Open postings | Monitored from |
|---|---|---|---:|---|
| Stripe | Greenhouse | `stripe` | 721 | M1 |
| Anthropic | Greenhouse | `anthropic` | 738 | M1 |
| Databricks | Greenhouse | `databricks` | 701 | M1 |
| Coinbase | Greenhouse | `coinbase` | 213 | M1 |
| Figma | Greenhouse | `figma` | 152 | M1 |
| OpenAI | Ashby | `openai` | 874 | M1 |
| Notion | Ashby | `notion` | 174 | M1 |
| Linear | Ashby | `linear` | 31 | M1 |
| NVIDIA | Workday | `nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/` | not read | M6 |
| Adobe | Workday | `adobe.wd5.myworkdayjobs.com/external_experienced/` | not read | M6 |

The draw contains no Lever company. Palantir's Lever feed was verified and can be added when M4 reaches Lever. The watchlist is editable, so the owner's real targets can replace this list at any time.

**Exit evidence**: three consecutive days against the eight feed-platform companies on the starting watchlist. Every new matching posting appears within one polling interval, checked against the feeds' publish times. The guard log shows zero disallowed requests. Zero model calls.

### M2 — Stored information

- One store for profile, standing answers (work authorization, sponsorship, salary, start date, relocation, demographic choices), essay answers written once, and approvals of legal texts per employer.
- Import from the existing profile and screening answers.
- Matching rules: an exact or normalised match fills automatically; a near match asks once; eligibility and legal questions are never guessed.
- For Greenhouse, compute each posting's coverage from the feed's question list; gaps go to a "Needs your answer" list.

**Exit evidence**: for every real Greenhouse posting on the New list, each required question is either answered from the store or listed under "Needs your answer"; none is silently skipped. Coverage is reported before and after the list is cleared once.

### M3 — Prepare and submit on Greenhouse

- Open the application in a visible browser using the app's own profile, fill every field from the store, attach the resume, stop at Submit.
- Ready queue on the dashboard: the owner presses the site's Submit and the app moves to the next application.
- Record "applied" only with confirmation evidence (confirmation text plus screenshot). Anything else is recorded as failed or unknown and stays retryable.
- Form-filling tests run against saved real pages.

**Exit evidence**: five real applications by the owner go through the queue, each recorded with evidence. Zero are recorded as applied without it.

### M4 — Ashby, then Lever

- Same flow as M3, one platform at a time.
- Each platform starts with a rules check. Lever's posting pages block named AI crawlers, so confirm that a locally driven browser session is acceptable under its terms before building.
- The starting watchlist has no Lever company; add one (Palantir's feed is verified) before the Lever half starts.

**Exit evidence**: three real applications on each platform.

### M5 — Unattended submit (conditional)

- First measure the share of forms on the watchlist that have no human check.
- Build only if that share reaches the owner's threshold (suggested: 10%). The submit gate requires: no human check on the form, every required answer from the store, legal text already approved, company opted in. Adds "Approve all".
- Otherwise record the measurement and skip.

**Exit evidence**: the measurement report; if built, three real unattended submissions with evidence.

### M6 — Account portals: Workday

- Monitor each employer from its sitemap where that employer's rules allow it.
- Sign-in panel showing each employer as no account, signed in or expired. The owner signs in in the app's browser. The app stores no passwords.
- A "Needs sign-in" list that does not hold up the rest of the queue.
- Prepare the multi-step form; the owner submits.

**Exit evidence**: three real Workday applications through the queue, and a measured session lifetime for the owner's employers.

### Decision points

| When | Decision |
|---|---|
| End of M1 | The platform split is known. If most watched companies need login, M6 moves ahead of M4 and M5. This only means something once the owner's real targets replace the random starting watchlist. |
| End of M3 | First end-to-end flow is proven. Decide on a release to `master` and whether to unfreeze desktop packaging. |
| End of M6 | Review frozen items, the next platforms (issue #15) and remaining dead code. |

---

## 6. How each milestone runs

- Work is tracked in GitHub issues: the umbrella #118 and one issue per work item (#119–#199), each with its own branch from `develop`. Section 8 lists them by wave.
- The PRD, SRS and SAD for M0–M3 are written up front (#119, #126, #128), so the build work for those milestones can run in parallel. Design for M4–M6 stays in its own issues (#162, #163, #131) because it depends on rule checks and measurements.
- No release tags or installers while the desktop app is frozen.
- **Added to the Definition of Done for this task**: the PR records real-run evidence for the milestone's exit check. Tests against mock pages do not count as evidence.

---

## 7. Role activation

| # | Role | Activated | Scope | Justification |
|---|------|:---:|-------|---------------|
| 9 | Program Manager | ✅ | light | Change of product direction; issues #15 and #19 re-prioritised |
| 10 | Project Manager | ✅ | full | Always active |
| 8 | Product Manager | ✅ | full | New PRD for TASK-032 |
| 7 | Requirements Analyst | ✅ | full | New SRS sections per milestone |
| 1 | System Engineer | ✅ | full | Request guard, feed readers, postings and answer stores, queue |
| 2 | AWS Architect | ❌ | — | Local application, no cloud infrastructure |
| 3 | Backend Developer | ✅ | full | Poller, stores, form preparation, API |
| 4 | Frontend Developer | ✅ | full | Watchlist, postings, queue, answers and sign-in screens |
| 14 | Data Engineer | ❌ | — | No pipelines beyond local SQLite tables |
| 15 | Data Scientist | ❌ | — | No modelling |
| 16 | ML Engineer | ❌ | — | No model in the core flow |
| 5 | Unit Tester | ✅ | full | All new code |
| 6 | Integration Tester | ✅ | full | Real-page fixtures and real-run evidence |
| 13 | Security Engineer | ✅ | full | Session handling, removal of password storage, outbound request rules |
| 11 | Documenter | ✅ | full | Guides for the new flow; retire LinkedIn and Indeed docs |
| 12 | Release Engineer | ✅ | light | Merges to `develop` only until the M3 decision |

---

## 8. Work breakdown and parallel execution with local agents

The work is 81 issues under the umbrella #118: 70 for agents and 11 owner gates. Each
issue states its scope, acceptance criteria, owned files, dependencies and branch name.

### 8.1 Waves

A wave is a set of issues that can be worked at the same time because no two of them own the same file.

| Wave | Starts when | Issues | Agents at once |
|---|---|---|---:|
| A | Immediately | Design chain #119 → #126 → #128 (one agent, in order); fixture chain #125 → #127 (one agent, in order); #120, #121, #122, #123, #124 | 7 |
| B | #128 merged (and #122 for the scaffold) | #129 request guard, #130 scaffold | 2 |
| C | #129, #130 and #127 merged | M1 build #135–#147; M2 build #148–#155; M3 build #156–#161 | 27 |
| F1 | Same time as C | Ashby check #162, Lever check #163, Workday design #131 | 3 |
| D | Wave C merged | #132, #134, #167–#176 (integration tests, security reviews, docs, removal of old code) | 12 |
| F2 | M3 exit check #193 passed | #177–#180, #186 (Ashby, Lever); #181, #191, #194 (unattended submit); #164–#166, #182–#184, #188, #189 (Workday) | up to 10 |

Owner gates, in order: #133 (M0), #185 (M1), #190 (M2), #193 (M3), #195 (release decision),
then #196, #197, #187, #192, #198, #199. These need real runs or decisions and cannot be parallelised.

Wave F2 waits for the M3 exit check on purpose. The Ashby, Lever and Workday preparers copy
the Greenhouse design, so that design should be proven on real applications first.

### 8.2 How each agent works

- One local agent per issue, in its own git worktree, on the branch named in the issue, created from `develop`.
- The agent's brief is the issue itself plus the SAD sections it names. It reads nothing else as instructions.
- It edits only the files the issue owns. If another file must change, it stops and reports on the issue.
- It finishes with: tests for its files, the full suite, lint and type checks passing locally; one commit per logical change, referencing the issue; a short report of what changed and what it could not do.
- Agents share the project's virtual environment and never touch the real data directory; tests use temporary directories.

### 8.3 What makes the wide wave possible

- The SAD (#128) fixes every interface, table and API field name before wave C starts, so agents build against contracts instead of each other's code.
- The scaffold (#130) creates every stub file, table, blueprint, screen container and per-area locale file. After it, no wave-C issue needs to edit a shared file such as `app.py`, `db/database.py` or `templates/index.html`.
- File ownership was checked when the issues were created: the 27 wave-C issues own 94 files with no overlap.

### 8.4 Integration and merging

- After each wave an integrator merges the agent branches into one local integration checkout in dependency order, runs the full suite, and fixes anything that only breaks in combination.
- `develop` requires each PR to be up to date with `develop` before merging, and auto-merge is off. Per-issue PRs would therefore merge one at a time, each waiting for a fresh CI run. See decision D8 for how to land a wave.
- Documentation issues are the only ones that edit the changelog and traceability matrix, and they merge one at a time.

### 8.5 What parallel agents do not speed up

- The design chain in wave A and the scaffold in wave B are single-agent steps. Everything wide waits for them.
- The exit checks need real postings, real applications and the owner's time.
- Wave C builds M2 and M3 code before M1 has passed its real-run check. That trades some rework risk for speed. A milestone is still done only when its exit check passes.

---

## 9. Risks

| # | Risk | Likelihood | Impact | Mitigation |
|---|------|:---:|:---:|------------|
| R1 | Human checks make unattended submit rare | High | Medium | One click per application is the main path; M5 is conditional with a skip rule |
| R2 | Most watched companies are on platforms this plan reaches late or not at all | Medium | High | M1 reports the platform split; the M1 decision point reorders milestones |
| R3 | A platform's or employer's terms forbid automated form filling even with a human submit | Medium | High | Rules check at the start of each platform milestone; per-company switch. This plan is not legal advice. |
| R4 | Site layouts change and form filling breaks | High | Medium | Tests on saved real pages; "applied" needs confirmation evidence; failures stay retryable |
| R5 | A stored answer is matched to the wrong question | Medium | High | Only exact or normalised matches fill automatically; eligibility and legal questions are never guessed |
| R6 | Milestones are declared done on mock tests again | Medium | High | Real-run evidence added to the Definition of Done |
| R7 | The poller is not running, so postings are seen late | Medium | Low | Catch-up on start; feeds carry publish times, so nothing is missed |
| R8 | PRs #115–#117 are merged later and collide with this work | Low | High | Owner decided not to merge for now (D2); revisit before any merge, since each rewrites files this plan changes |

---

## 10. Open decisions for the owner

| # | Decision | Suggested default | Blocks |
|---|----------|-------------------|--------|
| D1 | The first companies to watch | **Decided 2026-12-28**: ten top companies picked at random; see the starting watchlist under M1 | — |
| D2 | PRs #115–#117 from an outside fork. Each targets `master`, changes 265–373 files, deletes `bot/bot.py` and most of `.claude/docs`, and has no description or CI run. Their code has not been reviewed for this plan. | **Decided 2026-12-28**: do not merge for now. The PRs stay open and untouched. | — |
| D3 | How often to poll | 4 times a day | M1 |
| D4 | One resume for all applications while the builder is frozen | Yes | M2 |
| D5 | How the app keeps running in the background while the desktop app is frozen | Start `python run.py --no-browser` at Windows sign-in | M1 exit check |
| D6 | Threshold for building M5 | 10% of watched forms with no human check | M5 |
| D7 | The real applications in the exit checks are the owner's own, to jobs the owner wants | Owner confirms availability for M3, M4 and M6 | M3 onward |
| D8 | How a wave lands on `develop`, given the up-to-date rule. (a) One integration PR per milestone per wave, closing its issues: few CI runs, but departs from "one feature per PR". (b) One PR per issue, merged in series: follows the rule, one CI run per merge. (c) Owner relaxes the up-to-date rule or enables auto-merge for the duration. | (a) | Wave A merge |
| D9 | How many agents run at once on the owner's machine | Start with 9, raise it if the machine copes; wave C can use 27 | Wave A |

---

## 11. Assumptions

- Single user on Windows with Python and Chrome installed.
- The existing database is kept; new tables are added through the existing migration approach.
- The checks in section 1 were single samples and are re-verified at the start of the milestone that depends on them.

---

## Project Plan — GATE 1 OUTPUT

**Task**: TASK-032 — Career-site monitoring and one-click apply
**Roles activated**: 12 / 16 (PgM, PjM, PM, RA, SE, BE, FE, UT, IT, SecE, Doc, RE)
**WBS items**: 81 issues under #118 (70 for agents, 11 owner gates), in waves A, B, C, D and F
**Estimated effort**: XL overall, decomposed as 2 Medium and 5 Large milestones
**Risk level**: High (R2 and R3 can change the order or reach of the plan)

### Handoff
→ Owner: approve the plan and settle D8 and D9; D3–D7 use their suggested defaults unless changed
→ Product Manager: PRD-TASK-032 once the plan is approved
→ Program Manager: alignment note; re-prioritise issues #15 and #19
