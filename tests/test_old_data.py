"""Files and databases from before AI resume writing was removed (#241)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import keyring
import pytest

import app as app_module
import app_state
from config import settings
from db.database import Database

OLD_CONFIG = {
    "profile": {
        "first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
        "phone": "555-0100", "city": "Springfield", "state": "IL",
        "bio": "Text typed long ago", "fallback_resume_path": "cv.pdf",
        "screening_answers": {"start_date": "now"},
    },
    "search_criteria": {"job_titles": ["Role"], "locations": ["Remote"]},
    "bot": {"min_match_score": 60},
    "llm": {"provider": "openai", "api_key": "", "model": "m"},
    "resume_reuse": {"enabled": True, "min_score": 0.0, "min_experience_bullets": 6,
                     "scoring_method": "auto", "cover_letter_strategy": "generate"},
    "latex": {"template": "classic", "font_family": "helvetica", "font_size": 11,
              "margin": "0.75in"},
    "company_blacklist": ["Example, Inc."],
}

# The seven tables only the removed features used, as version 2.4 left them.
OLD_TABLES = """
CREATE TABLE resume_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    job_title TEXT NOT NULL, company TEXT NOT NULL, resume_md_path TEXT NOT NULL,
    resume_pdf_path TEXT NOT NULL, match_score INTEGER, llm_provider TEXT, llm_model TEXT,
    is_favorite INTEGER NOT NULL DEFAULT 0, reuse_source TEXT, source_entry_ids TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE uploaded_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL, file_type TEXT NOT NULL,
    file_path TEXT NOT NULL, raw_text TEXT, llm_provider TEXT, llm_model TEXT,
    processed_at DATETIME, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, company TEXT NOT NULL,
    start_date TEXT, end_date TEXT, location TEXT, domain TEXT,
    source_doc_id INTEGER REFERENCES uploaded_documents(id),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(title, company, start_date));
CREATE TABLE knowledge_base (
    id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, text TEXT NOT NULL,
    subsection TEXT, role_id INTEGER REFERENCES roles(id), job_types TEXT, tags TEXT,
    source_doc_id INTEGER REFERENCES uploaded_documents(id), embedding BLOB,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME,
    effectiveness_score REAL DEFAULT 0.0, usage_count INTEGER DEFAULT 0, last_used_at DATETIME);
CREATE UNIQUE INDEX idx_kb_dedup ON knowledge_base(category, text);
CREATE TABLE resume_presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, entry_ids TEXT NOT NULL,
    template TEXT NOT NULL DEFAULT 'classic',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME);
CREATE TABLE kb_usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL REFERENCES knowledge_base(id),
    application_id INTEGER REFERENCES applications(id), tfidf_score REAL, outcome TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE custom_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, description TEXT,
    tex_content TEXT NOT NULL, is_default INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME);
INSERT INTO resume_versions (application_id, job_title, company, resume_md_path, resume_pdf_path)
    VALUES (1, 'Role', 'Example', 'r.md', 'r.pdf');
