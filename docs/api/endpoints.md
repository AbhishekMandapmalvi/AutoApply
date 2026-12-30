# API reference

The local HTTP API the dashboard uses, generated from `routes/` for this version.

- Base URL: `http://127.0.0.1:<port>` (5000 to 5010 by default).
- Send `Authorization: Bearer <token>` on every `/api/` request except `/api/health`. The token is
  in `.autoapply/.api_token`. The Socket.IO connection needs the same token (`auth: {token}`).
- Only the host names `localhost` and `127.0.0.1` are served.
- Limits: 60 reads and 30 writes per minute (`429` with `Retry-After`). Requests up to 16 MB.
- Errors are `{"error": "<translated text>", "code": "<code>"}`; some older endpoints send only
  `error`.
- Lists that take `limit` and `offset`: default 50, maximum 200, unless stated.
- Times are UTC `YYYY-MM-DDTHH:MM:SSZ` for monitoring, queue and answer data.

Contents: [Watchlist](#watchlist) · [Monitoring](#monitoring) · [Postings](#postings) ·
[Reports](#reports) · [Stored answers](#stored-answers) · [Needs answers](#needs-answers) ·
[Legal texts](#legal-texts) · [Apply queue](#apply-queue) · [Own browser](#own-browser) ·
[Sign-ins](#sign-ins) · [Applications](#applications) · [Settings](#settings-and-setup) ·
[Analytics](#analytics-and-feed) · [Frozen features](#frozen-features) · [Events](#events)

## Watchlist

**Company**: `id`, `name`, `careers_url`, `platform` (`greenhouse`, `ashby`, `lever`, `workday`
or null), `board_id`, `status` (`resolving`, `supported`, `not_yet_supported`,
`not_monitored_rules`), `reason_code`, `reason`, `needs_sign_in`, `enabled`, `unattended_submit`,
`last_polled_at`, `last_poll_ok`, `last_error_code`, `created_at`, `updated_at`, `found_by`
(`url`, `name_guess`, `confirmed` or `""`), `retry_at`, `board_unconfirmed`, `board_url`.

| Method and path | Body | Response | Errors |
|---|---|---|---|
| GET `/api/watchlist` | | list of Company | |
| POST `/api/watchlist` | `name?`, `careers_url?` (one is required), `unattended_submit?` | 201 Company | 400 `name_or_url_required`, `invalid_url`, `invalid_value`; 409 `duplicate_company` |
| PATCH `/api/watchlist/<id>` | `name?`, `careers_url?`, `enabled?`, `unattended_submit?`, `limit_count?` (1-100), `limit_days?` (1-730) | Company | 400, 404, 409 |
| DELETE `/api/watchlist/<id>` | | `{"success": true}` | 404 |
| POST `/api/watchlist/<id>/confirm-board` | `board_id` (the one shown) | Company | 404; 409 `board_changed` |
| POST `/api/watchlist/load-starting` | | `{"added", "skipped"}` | 500 `starting_file_invalid` |

A company also has `limit_count` and `limit_days` (default 5 in 30). A queue item has
`hold` (null, or `until`, `used`, `count`, `days`, `reached`), `limit_override` and
`limit_statement`; a listed posting of a company at its limit has `limit_until`. Opening a held item answers 409
`company_limit`.

`unattended_submit` is stored but has no effect.

## Monitoring

**Status**: `running`, `paused`, `polls_per_day`, `companies` (supported ones), each with
`company_id`, `name`, `last_polled_at`, `last_poll_ok`, `last_error_code`, `next_poll_at`.

| Method and path | Response |
|---|---|
| GET `/api/monitor/status` | Status |
| POST `/api/monitor/pause` | Status |
| POST `/api/monitor/resume` | Status |
| POST `/api/monitor/run-now` | 202 Status; 409 `monitor_paused` |

## Postings

**Posting**: `id`, `company_id`, `company_name`, `platform`, `board_id`, `posting_id`, `title`,
`location`, `department`, `url`, `apply_url`, `published_at`, `updated_at`, `first_seen_at`,
`last_seen_at`, `closed_at`, `state` (`new`, `seen`, `closed`), `decision` (`none`, `dismissed`,
`applied`), `score`, `matches`, `skip_reason`.

| Method and path | Body or query | Response |
|---|---|---|
| GET `/api/postings` (newest publication first) | `state` (also `open`: new or seen), `decision`, `matching=true\|false`, `company_id`, `ids` (up to 200, comma-separated), the content filters below, `limit`, `offset` | `{"items": [Posting], "total", "new_count"}`; 400 `invalid_filter` |
| GET `/api/postings/filters` | Same query as the list, without `limit` and `offset` | What each filter can be set to, as `{"value", "count"}` lists: `countries`, `regions` and `cities` (once a country is given), `levels`, `sponsorship`, `limits`, `companies` (also `label`); `remote` is a number |
| GET `/api/postings/saved-filter` | | `{"filter"}`: null, or `q`, `country`, `region`, `city`, `level`, `company_id`, `hide` (lists), `sponsorship`, `remote` |
| PUT `/api/postings/saved-filter` | Those fields; a missing one does not filter | `{"filter"}`. Only matching postings that fit get questions and a place in the queue; 400 `invalid_filter` |
| GET `/api/postings/<id>` | | Posting plus `description_text`; 404 |
| POST `/api/postings/seen` | `ids` (up to 200 integers) | `{"updated"}`; 400 `invalid_ids` |
| POST `/api/postings/<id>/dismiss` | | Posting |
| POST `/api/postings/<id>/restore` | | Posting; 409 `already_applied` |

Content filters: `q`, `country`, `region`, `city` and `company_id` can be repeated (up to 100 values
each) and any value may fit; different filters must all fit. `q`: each word must start a word of the
title. `country`: ISO code or `unstated`. `region`: `US/New York`. `city`: `US/New York/Albany`, or
`DE//Berlin` without a region. A region or city brings its country and narrows only that country or
region; all three must fit one same place. `level` (comma-separated:
`intern`, `entry`, `senior`, `staff`, `director`, `unstated`), `sponsorship` (`offered`, `refused`,
`unstated`, `not_refused`), `remote=true`, `hide` (comma-separated: `citizen`, `resident`,
`clearance`; leaves out jobs open only to US citizens, to citizens and permanent residents, or to
people with a clearance). They are read from the posting's text. In the list, a posting that says
something about visas also has `sponsorship`, and one that says who may apply has `limited_to`
(a list of the `hide` values).

## Reports

GET `/api/reports/platform-split` returns `total`, `supported`, `not_yet_supported`,
`needs_sign_in` and `platforms`: a list of `platform` (or `other`), `count`, `supported`,
`not_yet_supported`, `needs_sign_in`.

## Stored answers

Responses carry `Cache-Control: no-store`.

**Answer**: `id`, `kind` (`profile`, `standing`, `essay`), `key`, `question`, `value`,
`value_type` (`text`, `choice`, `multi_choice`, `boolean`, `number`, `date`), `category`
(`general`, `eligibility`, `legal`, `demographic`), `company`, `source` (`manual`, `import`,
`needs_answer`), `aliases`, `created_at`, `updated_at`, `sensitive`.

| Method and path | Body or query | Response |
|---|---|---|
| GET `/api/answers` | `kind`, `category` | `[Answer]` |
| GET `/api/answers/standard` | | `home`, `countries` (code to English name), `core` and `questions` (lists of `key`, `question`, `category`, `value_type`, `options`, `country`), `derived`, `per_company`. `core`: the facts asked first. `questions`: one answer for every form; each has `derived`, the answer that follows from the facts, or null. Top-level `derived`: the same for `standing.*` keys. `per_company`: keys whose answer depends on the company |
| POST `/api/answers` | `kind`, `question`, `value`, `value_type`, `category`, `key?`, `company?` | 201 Answer; 400 `invalid_value`, `invalid_value_type`, `invalid_category`; 409 `duplicate_answer` |
| PATCH `/api/answers/<id>` | any of `question`, `value`, `value_type`, `category`, `company` (null or `""`: every company) | Answer; 404 |
| DELETE `/api/answers/<id>` | | `{"success": true}` |
| DELETE `/api/answers` | `{"confirm": "DELETE"}` | `{"deleted"}` (answers and legal approvals); 400 `confirm_required` |
| GET `/api/answers/export` | | file: `version`, `answers`, `legal_approvals` |
| POST `/api/answers/import` | | `{"imported": [question], "skipped": [{"question", "reason"}]}`; 409 `config_not_found` |

## Needs answers

| Method and path | Body or query | Response |
|---|---|---|
| GET `/api/needs-answer` | `limit`, `offset` | `{"items", "total", "coverage"}` |
| GET `/api/needs-answer/saved` | | `{"companies": [{"company", "answers"}]}`: answers saved for one company, or that only its forms ask |
| POST `/api/needs-answer/answer` | `question_key`, `value`, `company?` (required for legal) | `{"answer_id", "cleared_postings"}`; 400, 404, 409 `duplicate_answer` |
| POST `/api/needs-answer/confirm` | `question_key`, `answer_id`, `accept` (boolean) | `{"accepted", "cleared_postings"}`; 404; 409 `protected_question` |

Item: `question_key`, `question`, `field_type` (`text`, `long_text`, `single_select`,
`multi_select`, `boolean`, `file`, `number`, `date`, `unsupported`), `category`, `options`
(`label`, `value`), `postings`, `posting_count`, `suggestion` (null or `answer_id`, `question`,
`value`, `confidence`), `common` (true if the answer suits every company). For selects send the
option `value`.

Saved answer: `id`, `question`, `value`, `value_type`, `category`, `sensitive`, `field_type` (null if
its form is gone), `options` (labels). Change or delete it with `/api/answers/<id>`.

`coverage`: `postings`, `complete`, `with_gaps`, `unknown`.

## Legal texts

**Approval**: `id`, `employer`, `text_hash`, `text`, `status` (`pending`, `approved`,
`withdrawn`), `first_seen_at`, `approved_at`, `withdrawn_at`.

| Method and path | Body or query | Response |
|---|---|---|
| GET `/api/legal` | `status` | `[Approval]` |
| POST `/api/legal/<id>/approve` | `text_hash` of the text read | Approval; 400 `missing_fields`; 404; 409 `text_changed` |
| POST `/api/legal/<id>/withdraw` | | Approval; 404 |

## Apply queue

**Item**: `id`, `posting_id`, `company_id`, `company`, `title`, `platform`, `apply_url`,
`employer_hosted`, `own_browser_suggested`, `state` (`prepared`, `preparing`, `ready`,
`submitted`, `applied`, `failed`, `unknown`, `needs_signin`, `dismissed`), `reason_code`,
`reason`, `unfilled` (`field_name`, `label`), `human_check`, `submitted_by`, `application_id`,
`attempts`, `created_at`, `updated_at`.

| Method and path | Body or query | Response |
|---|---|---|
| GET `/api/queue` (newest publication first; applied by when applied) | `state` (repeatable), `limit`, `offset` | `{"items", "total", "counts", "active_id"}` |
| POST `/api/queue/refresh` | | `{"added"}` |
| POST `/api/queue/first-application` | `company` | Item: one of its jobs with open questions, now queued; 409 `no_job_to_add` |
| POST `/api/queue/open-next` | `{"auto_advance"?: bool}` | 202 Item |
| POST `/api/queue/<id>/open` | `{"auto_advance"?: bool}` | 202 Item |
| POST `/api/queue/<id>/override-limit` | `confirm: true` | Item | 400 `confirm_required`; 404, 409 `invalid_transition` |
| POST `/api/queue/<id>/release` | | Item |
| POST `/api/queue/<id>/submitted` | | Item |
| POST `/api/queue/<id>/retry` | | Item |
| POST `/api/queue/<id>/dismiss` | | Item |
| POST `/api/queue/<id>/outcome` | `outcome` (`applied`, `failed`, `unknown`), `note?` | Item; 400 `invalid_outcome` |
| GET `/api/queue/<id>/evidence` | | `{"items": [{"id", "kind" (confirmation or owner_statement), "confirmation_text", "url", "note", "captured_at", "has_screenshot"}]}` |
| GET `/api/queue/<id>/evidence/<evidence_id>/screenshot` | | PNG |
| GET `/api/queue/approval-preview` | | `{"unattended": [id], "one_click": [id]}` |
| POST `/api/queue/approve-all` | `{"confirm": true}` | 202, same shape. `unattended` is always empty in this version. |

Errors: 404 `not_found`; 409 `queue_empty`, `queue_busy`, `item_awaiting_owner`,
`unsupported_platform`, `employer_hosted`, `invalid_transition`, `evidence_required`,
`resume_not_set`, `resume_invalid`.

## Own browser

| Method and path | Body | Response |
|---|---|---|
| GET `/api/apply-methods` | | `{"platforms": [{"platform", "method" (own_browser or app_browser), "app_available", "explained"}]}` |
| PUT `/api/apply-methods/<platform>` | `method` | same; 400, 404, 409 `config_not_found` |
| POST `/api/apply-methods/<platform>/explained` | | same |
| GET `/api/queue/<id>/answer-sheet` | | `item_id`, `apply_url`, `questions_known`, `entries`, `legal_texts`, `resume` (`path`, `name`, or null) |
| POST `/api/queue/<id>/answer-sheet/open` | | `{"opened": true}`; 409 `invalid_url`, `browser_not_opened`, `invalid_transition` |
| POST `/api/queue/<id>/answer-sheet/answer` | `value`, and `field_name` (a question of the form) or `question` (free text) | the saved entry; stored for the item's company; 400 `invalid_value` |
| POST `/api/queue/<id>/answer-sheet/applied` | | `{"id", "state"}` |
| POST `/api/answer-sheet/resume/show` | | `{"shown": true}`; 409 `folder_not_opened`, `resume_not_set` |

An entry: `label`, `value`, `answered`, `required`, `sensitive`, and for a legal acknowledgement
`approval` and `text`. An unanswered one that can be stored also has `field_name`, `field_type` and
`options`. A legal text: `text`, `required`, `status`.

## Sign-ins

| Method and path | Response |
|---|---|
| GET `/api/signin` | `{"items", "total"}`; item: `company_id`, `name`, `platform`, `status` (`no_session`, `signed_in`, `expired`, `unknown`), `first_seen_at`, `expired_at`, `checked_at`, `available`, `careers_url`, `reason` |
| POST `/api/signin/<company_id>/open` | 202 `{"success": true}`; 404; 409 `disallowed_by_rules`, `browser_unavailable` |
| POST `/api/signin/<company_id>/resume` | `{"resumed"}` (number of items) |
| GET `/api/signin/waiting` | `{"items": [queue Item], "total"}` |
| GET `/api/signin/report` | `{"items": [{"company_id", "name", "current_state", "lifetimes_hours", "min_lifetimes_hours"}]}` |

A lower-level pair opens a plain browser window on the app's profile; the dashboard does not use
it: POST `/api/login/open` (`url`) returns `{"status": "opening"}`; POST `/api/login/close`
returns `closed` or `already_closed`; GET `/api/login/status` returns `{"open"}`.

## Applications

**Application**: `id`, `external_id`, `platform`, `job_title`, `company`, `location`, `salary`,
`apply_url`, `match_score`, `resume_path`, `cover_letter_path`, `cover_letter_text`,
`description_path`, `status`, `error_message`, `applied_at`, `updated_at`, `notes`, `source`
(`bot` for old rows, `manual`, `queue`), `posting_id`.

| Method and path | Body or query | Response |
|---|---|---|
| GET `/api/applications` | `status`, `platform`, `search`, `period=week` (sent in the last 7 days), `limit` (50), `offset` | `[Application]` |
| POST `/api/applications` | `posting_id`, or `job_title` and `company` with `apply_url?`, `location?`, `platform?`; `status?` (`applied`, `failed`, `unknown`), `applied_at?`, `notes?` | 201 Application; 400 `invalid_status`, `invalid_date`, `invalid_value`, `missing_fields`, `invalid_url`; 404 `posting_not_found`; 409 `already_applied` |
| GET `/api/applications/<id>` | | Application |
| PATCH `/api/applications/<id>` | `status?`, `notes?` | `{"success": true}`; 409 `already_applied` |
| GET `/api/applications/<id>/events` | | feed events |
| GET `/api/applications/<id>/cover_letter` | | `cover_letter_text`, `file_path` |
| GET `/api/applications/<id>/resume` | | file |
| GET `/api/applications/<id>/description` | | HTML |
| GET `/api/applications/export` | | CSV |

## Settings and setup

| Method and path | Body | Response |
|---|---|---|
| GET `/api/config` | | the configuration (`profile`, `search_criteria`, `bot`, `llm`, `resume_reuse`, `latex`, `monitor`, `company_blacklist`, `apply_methods`, `app_browser_explained`, `version`), or `{}` |
| PUT `/api/config` | any of those keys; objects are merged one level | `{"success": true}`; 400 |
| GET `/api/setup/status` | | `is_first_run`, `ai_available` |
| POST `/api/ai/validate` | `provider`, `api_key`, `model?` | `{"valid"}` |
| GET `/api/resume` | | `resume` (`name`, `size`, `added_at`, `can_preview`) or null; `problem` is `resume_invalid` when the chosen file cannot be used |
| POST `/api/resume` | multipart `file` (PDF or DOCX, 5 MB) | as GET; 400 `resume_type`, `resume_empty`, `resume_too_large`, `resume_unreadable`; 409 `config_not_found`; 500 `resume_not_saved` |
| DELETE `/api/resume` | | as GET |
| GET `/api/resume/file` | | the file; 404 |
| GET `/api/locales` | | `current`, `available` |
| PUT `/api/locale` | `locale` | `{"locale"}` |
| GET `/api/health` | no token | `{"status": "ok"}` |
| POST `/api/shutdown` | | `{"status": "shutting_down"}` |
| GET `/` | no token | the dashboard |

## Dashboard

| Method and path | Response |
|---|---|
| GET `/api/dashboard` | `new_postings`, `questions`, `legal_texts`, `ready`, `needs_signin`, `applied_week`, `next_step` (`add_company`, `add_resume`, `apply`, `answer_questions`, `review_jobs` or null) |

## Analytics and feed

| Method and path | Response |
|---|---|
| GET `/api/analytics/summary` | `total`, `by_status`, `by_platform` |
| GET `/api/analytics/daily?days=30` | `[{"date", "count"}]` |
| GET `/api/analytics/enhanced?days=30` | see below |
| GET `/api/analytics/reuse-stats` | `total_assemblies`, `total_entries_used`, `unique_entries_used`, `interviews_from_kb`, `avg_effectiveness`, `top_categories` |
| GET `/api/feed?limit=50` | `[{"id", "event_type", "job_title", "company", "platform", "message", "created_at"}]` |

`enhanced` returns:

- `summary`: `total`, `interview_rate`, `avg_score`, `this_week`
- `funnel`: `applied`, `interview`, `offer`, `applied_to_interview_rate`, `interview_to_offer_rate`
- `platforms[]`: `platform`, `total`, `interviews`, `interview_rate`, `avg_score`, `offers`
- `score_distribution[]`: `bucket`, `count`, `interview_count`, `interview_rate`
- `weekly`: `current`, `previous`, `changes`, each with `applications`, `interviews`, `avg_score`
- `top_companies[]`: `company`, `total`, `statuses`
- `response_times`: `to_interview`, `to_rejected`, each with `median_days`, `avg_days`
- `daily[]`: `date`, `count`

## Frozen features

Experience files, resume versions, Knowledge Base and templates. Not developed or checked in this
version.

| Method and path | Body or query | Response |
|---|---|---|
| GET `/api/profile/experiences` | | `{"files": [{"name", "content", "size", "modified_at"}]}` |
| POST `/api/profile/experiences` | `filename` (`.txt`), `content` | `{"success": true}` |
| PUT `/api/profile/experiences/<filename>` | `content` | `{"success": true}` |
| DELETE `/api/profile/experiences/<filename>` | | `{"success": true}` |
| GET `/api/profile/status` | | `file_count`, `total_words`, `ai_available` |
| GET `/api/resumes` | `page`, `per_page`, `search`, `sort`, `order` | `items`, `total_count`, `page`, `per_page` |
| GET `/api/resumes/metrics` | | `total_versions`, `tailored_interview_rate`, `fallback_interview_rate`, `avg_score_interviewed`, `avg_score_rejected`, `by_provider` (`provider`, `count`, `interview_rate`) |
| GET `/api/resumes/compare` | `left`, `right` | `left`, `right` |
| GET `/api/resumes/<id>` | | version with `resume_md_content`, `file_missing` |
| PUT `/api/resumes/<id>/favorite` | | `id`, `is_favorite` |
| GET `/api/resumes/<id>/pdf` | `download=true` | PDF |
| POST `/api/kb/upload` | multipart `file` | 201 `success`, `entries_created`, `message` |
| POST `/api/kb/upload/async` | multipart `file` | 202 `task_id`, `status` |
| GET `/api/kb/upload/status/<task_id>` | | `task_id`, `status`, `filename`, `entries_created`, `error`, `message` |
| GET `/api/kb` | `category`, `search`, `limit` (100, max 500), `offset` | `entries`, `count` |
| GET `/api/kb/<id>` | | entry |
| PUT `/api/kb/<id>` | `text`, `subsection`, `role_id`, `job_types`, `tags` | `{"success": true}` |
| DELETE `/api/kb/<id>` | | `{"success": true}` |
| GET `/api/kb/stats` | | `total`, `by_category` |
| GET `/api/kb/documents` | | `documents` |
| GET `/api/kb/effectiveness` | `limit` | entries |
| POST `/api/kb/feedback` | `application_id`, `outcome` (`interview`, `rejected`, `no_response`) | `success`, `updated` |
| POST `/api/kb/ats-score` | `jd_text`, `platform?`, `entry_ids?` | `score`, `components`, `matched_keywords`, `missing_keywords`, `matched_skills`, `missing_skills`, `categories_present`, `categories_missing`, `entry_count`, `word_count`, `platform` |
| GET `/api/kb/ats-profiles` | | `profiles` |
| GET, POST `/api/kb/presets` | POST: `name`, `entry_ids`, `template?` | `presets`; 201 preset |
| PUT, DELETE `/api/kb/presets/<id>` | PUT: `name?`, `entry_ids?`, `template?` | `{"success": true}` |
| POST `/api/kb/preview` | `jd_text`, `entry_ids?` | PDF |
| GET, POST `/api/templates` | POST: multipart `file`, or `name`, `tex_content`, `description?`, `is_default?` | `templates`; 201 `id`, `name`, `message` |
| GET, PUT, DELETE `/api/templates/<id>` | PUT: `name?`, `tex_content?`, `description?`, `is_default?` | template; `message` |
| PUT `/api/templates/<id>/default` | | `message` |

## Events

Sent over Socket.IO; treat each as "fetch again": `watchlist_updated`, `postings_updated`,
`monitor_status`, `coverage_updated`, `answers_changed`, `legal_updated`, `queue_updated`,
`signin_updated`. Payloads carry ids, states and counts, never answer values.
