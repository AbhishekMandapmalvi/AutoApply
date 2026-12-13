"""Test storage and lookup of an application's generated resume versions."""

import pytest

from db.database import Database


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "test.db")


def _insert_app(db):
    with db._connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO applications (
                external_id, platform, job_title, company, apply_url, match_score, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("job1", "greenhouse", "Engineer", "Acme", "https://example.com", 80, "saved"),
        )
        return cursor.lastrowid



def _insert_version(db, app_id, **overrides):
    """Helper to insert a resume version, returns the id."""
    defaults = {
        "application_id": app_id,
        "job_title": "Software Engineer",
        "company": "TestCorp",
        "resume_md_path": "/tmp/resume.md",
        "resume_pdf_path": "/tmp/resume.pdf",
        "match_score": 80,
        "llm_provider": "anthropic",
        "llm_model": "claude-sonnet-4-20250514",
    }
    defaults.update(overrides)
    return db.save_resume_version(**defaults)

class TestResumeVersionStorage:
    """FR-110: Save and retrieve resume version records."""

    def test_save_resume_version(self, db):
        app_id = _insert_app(db)
        rv_id = _insert_version(db, app_id)
        assert rv_id is not None
        assert rv_id > 0

    def test_save_multiple_versions_same_app(self, db):
        app_id = _insert_app(db)
        rv1 = _insert_version(db, app_id, llm_provider="anthropic")
        rv2 = _insert_version(db, app_id, llm_provider="openai")
        assert rv1 != rv2

    def test_save_version_nullable_fields(self, db):
        app_id = _insert_app(db)
        rv_id = _insert_version(db, app_id, match_score=None, llm_provider=None, llm_model=None)
        assert rv_id > 0

    def test_retrieve_version_by_id(self, db):
        app_id = _insert_app(db)
        rv_id = _insert_version(db, app_id, company="Google", job_title="SRE")
        result = db.get_resume_version(rv_id)
        assert result is not None
        assert result["company"] == "Google"
        assert result["job_title"] == "SRE"
        assert result["application_id"] == app_id

    def test_retrieve_nonexistent_version(self, db):
        assert db.get_resume_version(9999) is None
