"""SQLite storage for assisted vacancies and resume versions."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from db.models import FeedEvent

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS discovered_jobs (
    application_id INTEGER PRIMARY KEY REFERENCES applications(id),
    canonical_url TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    payload TEXT NOT NULL,
    discovered_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_job_url ON discovered_jobs(canonical_url);
CREATE INDEX IF NOT EXISTS idx_job_fingerprint ON discovered_jobs(fingerprint);
CREATE TABLE IF NOT EXISTS pasted_jobs (
    id INTEGER PRIMARY KEY,
    content_key TEXT NOT NULL UNIQUE,
    profile_key TEXT NOT NULL,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    url TEXT NOT NULL,
    description TEXT NOT NULL,
    assessment TEXT NOT NULL,
    draft TEXT,
    updated_at TEXT NOT NULL,
    export_token TEXT,
    selected_claims TEXT,
    application_id INTEGER REFERENCES applications(id),
    status TEXT NOT NULL DEFAULT 'saved'
);
CREATE TABLE IF NOT EXISTS pasted_resume_exports (
    job_id INTEGER NOT NULL REFERENCES pasted_jobs(id),
    token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    disclosure_revision TEXT,
    PRIMARY KEY (job_id, token)
);
CREATE TABLE IF NOT EXISTS assisted_resumes (
    version_id INTEGER PRIMARY KEY REFERENCES resume_versions(id),
    cache_key TEXT NOT NULL,
    docx_path TEXT NOT NULL,
    provenance_path TEXT NOT NULL
);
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
CREATE UNIQUE INDEX IF NOT EXISTS idx_dedup ON applications(external_id, platform);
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

CREATE TABLE IF NOT EXISTS resume_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    job_title TEXT NOT NULL,
    company TEXT NOT NULL,
    resume_md_path TEXT NOT NULL,
    resume_pdf_path TEXT NOT NULL,
    match_score INTEGER,
    llm_provider TEXT,
    llm_model TEXT,
    is_favorite INTEGER NOT NULL DEFAULT 0,
    reuse_source TEXT,
    source_entry_ids TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_rv_app_id ON resume_versions(application_id);
CREATE INDEX IF NOT EXISTS idx_rv_created_at ON resume_versions(created_at);

CREATE TABLE IF NOT EXISTS uploaded_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    file_type TEXT NOT NULL,
    file_path TEXT NOT NULL,
    raw_text TEXT,
    llm_provider TEXT,
    llm_model TEXT,
    processed_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS knowledge_base (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    text TEXT NOT NULL,
    subsection TEXT,
    role_id INTEGER REFERENCES roles(id),
    job_types TEXT,
    tags TEXT,
    source_doc_id INTEGER REFERENCES uploaded_documents(id),
    embedding BLOB,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_kb_dedup ON knowledge_base(category, text);
CREATE INDEX IF NOT EXISTS idx_kb_category ON knowledge_base(category);
CREATE INDEX IF NOT EXISTS idx_kb_active ON knowledge_base(is_active);

CREATE TABLE IF NOT EXISTS roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    start_date TEXT,
    end_date TEXT,
    location TEXT,
    domain TEXT,
    source_doc_id INTEGER REFERENCES uploaded_documents(id),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(title, company, start_date)
);

CREATE TABLE IF NOT EXISTS resume_presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    entry_ids TEXT NOT NULL,
    template TEXT NOT NULL DEFAULT 'classic',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME
);

CREATE TABLE IF NOT EXISTS kb_usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL REFERENCES knowledge_base(id),
    application_id INTEGER REFERENCES applications(id),
    tfidf_score REAL,
    outcome TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ulog_entry ON kb_usage_log(entry_id);
CREATE INDEX IF NOT EXISTS idx_ulog_app ON kb_usage_log(application_id);

CREATE TABLE IF NOT EXISTS custom_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT,
    tex_content TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME
);

CREATE TABLE IF NOT EXISTS portal_credentials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL UNIQUE,
    portal_type TEXT NOT NULL,
    username TEXT NOT NULL,
    password_hash TEXT,
    has_keyring_password INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    last_login_at DATETIME,
    login_success_count INTEGER NOT NULL DEFAULT 0,
    login_failure_count INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_pc_domain ON portal_credentials(domain);
"""


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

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

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Apply incremental schema migrations for existing databases."""
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(applications)").fetchall()
        }
        if "description_path" not in columns:
            conn.execute("ALTER TABLE applications ADD COLUMN description_path TEXT")

        pasted_columns = {row[1] for row in conn.execute("PRAGMA table_info(pasted_jobs)")}
        if "application_id" not in pasted_columns:
            conn.execute("ALTER TABLE pasted_jobs ADD COLUMN application_id INTEGER REFERENCES applications(id)")
        if "status" not in pasted_columns:
            conn.execute("ALTER TABLE pasted_jobs ADD COLUMN status TEXT NOT NULL DEFAULT 'saved'")
            conn.execute("UPDATE pasted_jobs SET status='resume_prepared' WHERE export_token IS NOT NULL")
        conn.execute(
            """INSERT OR IGNORE INTO pasted_resume_exports (job_id, token, created_at)
               SELECT id, export_token, updated_at FROM pasted_jobs WHERE export_token IS NOT NULL"""
        )

        # M1: Add reuse columns to resume_versions for existing DBs
        rv_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(resume_versions)").fetchall()
        }
        if "reuse_source" not in rv_columns:
            conn.execute("ALTER TABLE resume_versions ADD COLUMN reuse_source TEXT")
        if "source_entry_ids" not in rv_columns:
            conn.execute("ALTER TABLE resume_versions ADD COLUMN source_entry_ids TEXT")

        # M9: Add effectiveness tracking columns to knowledge_base
        kb_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(knowledge_base)").fetchall()
        }
        if "effectiveness_score" not in kb_columns:
            conn.execute(
                "ALTER TABLE knowledge_base ADD COLUMN effectiveness_score REAL DEFAULT 0.0"
            )
        if "usage_count" not in kb_columns:
            conn.execute(
                "ALTER TABLE knowledge_base ADD COLUMN usage_count INTEGER DEFAULT 0"
            )
        if "last_used_at" not in kb_columns:
            conn.execute(
                "ALTER TABLE knowledge_base ADD COLUMN last_used_at DATETIME"
            )
        if "role_id" not in kb_columns:
            conn.execute(
                "ALTER TABLE knowledge_base ADD COLUMN role_id INTEGER REFERENCES roles(id)"
            )

        # Add location to roles for existing DBs
        role_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(roles)").fetchall()
        }
        if "location" not in role_columns:
            conn.execute(
                "ALTER TABLE roles ADD COLUMN location TEXT"
            )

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

    def get_feed_events(self, limit: int = 100) -> list[FeedEvent]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feed_events ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [FeedEvent(**dict(row)) for row in rows]

    def save_resume_version(
        self,
        application_id: int,
        job_title: str,
        company: str,
        resume_md_path: str,
        resume_pdf_path: str,
        match_score: int | None,
        llm_provider: str | None,
        llm_model: str | None,
        reuse_source: str | None = None,
        source_entry_ids: str | None = None,
    ) -> int:
        """Insert a resume version record. Returns the new id."""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO resume_versions (
                    application_id, job_title, company,
                    resume_md_path, resume_pdf_path,
                    match_score, llm_provider, llm_model,
                    reuse_source, source_entry_ids
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    application_id, job_title, company,
                    resume_md_path, resume_pdf_path,
                    match_score, llm_provider, llm_model,
                    reuse_source, source_entry_ids,
                ),
            )
            return cursor.lastrowid  # type: ignore[return-value]

    def get_resume_version(self, version_id: int) -> dict | None:
        """Return a single resume version with application status, or None."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT rv.*, a.status AS application_status
                FROM resume_versions rv
                LEFT JOIN applications a ON rv.application_id = a.id
                WHERE rv.id = ?
                """,
                (version_id,),
            ).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["resume_pdf_exists"] = Path(
                d.get("resume_pdf_path", "")
            ).exists()
            return d

    def get_kb_entries(self, limit: int = 500) -> list[dict]:
        """Read active entries from the legacy database as profile suggestions."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM knowledge_base WHERE is_active = 1 ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_roles(self) -> list[dict]:
        """Return all roles ordered by start_date descending."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM roles ORDER BY start_date DESC"
            ).fetchall()
            return [dict(row) for row in rows]
