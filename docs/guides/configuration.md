# Configuration

Settings are on the **Settings** screen and saved in `config.json` in the data folder
(`.autoapply` in your home directory). Click **Save Settings** after changing them.

| Section | Setting | Notes |
|---|---|---|
| Language | Language | English or Spanish |
| AI Provider | Provider, model, API key | Only for the frozen [resume builder](knowledge-base.md). The key is kept in your system keyring when one is available. |
| | Bio | Only used when AI writes a resume |
| Checking for jobs | Checks per Day | 1 to 24, default 4 |

## Set elsewhere

- **Your details and answers**: [Stored info](stored-information.md).
- **Which jobs match**: **Postings → Which jobs match**. Every posting is [scored](scoring.md) against it.

| Setting | Notes |
|---|---|
| Job titles, locations, remote only, minimum salary | Used to score postings |
| Keywords to include / exclude | Exclude: such postings never match |
| Companies to Skip | Their postings never match |
| Minimum Match Score | 0 to 100, default 75 |

The filters below it on **Postings** then narrow the matching jobs; see [Monitoring](monitoring.md).

The default resume is set on the **Dashboard** (PDF or DOCX, at most 5 MB).

Where you apply, per platform, is set on **Apply queue → Where to apply, per platform**. See
[Ready queue](ready-queue.md).

Settings in `config.json` only: `monitor.jitter_minutes` (random offset between checks, default
15). Settings saved by older versions (schedule, apply mode, daily limit, platforms) are ignored.

Environment variables: `AUTOAPPLY_PORT`, `AUTOAPPLY_DEBUG=1` (more logging),
`AUTOAPPLY_LOG_FORMAT=json`. Never set `AUTOAPPLY_DEV`; it switches off the access token.
