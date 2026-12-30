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
```

## Applying

```mermaid
flowchart TD
  Q[Queued] --> B{Where?}
  B -- own browser --> O[App opens the page and shows the answer sheet]
  O --> Y{You say you applied?}
  Y -- yes --> A[Applied: your statement is the proof]
  Y -- no --> Q
  B -- app browser, Greenhouse only --> F[Preparer fills the form and stops before Submit]
  F --> R[Waiting for you]
  R --> U[You press Submit]
  U --> D{Page shows?}
  D -- recognised confirmation --> A2[Applied: text and screenshot saved]
  D -- validation error --> X[Failed]
  D -- nothing recognised, page closed, restart --> K[Result unknown: you decide]
```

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
| `applyflow/` | Queue, ranking, referrals, browser, Greenhouse preparer, answer sheet, confirmation and evidence |
| `routes/` | HTTP API ([reference](../api/endpoints.md)) |
| `db/` | SQLite stores |
| `shell/` | Desktop window and tray (frozen) |

Services are wired in `app_services.py`.
