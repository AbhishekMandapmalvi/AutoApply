# Configuration

Settings are on the **Settings** screen and saved in `config.json` in the data folder
(`.autoapply` in your home directory). Click **Save Settings** after changing them.

| Section | Setting | Notes |
|---|---|---|
| Language | Language | English or Spanish |
| Profile | Name, email, phone, address, bio, LinkedIn, portfolio | Copied into [Stored info](stored-information.md) by **Import existing answers**. Later changes here do not overwrite stored answers; edit those on Stored info. |
| AI Provider | Provider, model, API key | Only for the frozen [resume builder](knowledge-base.md). The key is kept in your system keyring when one is available. |
| Job Preferences | Job titles, locations, remote only, minimum salary | Used to [score](scoring.md) postings |
| | Keywords to include / exclude | Exclude: such postings never match |
| | Companies to Skip | Their postings never match |
| | Minimum Match Score | 0 to 100, default 75 |
| | Checks per Day | 1 to 24, default 4 |
| | Experience levels | Saved, but not used in scoring |
| Application Answers | Work authorization, sponsorship, years, salary, relocation, start date, EEO | Source for the import. EEO answers are optional; leave blank to not give them. |

The default resume is set on the **Dashboard** (PDF or DOCX, at most 5 MB).

Where you apply, per platform, is set on **Apply queue → Where to apply, per platform**. See
[Ready queue](ready-queue.md).

Settings in `config.json` only: `monitor.jitter_minutes` (random offset between checks, default
15). Settings saved by older versions (schedule, apply mode, daily limit, platforms) are ignored.

Environment variables: `AUTOAPPLY_PORT`, `AUTOAPPLY_DEBUG=1` (more logging),
`AUTOAPPLY_LOG_FORMAT=json`. Never set `AUTOAPPLY_DEV`; it switches off the access token.
