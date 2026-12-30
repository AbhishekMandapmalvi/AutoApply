# Application flow

## Finding

```mermaid
flowchart LR
  W[Watched company] --> P[Poll the job feed or sitemap<br/>through the request guard]
  P --> S[Score against preferences]
  S --> M{Matches?}
  M -- yes --> L[Postings screen]
  L --> C[Match questions to stored answers]
  C -- gaps --> N[Needs answers / legal texts]
  N --> C
  C -- complete, or questions unknown --> Q[Apply queue]
  Q --> K[Ranked by fit with the resume]
```

## Applying

```mermaid
flowchart TD
  Q[Queued] --> G{Ask for a referral?}
  G -- yes --> H[Waits outside the queue until you decide]
  H -- no referral --> Q
  H -- referred --> B
  H -- they applied for you --> A
  G -- no --> B{Where?}
  B -- own browser --> O[App opens the page and shows the answer sheet]
  O --> Y{You say you applied?}
  Y -- yes --> A[Applied: your statement is the proof]
  Y -- no --> Q
  B -- app browser, Greenhouse only --> F[Preparer fills the form and stops before Submit]
  F --> R[Waiting for you]
  B -- own browser with the helper, Greenhouse and Ashby --> E[Extension fills the form inside the Apply page]
  E --> R
  R --> U[You press Submit]
  U --> D{Page shows?}
  D -- recognised confirmation --> A2[Applied: text saved, with a screenshot from the app's browser]
  D -- validation error --> X[Failed]
  D -- nothing recognised, page closed, restart --> K[Result unknown: you decide]
```

A site that refuses an application sent with the helper is shown as such, and nothing is recorded.

The app never presses Submit. States and transitions are in
[`applyflow/states.py`](../../applyflow/states.py).

## Parts

| Folder | Role |
|---|---|
| `monitor/` | Company lookup, polling, feed readers |
| `core/request_guard.py` | The only way out for monitoring requests |
| `core/filter.py` | Scoring |
| `answers/` | Stored answers, matching, legal approvals, coverage |
| `core/resume_fit.py` | How well a job fits the resume |
| `applyflow/` | Queue, ranking, referrals, browser and its live view, Greenhouse and Ashby form rules, answer sheet, confirmation and evidence |
| `extension/` | The helper: finds and fills the fields of a form in the owner's browser. All decisions come from the app |
| `routes/` | HTTP API ([reference](../api/endpoints.md)) |
| `db/` | SQLite stores |
| `shell/` | Desktop window and tray (frozen) |

Services are wired in `app_services.py`.