INSERT INTO uploaded_documents (filename, file_type, file_path) VALUES ('a.txt', 'txt', 'a.txt');
INSERT INTO roles (title, company) VALUES ('Role', 'Example');
INSERT INTO knowledge_base (category, text, role_id) VALUES ('experience', 'Did things', 1);
INSERT INTO resume_presets (name, entry_ids) VALUES ('p', '[1]');
INSERT INTO kb_usage_log (entry_id, application_id) VALUES (1, 1);
INSERT INTO custom_templates (name, tex_content) VALUES ('t', 'x');
"""
TABLES = ("resume_versions", "uploaded_documents", "roles", "knowledge_base",
          "resume_presets", "kb_usage_log", "custom_templates")


def _dump(path: Path) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(path)
    try:
        return {name: conn.execute(f"SELECT * FROM {name}").fetchall() for name in TABLES}
    finally:
        conn.close()


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    for module in ("config.settings", "routes.applications"):
        monkeypatch.setattr(f"{module}.get_data_dir", lambda: tmp_path)
    return tmp_path


def test_an_old_config_loads_and_saves(data_dir, monkeypatch):
    """The key stays in the system keyring: it is neither read nor deleted."""
    store = MagicMock()
    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(keyring, name, getattr(store, name))
    path = data_dir / "config.json"
    path.write_text(json.dumps(OLD_CONFIG), encoding="utf-8")

    config = settings.load_config()
    assert config is not None
    settings.save_config(config)

    assert settings.load_config() == config
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert OLD_CONFIG["profile"].items() <= saved["profile"].items()    # the bio too
    assert saved["company_blacklist"] == ["Example, Inc."]
    assert saved["bot"]["min_match_score"] == 60
    assert not {"llm", "resume_reuse", "latex"} & saved.keys()
    assert store.mock_calls == []


def test_a_new_config_needs_no_bio(data_dir):
    profile = {k: v for k, v in OLD_CONFIG["profile"].items() if k != "bio"}
    settings.save_config(settings.AppConfig(
        profile=profile, search_criteria=OLD_CONFIG["search_criteria"]))
    assert settings.load_config().profile.first_name == "Jane"


def test_an_old_database_keeps_every_row(data_dir, monkeypatch):
    files = data_dir / "profile"
    files.mkdir()
    (files / "r.pdf").write_bytes(b"%PDF-1.4 old")
    (files / "d.html").write_text("<p>Saved</p>", encoding="utf-8")
    path = data_dir / "old.db"
    app_id = Database(path).save_application(
        "1", "linkedin", "Role", "Example", None, None, "https://example.test/1", 80,
        str(files / "r.pdf"), "c.pdf", "Dear team", "applied", None, str(files / "d.html"))
    conn = sqlite3.connect(path)
    conn.executescript(OLD_TABLES)
    conn.close()
    before = _dump(path)
    assert all(before.values())

    Database(path)
    db = Database(path)      # opening twice changes nothing either

    assert _dump(path) == before
    monkeypatch.setattr(app_state, "db", db)
    client = app_module.app.test_client()
    listed = client.get("/api/applications").get_json()
    assert [(a["id"], a["cover_letter_text"]) for a in listed] == [(app_id, "Dear team")]
    assert client.get(f"/api/applications/{app_id}/resume").data == b"%PDF-1.4 old"
    assert b"Saved" in client.get(f"/api/applications/{app_id}/description").data


def test_a_new_database_has_none_of_these_tables(tmp_path):
    path = tmp_path / "new.db"
    Database(path)
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    conn.close()
    assert "applications" in names and not names & set(TABLES)


def test_proof_survives_the_change_that_allows_it_without_a_screenshot(tmp_path):
    import sqlite3

    from db.database import SCHEMA_SQL, Database
    path = tmp_path / "old.db"
    old = SCHEMA_SQL.replace("length(ifnull(screenshot_path, '') || ifnull(url, '')) > 0",
                             "length(ifnull(screenshot_path, '')) > 0")
    assert old != SCHEMA_SQL
    text_only = ("INSERT INTO evidence (queue_id, kind, confirmation_text, url, captured_at)"
                 " VALUES (1, 'confirmation', 'Thank you', ?, 't')")
    with sqlite3.connect(path) as conn:
        conn.executescript(old)
        conn.execute("INSERT INTO application_queue (id, platform, board_id, external_id, company,"
                     " title, apply_url, state, created_at, updated_at)"
                     " VALUES (1, 'greenhouse', 'b', 'e', 'c', 't', 'u', 'submitted', 't', 't')")
        conn.execute("INSERT INTO evidence (id, queue_id, kind, confirmation_text,"
                     " screenshot_path, captured_at)"
                     " VALUES (7, 1, 'confirmation', 'Thanks', 'a.png', 't')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(text_only, ("https://x.example/confirmation",))
    conn.close()
    for _ in range(2):                       # a second start changes nothing
        Database(path)
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT id, queue_id, confirmation_text, screenshot_path"
                        " FROM evidence").fetchall() == [(7, 1, "Thanks", "a.png")]
    assert conn.execute(text_only, ("https://x.example/confirmation",)).lastrowid == 8
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(text_only, (None,))
    conn.execute("UPDATE application_queue SET state = 'applied' WHERE id = 1")
    conn.execute("DELETE FROM evidence")
    conn.execute("UPDATE application_queue SET state = 'submitted' WHERE id = 1")
    with pytest.raises(sqlite3.IntegrityError, match="requires evidence"):
        conn.execute("UPDATE application_queue SET state = 'applied' WHERE id = 1")
    conn.close()
