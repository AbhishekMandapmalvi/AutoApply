"""SQLite database layer for application storage and analytics.

Implements: FR-004 (SQLite database), FR-005 (application storage),
            FR-006 (analytics queries).
"""

from __future__ import annotations

import csv
import logging
import sqlite3
from pathlib import Path

from db.models import Application, FeedEvent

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
            AND length(ifnull(screenshot_path, '')) > 0))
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

    def exists(self, external_id: str, platform: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM applications WHERE external_id = ? AND platform = ?",
                (external_id, platform),
            ).fetchone()
            return row is not None

    def export_csv(self, path: Path) -> None:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM applications ORDER BY applied_at DESC").fetchall()
            if not rows:
                return
            headers = rows[0].keys()
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                for row in rows:
                    writer.writerow(tuple(row))

    def save_feed_event(
        self,
        event_type: str,
        job_title: str | None = None,
        company: str | None = None,
        platform: str | None = None,
        message: str | None = None,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO feed_events (event_type, job_title, company, platform, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                (event_type, job_title, company, platform, message),
            )
            return cursor.lastrowid  # type: ignore[return-value]

    def get_feed_events_for_job(
        self, job_title: str, company: str, limit: int = 50,
    ) -> list[FeedEvent]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feed_events WHERE job_title = ? AND company = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (job_title, company, limit),
            ).fetchall()
            return [FeedEvent(**dict(row)) for row in rows]

    def get_feed_events(self, limit: int = 100) -> list[FeedEvent]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feed_events ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [FeedEvent(**dict(row)) for row in rows]

    def get_analytics_summary(self) -> dict:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]

            by_status_rows = conn.execute(
                "SELECT status, COUNT(*) as count FROM applications GROUP BY status"
            ).fetchall()
            by_status = {row["status"]: row["count"] for row in by_status_rows}

            by_platform_rows = conn.execute(
                "SELECT platform, COUNT(*) as count FROM applications GROUP BY platform"
            ).fetchall()
            by_platform = {row["platform"]: row["count"] for row in by_platform_rows}

            return {
                "total": total,
                "by_status": by_status,
                "by_platform": by_platform,
            }

    def get_daily_analytics(self, days: int = 30) -> list[dict]:
        with self._connect() as conn:
            if days > 0:
                rows = conn.execute(
                    """
                    SELECT DATE(applied_at) as date, COUNT(*) as count
                    FROM applications
                    WHERE applied_at >= DATE('now', ?)
                    GROUP BY DATE(applied_at)
                    ORDER BY date
                    """,
                    (f"-{days} days",),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT DATE(applied_at) as date, COUNT(*) as count
                    FROM applications
                    GROUP BY DATE(applied_at)
                    ORDER BY date
                    """
                ).fetchall()
            return [{"date": row["date"], "count": row["count"]} for row in rows]

    def get_enhanced_analytics(self, days: int = 30) -> dict:
        """Compute all analytics metrics in a single database connection.

        Implements: FR-094 (enhanced analytics endpoint).
        """
        interview_statuses = ("interview", "interviewing", "interviewed")
        offer_statuses = ("offer", "accepted")
        funnel_statuses = ("applied",) + interview_statuses + offer_statuses

        with self._connect() as conn:
            # --- Summary metrics ---
            total = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]

            avg_row = conn.execute(
                "SELECT AVG(match_score) as avg_score FROM applications"
            ).fetchone()
            avg_score = round(avg_row["avg_score"], 1) if avg_row["avg_score"] is not None else None

            this_week = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE applied_at >= date('now', 'weekday 1', '-7 days')"
            ).fetchone()[0]

            applied_count = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE status = 'applied'"
            ).fetchone()[0]

            interview_count = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE status IN (?, ?, ?)",
                interview_statuses,
            ).fetchone()[0]

            interview_rate = round((interview_count / applied_count) * 100, 1) if applied_count > 0 else 0.0

            summary = {
                "total": total,
                "interview_rate": interview_rate,
                "avg_score": avg_score,
                "this_week": this_week,
            }

            # --- Conversion funnel ---
            funnel_row = conn.execute(
                """
                SELECT
                  SUM(CASE WHEN status IN (?,?,?,?,?,?) THEN 1 ELSE 0 END) as funnel_applied,
                  SUM(CASE WHEN status IN (?,?,?,?,?) THEN 1 ELSE 0 END) as funnel_interview,
                  SUM(CASE WHEN status IN (?,?) THEN 1 ELSE 0 END) as funnel_offer
                FROM applications
                """,
                funnel_statuses + interview_statuses + offer_statuses + offer_statuses,
            ).fetchone()

            fa = funnel_row["funnel_applied"] or 0
            fi = funnel_row["funnel_interview"] or 0
            fo = funnel_row["funnel_offer"] or 0

            funnel = {
                "applied": fa,
                "interview": fi,
                "offer": fo,
                "applied_to_interview_rate": round((fi / fa) * 100, 1) if fa > 0 else 0.0,
                "interview_to_offer_rate": round((fo / fi) * 100, 1) if fi > 0 else 0.0,
            }

            # --- Platform performance ---
            platform_rows = conn.execute(
                """
                SELECT
                  platform,
                  COUNT(*) as total,
                  SUM(CASE WHEN status IN (?,?,?) THEN 1 ELSE 0 END) as interviews,
                  ROUND(AVG(match_score), 1) as avg_score,
                  SUM(CASE WHEN status IN (?,?) THEN 1 ELSE 0 END) as offers
                FROM applications
                GROUP BY platform
                ORDER BY total DESC
                """,
                interview_statuses + offer_statuses,
            ).fetchall()

            platforms = []
            for row in platform_rows:
                pt = row["total"]
                pi = row["interviews"]
                platforms.append({
                    "platform": row["platform"],
                    "total": pt,
                    "interviews": pi,
                    "interview_rate": round((pi / pt) * 100, 1) if pt > 0 else 0.0,
                    "avg_score": row["avg_score"] if row["avg_score"] is not None else 0.0,
                    "offers": row["offers"],
                })

            # --- Score distribution ---
            score_rows = conn.execute(
                """
                SELECT
                  CASE
                    WHEN match_score BETWEEN 0  AND 9  THEN 0
                    WHEN match_score BETWEEN 10 AND 19 THEN 1
                    WHEN match_score BETWEEN 20 AND 29 THEN 2
                    WHEN match_score BETWEEN 30 AND 39 THEN 3
                    WHEN match_score BETWEEN 40 AND 49 THEN 4
                    WHEN match_score BETWEEN 50 AND 59 THEN 5
                    WHEN match_score BETWEEN 60 AND 69 THEN 6
                    WHEN match_score BETWEEN 70 AND 79 THEN 7
                    WHEN match_score BETWEEN 80 AND 89 THEN 8
                    ELSE 9
                  END as bucket_idx,
                  COUNT(*) as count,
                  SUM(CASE WHEN status IN (?,?,?) THEN 1 ELSE 0 END) as interview_count
                FROM applications
                GROUP BY bucket_idx
                ORDER BY bucket_idx
                """,
                interview_statuses,
            ).fetchall()

            bucket_labels = [
                "0-9", "10-19", "20-29", "30-39", "40-49",
                "50-59", "60-69", "70-79", "80-89", "90-100",
            ]
            score_map = {row["bucket_idx"]: row for row in score_rows}
            score_distribution = []
            for i, label in enumerate(bucket_labels):
                row = score_map.get(i)
                cnt = row["count"] if row else 0
                ic = row["interview_count"] if row else 0
                score_distribution.append({
                    "bucket": label,
                    "count": cnt,
                    "interview_count": ic,
                    "interview_rate": round((ic / cnt) * 100, 1) if cnt > 0 else 0.0,
                })

            # --- Weekly comparison ---
            current_row = conn.execute(
                """
                SELECT COUNT(*) as applications,
                  SUM(CASE WHEN status IN (?,?,?) THEN 1 ELSE 0 END) as interviews,
                  ROUND(AVG(match_score), 1) as avg_score
                FROM applications
                WHERE applied_at >= date('now', 'weekday 1', '-7 days')
                """,
                interview_statuses,
            ).fetchone()

            previous_row = conn.execute(
                """
                SELECT COUNT(*) as applications,
                  SUM(CASE WHEN status IN (?,?,?) THEN 1 ELSE 0 END) as interviews,
                  ROUND(AVG(match_score), 1) as avg_score
                FROM applications
                WHERE applied_at >= date('now', 'weekday 1', '-14 days')
                  AND applied_at < date('now', 'weekday 1', '-7 days')
                """,
                interview_statuses,
            ).fetchone()

            cur = {
                "applications": current_row["applications"],
                "interviews": current_row["interviews"] or 0,
                "avg_score": current_row["avg_score"],
            }
            prev = {
                "applications": previous_row["applications"],
                "interviews": previous_row["interviews"] or 0,
                "avg_score": previous_row["avg_score"],
            }
            changes_avg = None
            if cur["avg_score"] is not None and prev["avg_score"] is not None:
                changes_avg = round(cur["avg_score"] - prev["avg_score"], 1)

            weekly = {
                "current": cur,
                "previous": prev,
                "changes": {
                    "applications": cur["applications"] - prev["applications"],
                    "interviews": cur["interviews"] - prev["interviews"],
                    "avg_score": changes_avg,
                },
            }

            # --- Top companies ---
            top_rows = conn.execute(
                """
                SELECT company, COUNT(*) as total
                FROM applications
                GROUP BY company
                ORDER BY total DESC, company ASC
                LIMIT 10
                """
            ).fetchall()

            top_company_names = [row["company"] for row in top_rows]
            top_companies = []

            if top_company_names:
                placeholders = ",".join("?" * len(top_company_names))
                status_rows = conn.execute(
                    f"""
                    SELECT company, status, COUNT(*) as count
                    FROM applications
                    WHERE company IN ({placeholders})
                    GROUP BY company, status
                    """,
                    top_company_names,
                ).fetchall()

                status_map: dict[str, dict[str, int]] = {}
                for sr in status_rows:
                    status_map.setdefault(sr["company"], {})[sr["status"]] = sr["count"]

                for row in top_rows:
                    top_companies.append({
                        "company": row["company"],
                        "total": row["total"],
                        "statuses": status_map.get(row["company"], {}),
                    })

            # --- Response times ---
            def _compute_response_times(statuses: tuple[str, ...]) -> dict:
                placeholders = ",".join("?" * len(statuses))
                rt_rows = conn.execute(
                    f"""
                    SELECT JULIANDAY(updated_at) - JULIANDAY(applied_at) as days_to_respond
                    FROM applications
                    WHERE status IN ({placeholders})
                      AND updated_at != applied_at
                    ORDER BY days_to_respond
                    """,
                    statuses,
                ).fetchall()

                if not rt_rows:
                    return {"median_days": None, "avg_days": None}

                days_list = [row["days_to_respond"] for row in rt_rows]
                n = len(days_list)
                median = days_list[n // 2] if n % 2 == 1 else (days_list[n // 2 - 1] + days_list[n // 2]) / 2
                avg = sum(days_list) / n
                return {"median_days": round(median, 1), "avg_days": round(avg, 1)}

            response_times = {
                "to_interview": _compute_response_times(interview_statuses),
                "to_rejected": _compute_response_times(("rejected",)),
            }

            # --- Daily trend ---
            daily = self.get_daily_analytics(days)

        return {
            "summary": summary,
            "funnel": funnel,
            "platforms": platforms,
            "score_distribution": score_distribution,
            "weekly": weekly,
            "top_companies": top_companies,
            "response_times": response_times,
            "daily": daily,
        }
