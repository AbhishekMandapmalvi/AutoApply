"""SQLite database layer for application storage.

Implements: FR-004 (SQLite database), FR-005 (application storage),
            FR-006 (analytics queries).
            FR-110 (resume version storage).
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from db.models import Application

logger = logging.getLogger(__name__)

# Databases made by older versions also hold resume_versions, uploaded_documents,
# knowledge_base, roles, resume_presets, kb_usage_log and custom_templates (#241).
# Nothing reads them any more; they are the owner's data and must stay as they are.
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    job_title TEXT NOT NULL,
    company TEXT NOT NULL,
    location TEXT,
    salary TEXT,
    apply_url TEXT NOT NULL,
    match_score INTEGER NOT NULL,
    resume_path TEXT,
    cover_letter_path TEXT,
    cover_letter_text TEXT,
    description_path TEXT,
    status TEXT NOT NULL DEFAULT 'applied',
    error_message TEXT,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_applied_at ON applications(applied_at);

-- Written by the retired job-board bot; kept so its records stay.
CREATE TABLE IF NOT EXISTS feed_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    job_title TEXT,
    company TEXT,
    platform TEXT,
    message TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Career-site monitoring (TASK-032). Timestamps are UTC 'YYYY-MM-DDTHH:MM:SSZ'.
CREATE TABLE IF NOT EXISTS watched_companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    careers_url TEXT,
    platform TEXT CHECK (platform IN ('greenhouse','ashby','lever','workday')),
    board_id TEXT,
    status TEXT NOT NULL DEFAULT 'resolving'
        CHECK (status IN ('resolving','supported','not_yet_supported','not_monitored_rules')),
    reason_code TEXT,
    needs_sign_in INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    unattended_submit INTEGER NOT NULL DEFAULT 0,
    etag TEXT,
    last_modified TEXT,
    last_polled_at TEXT,
    last_poll_ok INTEGER,
    last_error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    found_by TEXT,
    lookup_attempts INTEGER NOT NULL DEFAULT 0,
    retry_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wc_name ON watched_companies(lower(name));
CREATE UNIQUE INDEX IF NOT EXISTS idx_wc_board ON watched_companies(platform, board_id)
    WHERE board_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS postings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES watched_companies(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    board_id TEXT NOT NULL,
    posting_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    description_text TEXT NOT NULL DEFAULT '',
    salary_text TEXT,
    remote INTEGER,
    published_at TEXT,
    updated_at TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    closed_at TEXT,
    missed_polls INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'new' CHECK (state IN ('new','seen','closed')),
    decision TEXT NOT NULL DEFAULT 'none' CHECK (decision IN ('none','dismissed','applied')),
    score INTEGER NOT NULL DEFAULT 0,
    matches INTEGER NOT NULL DEFAULT 0,
    skip_reason TEXT,
    fits INTEGER NOT NULL DEFAULT 1,
    UNIQUE (platform, board_id, posting_id)
);
CREATE INDEX IF NOT EXISTS idx_postings_company ON postings(company_id);
CREATE INDEX IF NOT EXISTS idx_postings_list ON postings(matches, decision, state, first_seen_at);

CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('profile','standing','essay')),
    key TEXT,
    question TEXT NOT NULL,
    question_norm TEXT NOT NULL,
    value_json TEXT NOT NULL,
    value_type TEXT NOT NULL
        CHECK (value_type IN ('text','choice','multi_choice','boolean','number','date')),
    category TEXT NOT NULL CHECK (category IN ('general','eligibility','legal','demographic')),
    company TEXT,
    source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','import','needs_answer')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_answers_key ON answers(key, ifnull(company, ''))
    WHERE key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_answers_norm ON answers(question_norm);

CREATE TABLE IF NOT EXISTS answer_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    answer_id INTEGER NOT NULL REFERENCES answers(id) ON DELETE CASCADE,
    question_norm TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (answer_id, question_norm)
);

CREATE TABLE IF NOT EXISTS legal_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employer TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','withdrawn')),
    first_seen_at TEXT NOT NULL,
    approved_at TEXT,
    withdrawn_at TEXT,
    UNIQUE (employer, text_hash)
);

CREATE TABLE IF NOT EXISTS posting_questions (
    posting_id INTEGER PRIMARY KEY REFERENCES postings(id) ON DELETE CASCADE,
    posting_version TEXT NOT NULL,
    questions_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posting_coverage (
    posting_id INTEGER PRIMARY KEY REFERENCES postings(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('complete','gaps','unknown','error')),
    required_total INTEGER NOT NULL DEFAULT 0,
    required_filled INTEGER NOT NULL DEFAULT 0,
    legal_pending_json TEXT NOT NULL DEFAULT '[]',
    error_code TEXT,
    computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS coverage_gaps (
    posting_id INTEGER NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    question_key TEXT NOT NULL,
    field_name TEXT NOT NULL,
    question TEXT NOT NULL,
    field_type TEXT NOT NULL,
    category TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    suggestion_answer_id INTEGER REFERENCES answers(id) ON DELETE SET NULL,
    suggestion_confidence REAL,
    PRIMARY KEY (posting_id, field_name)
);
CREATE INDEX IF NOT EXISTS idx_gaps_key ON coverage_gaps(question_key);

CREATE TABLE IF NOT EXISTS application_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
    company_id INTEGER REFERENCES watched_companies(id) ON DELETE SET NULL,
    platform TEXT NOT NULL,
    board_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'prepared' CHECK (state IN
        ('prepared','preparing','ready','submitted','applied','failed','unknown',
         'needs_signin','dismissed')),
    reason_code TEXT,
    reason_detail TEXT,
    unfilled_json TEXT NOT NULL DEFAULT '[]',
    human_check TEXT,
    submitted_by TEXT CHECK (submitted_by IN ('owner','app')),
    application_id INTEGER REFERENCES applications(id),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (platform, board_id, external_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_queue_one_active
    ON application_queue((state IN ('preparing','ready','submitted')))
    WHERE state IN ('preparing','ready','submitted');

CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER REFERENCES application_queue(id) ON DELETE CASCADE,
    application_id INTEGER REFERENCES applications(id),
    kind TEXT NOT NULL CHECK (kind IN ('confirmation','owner_statement')),
    confirmation_text TEXT,
    screenshot_path TEXT,
    url TEXT,
    note TEXT,
    captured_at TEXT NOT NULL,
    CHECK (queue_id IS NOT NULL OR application_id IS NOT NULL),
    CHECK (kind <> 'confirmation' OR
           (length(trim(ifnull(confirmation_text, ''))) > 0
            AND length(ifnull(screenshot_path, '') || ifnull(url, '')) > 0))
);

CREATE TRIGGER IF NOT EXISTS trg_queue_applied_update
BEFORE UPDATE OF state ON application_queue
WHEN NEW.state = 'applied'
     AND NOT EXISTS (SELECT 1 FROM evidence WHERE queue_id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'applied requires evidence'); END;

CREATE TRIGGER IF NOT EXISTS trg_queue_applied_insert
BEFORE INSERT ON application_queue
WHEN NEW.state = 'applied'
BEGIN SELECT RAISE(ABORT, 'applied requires evidence'); END;

-- Not used since #242; kept so that existing data stays.
CREATE TABLE IF NOT EXISTS account_sessions (
    company_id INTEGER PRIMARY KEY REFERENCES watched_companies(id) ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'unknown'
        CHECK (state IN ('no_session','signed_in','expired','unknown')),
    first_seen_at TEXT,
    expired_at TEXT,
    checked_at TEXT,
    history_json TEXT NOT NULL DEFAULT '[]'
);

-- Asking people for a referral before applying (#256). Names are personal data: never logged.
CREATE TABLE IF NOT EXISTS referral_people (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_key TEXT NOT NULL,
    name TEXT NOT NULL,
    profile_url TEXT,
    relation TEXT NOT NULL CHECK (relation IN ('colleague','classmate','friend','other')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_referral_people ON referral_people(company_key);

CREATE TABLE IF NOT EXISTS referrals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL UNIQUE REFERENCES application_queue(id) ON DELETE CASCADE,
    state TEXT NOT NULL CHECK (state IN ('open','waiting','referred','ended')),
    end_reason TEXT,
    picked_on TEXT,
    asked_at TEXT,
    reminded_at TEXT,
    waited_at TEXT,
    link TEXT,
    referrer_id INTEGER REFERENCES referral_people(id) ON DELETE SET NULL,
    name_agreed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS referral_asks (
    referral_id INTEGER NOT NULL REFERENCES referrals(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES referral_people(id) ON DELETE CASCADE,
    asked_at TEXT NOT NULL,
    declined INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (referral_id, person_id)
);

CREATE TABLE IF NOT EXISTS app_kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _delete_portal_secret(domain: str) -> bool:
    """Delete the keyring entry ``portal_<domain>``; True if none remains."""
    try:
        import keyring

        name = f"portal_{domain}"
        if keyring.get_password("autoapply", name) is not None:
            keyring.delete_password("autoapply", name)
        return True
    except Exception as e:
        logger.warning("Keyring entry for portal %s not removed: %s", domain, e)
        return False


# Sent applications of the last seven days (the dashboard's count and its list).
_APPLIED_THIS_WEEK = ("datetime(applied_at) >= datetime('now', '-7 days')"
                      " AND status NOT IN ('failed', 'unknown', 'error', 'manual_required')")

def _allow_proof_without_screenshot(conn: sqlite3.Connection) -> None:
    """A confirmation seen in the owner's own browser has text and address only (#254).
    SQLite cannot change a CHECK, so the table is rebuilt, all or nothing."""
    table = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'evidence'").fetchone()[0]
    strict = "length(ifnull(screenshot_path, '')) > 0"
    if strict not in table:
        return
    trigger = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'trg_queue_applied_update'").fetchone()[0]
    relaxed = table.replace(
        strict, "length(ifnull(screenshot_path, '') || ifnull(url, '')) > 0")
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        # The trigger names the table, which would stop the rename.
        conn.execute("DROP TRIGGER trg_queue_applied_update")
        conn.execute("ALTER TABLE evidence RENAME TO evidence_old")
        conn.execute(relaxed)
        conn.execute("INSERT INTO evidence SELECT * FROM evidence_old")
        conn.execute("DROP TABLE evidence_old")
        conn.execute(trigger)
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    logger.info("Proof of an application no longer needs a screenshot")


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def close(self) -> None:
        """Close database resources. No-op for per-operation connections."""
        pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            self._migrate(conn)
        self._purge_portal_credentials()

    def _purge_portal_credentials(self) -> None:
        """Remove portal credentials saved by earlier versions. Safe to repeat.

        If the keyring cannot be reached for an entry stored there, the row is
        kept with its username and notes blanked so a later start can retry.
        """
        conn = self._connect()
        try:
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                "AND name = 'portal_credentials'"
            ).fetchone():
                return
            rows = conn.execute(
                "SELECT domain, has_keyring_password FROM portal_credentials"
            ).fetchall()
            scrubbed = "SELECT 1 FROM app_kv WHERE key = 'portal_purge_scrubbed'"
            if not rows and conn.execute(scrubbed).fetchone():
                return
            outcomes = [
                (row["domain"], _delete_portal_secret(row["domain"]),
                 row["has_keyring_password"])
                for row in rows
            ]
            conn.execute("PRAGMA secure_delete = ON")  # overwrite, not just unlink
            removed = 0
            with conn:
                for domain, secret_gone, in_keyring in outcomes:
                    if secret_gone or not in_keyring:
                        removed += conn.execute(
                            "DELETE FROM portal_credentials WHERE domain = ?",
                            (domain,),
                        ).rowcount
                    else:
                        conn.execute(
                            "UPDATE portal_credentials SET username = '', "
                            "password_hash = NULL, notes = NULL WHERE domain = ?",
                            (domain,),
                        )
            # Older versions changed and deleted rows without overwriting them:
            # rewriting the file is what removes those copies.
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO app_kv (key, value) "
                    "VALUES ('portal_purge_scrubbed', '1')"
                )
            logger.info("Removed %d of %d stored portal credentials", removed, len(rows))
        except sqlite3.Error as e:
            logger.warning("Could not remove stored portal credentials: %s", e)
        finally:
            conn.close()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Apply incremental schema migrations for existing databases."""
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(applications)").fetchall()
        }
        if "description_path" not in columns:
            conn.execute("ALTER TABLE applications ADD COLUMN description_path TEXT")

        # TASK-032: how a company's board was found, and lookup retries.
        wc_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(watched_companies)").fetchall()
        }
        if "found_by" not in wc_columns:
            conn.execute("ALTER TABLE watched_companies ADD COLUMN found_by TEXT")
        if "lookup_attempts" not in wc_columns:
            conn.execute(
                "ALTER TABLE watched_companies"
                " ADD COLUMN lookup_attempts INTEGER NOT NULL DEFAULT 0"
            )
        if "retry_at" not in wc_columns:
            conn.execute("ALTER TABLE watched_companies ADD COLUMN retry_at TEXT")

        # TASK-032: application limits (NULL means the default).
        if "limit_count" not in wc_columns:
            conn.execute("ALTER TABLE watched_companies ADD COLUMN limit_count INTEGER")
        if "limit_days" not in wc_columns:
            conn.execute("ALTER TABLE watched_companies ADD COLUMN limit_days INTEGER")
        queue_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(application_queue)").fetchall()
        }
        if "limit_override" not in queue_columns:
            conn.execute(
                "ALTER TABLE application_queue"
                " ADD COLUMN limit_override INTEGER NOT NULL DEFAULT 0"
            )

        # TASK-032: whether a posting fits the owner's saved filter (#212).
        posting_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(postings)").fetchall()
        }
        if "fits" not in posting_columns:
            conn.execute("ALTER TABLE postings ADD COLUMN fits INTEGER NOT NULL DEFAULT 1")

        # TASK-032: how an application was recorded, and a duplicate check that
        # ignores failed attempts so the same posting can be tried again.
        if "source" not in columns:
            conn.execute(
                "ALTER TABLE applications ADD COLUMN source TEXT NOT NULL DEFAULT 'bot'"
            )
        if "posting_id" not in columns:
            conn.execute("ALTER TABLE applications ADD COLUMN posting_id INTEGER")
        conn.execute("DROP INDEX IF EXISTS idx_dedup")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_dedup_active "
            "ON applications(external_id, platform) "
            "WHERE status NOT IN ('failed', 'unknown', 'error')"
        )
        _allow_proof_without_screenshot(conn)

    def save_application(
        self,
        external_id: str,
        platform: str,
        job_title: str,
        company: str,
        location: str | None,
        salary: str | None,
        apply_url: str,
        match_score: int,
        resume_path: str | None,
        cover_letter_path: str | None,
        cover_letter_text: str | None,
        status: str,
        error_message: str | None,
        description_path: str | None = None,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO applications (
                    external_id, platform, job_title, company, location, salary,
                    apply_url, match_score, resume_path, cover_letter_path,
                    cover_letter_text, description_path, status, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    external_id, platform, job_title, company, location, salary,
                    apply_url, match_score, resume_path, cover_letter_path,
                    cover_letter_text, description_path, status, error_message,
                ),
            )
            return cursor.lastrowid  # type: ignore[return-value]

    def update_status(self, application_id: int, status: str, notes: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE applications
                SET status = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (status, notes, application_id),
            )

    def get_all_applications(
        self,
        status: str | None = None,
        platform: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
        this_week: bool = False,
    ) -> list[Application]:
        query = "SELECT * FROM applications WHERE 1=1"
        params: list = []

        if this_week:
            query += f" AND {_APPLIED_THIS_WEEK}"

        if status:
            query += " AND status = ?"
            params.append(status)
        if platform:
            query += " AND platform = ?"
            params.append(platform)
        if search:
            query += " AND (job_title LIKE ? OR company LIKE ?)"
            params.extend([f"%{search}%", f"%{search}%"])

        query += " ORDER BY applied_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [Application(**dict(row)) for row in rows]

    def count_applications_this_week(self) -> int:
        with self._connect() as conn:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM applications WHERE {_APPLIED_THIS_WEEK}"  # nosec B608
            ).fetchone()[0])

    def get_application(self, application_id: int) -> Application | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM applications WHERE id = ?", (application_id,)
            ).fetchone()
            if row is None:
                return None
            return Application(**dict(row))

