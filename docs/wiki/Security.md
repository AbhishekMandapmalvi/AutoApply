# Security

- The server listens on `127.0.0.1` and serves only the host names `localhost` and `127.0.0.1`.
- Every `/api/` request except `/api/health`, and the Socket.IO connection, needs the token in
  `.autoapply/.api_token`. `AUTOAPPLY_DEV=1` switches this off; never set it.
- Requests are rate limited (60 reads and 30 writes a minute) and capped at 16 MB.
- No AI provider key is used. One saved by an earlier version stays in the system keyring (service
  `autoapply`, name `llm_api_key`) until you delete it there.
- No job-site password is stored, typed or read. Passwords saved by earlier versions are deleted
  on first start.
- Stored answers are kept unencrypted in the local database. Protect your computer account and
  your backups. Deleted answers are overwritten.
- Monitoring requests go through a guard that follows site rules and refuses private addresses.
- Human checks are never solved or hidden from.
- Answers are typed only into the job board's page for that posting or the employer's own site,
  and a confirmation counts only from there.
- CI runs `pip-audit`; Dependabot proposes updates. Release builds are unsigned.

Reviews of this version are in `.claude/docs/SEC-TASK-032-*.md` in the repository, including open
low-severity findings.
