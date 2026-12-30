"""Unit tests for Application Detail View feature.

Requirement traceability:
    FR-065 — Application detail endpoint (GET /api/applications/:id)
    FR-067 — PATCH applications with partial updates (notes-only)
"""

from __future__ import annotations

import json

import pytest

from db.database import Database


def insert_app(db: Database, **kwargs) -> int:
    """Insert a test application with sensible defaults."""
    defaults = dict(
        external_id="job1",
        platform="linkedin",
        job_title="Engineer",
        company="Acme",
        location="NYC",
        salary="100k",
        apply_url="https://example.com",
        match_score=85,
        resume_path=None,
        cover_letter_path=None,
        cover_letter_text="Dear Hiring Manager...",
        status="applied",
        error_message=None,
        description_path=None,
    )
    defaults.update(kwargs)
    return db.save_application(**defaults)


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    """Yield (test_client, db, tmp_path) with all paths redirected to tmp_path."""
    monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("app.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("routes.profile.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("routes.applications.get_data_dir", lambda: tmp_path)

    (tmp_path / "profile" / "experiences").mkdir(parents=True)

    minimal_config = {
        "profile": {
            "first_name": "Test",
            "last_name": "User",
            "email": "test@example.com",
            "phone": "555-0100",
            "city": "Remote",
            "state": "",
            "bio": "Test bio",
        },
        "search_criteria": {
            "job_titles": ["Software Engineer"],
            "locations": ["Remote"],
        },
        "bot": {"enabled_platforms": ["linkedin"]},
    }
    (tmp_path / "config.json").write_text(json.dumps(minimal_config), encoding="utf-8")

    test_db = Database(tmp_path / "test.db")
    monkeypatch.setattr("app.db", test_db)
    monkeypatch.setattr("app_state.db", test_db)

    from app import app

    app.config["TESTING"] = True
    return app.test_client(), test_db, tmp_path


# ===================================================================
# FR-065 — GET /api/applications/:id
# ===================================================================


class TestGetApplicationDetail:
    """FR-065: Single application detail endpoint."""

    def test_get_existing_application(self, app_client):
        """FR-065: Returns full application data for valid ID."""
        client, db, _ = app_client
        app_id = insert_app(db, job_title="Senior Dev", company="BigCorp", salary="150k")

        res = client.get(f"/api/applications/{app_id}")
        assert res.status_code == 200
        data = res.get_json()
        assert data["id"] == app_id
        assert data["job_title"] == "Senior Dev"
        assert data["company"] == "BigCorp"
        assert data["salary"] == "150k"
        assert data["platform"] == "linkedin"
        assert data["match_score"] == 85
        assert data["status"] == "applied"
        assert "applied_at" in data
        assert "updated_at" in data

    def test_get_nonexistent_application(self, app_client):
        """FR-065: Returns 404 for non-existent ID."""
        client, _, _ = app_client
        res = client.get("/api/applications/9999")
        assert res.status_code == 404
        assert "not found" in res.get_json()["error"].lower()

    def test_get_application_includes_all_fields(self, app_client):
        """FR-065: Response includes all 17 Application model fields."""
        client, db, _ = app_client
        app_id = insert_app(
            db,
            job_title="ML Engineer",
            error_message="Form timeout",
            cover_letter_text="Hello...",
            status="error",
        )

        res = client.get(f"/api/applications/{app_id}")
        data = res.get_json()
        expected_fields = [
            "id", "external_id", "platform", "job_title", "company",
            "location", "salary", "apply_url", "match_score", "resume_path",
            "cover_letter_path", "cover_letter_text", "description_path",
            "status", "error_message", "applied_at", "updated_at", "notes",
        ]
        for field in expected_fields:
            assert field in data, f"Missing field: {field}"
        assert data["error_message"] == "Form timeout"


# ===================================================================
# Records of the retired job-board bot
# ===================================================================


def test_applications_of_the_old_bot_are_still_listed(app_client):
    client, db, _ = app_client
    ids = {insert_app(db, external_id=f"old{n}", platform=platform, status="manual_required")
           for n, platform in enumerate(("linkedin", "indeed"))}

    rows = client.get("/api/applications?status=manual_required").get_json()

    assert {row["id"] for row in rows} == ids
    assert {row["source"] for row in rows} == {"bot"}
    assert [row["platform"] for row in
            client.get("/api/applications?platform=indeed").get_json()] == ["indeed"]


# ===================================================================
# FR-067 — PATCH with partial updates
# ===================================================================


class TestPatchApplication:
    """FR-067: Partial update support for applications."""

    def test_update_status_only(self, app_client):
        """FR-067: PATCH with status only updates status, preserves notes."""
        client, db, _ = app_client
        app_id = insert_app(db)
        db.update_status(app_id, "applied", "Initial note")

        res = client.patch(
            f"/api/applications/{app_id}",
            json={"status": "interview"},
        )
        assert res.status_code == 200

        updated = db.get_application(app_id)
        assert updated.status == "interview"
        assert updated.notes == "Initial note"

    def test_update_notes_only(self, app_client):
        """FR-067: PATCH with notes only updates notes, preserves status."""
        client, db, _ = app_client
        app_id = insert_app(db, status="applied")

        res = client.patch(
            f"/api/applications/{app_id}",
            json={"notes": "Follow up next week"},
        )
        assert res.status_code == 200

        updated = db.get_application(app_id)
        assert updated.status == "applied"
        assert updated.notes == "Follow up next week"

    def test_update_both_status_and_notes(self, app_client):
        """FR-067: PATCH with both fields updates both."""
        client, db, _ = app_client
        app_id = insert_app(db)

        res = client.patch(
            f"/api/applications/{app_id}",
            json={"status": "offer", "notes": "Great news!"},
        )
        assert res.status_code == 200

        updated = db.get_application(app_id)
        assert updated.status == "offer"
        assert updated.notes == "Great news!"

    def test_patch_nonexistent_returns_404(self, app_client):
        """FR-067: PATCH on non-existent application returns 404."""
        client, _, _ = app_client
        res = client.patch(
            "/api/applications/9999",
            json={"status": "interview"},
        )
        assert res.status_code == 404

    def test_patch_empty_body_returns_400(self, app_client):
        """FR-067: PATCH with empty body returns 400."""
        client, db, _ = app_client
        insert_app(db)
        res = client.patch(
            "/api/applications/1",
            data="",
            content_type="application/json",
        )
        assert res.status_code == 400


# ===================================================================
# FR-075 — Job Description Storage
# ===================================================================


class TestJobDescriptionEndpoint:
    """FR-075: GET /api/applications/:id/description serves saved JD."""

    def test_get_description_returns_html(self, app_client):
        """Returns HTML file when description_path exists."""
        client, db, tmp_path = app_client
        desc_dir = tmp_path / "profile" / "job_descriptions"
        desc_dir.mkdir(parents=True, exist_ok=True)
        desc_file = desc_dir / "test_jd.html"
        desc_file.write_text("<html><body>Job Description</body></html>", encoding="utf-8")

        app_id = insert_app(db, description_path=str(desc_file))

        res = client.get(f"/api/applications/{app_id}/description")
        assert res.status_code == 200
        assert b"Job Description" in res.data
        # The saved page comes from outside: it must not run as the app (#205).
        assert res.headers["Content-Security-Policy"] == "sandbox"

    def test_get_description_returns_404_when_no_path(self, app_client):
        """Returns 404 when description_path is None."""
        client, db, _ = app_client
        app_id = insert_app(db, description_path=None)

        res = client.get(f"/api/applications/{app_id}/description")
        assert res.status_code == 404
        assert "not found" in res.get_json()["error"].lower()

    def test_get_description_returns_404_when_file_missing(self, app_client):
        """Returns 404 when description_path points to non-existent file."""
        client, db, _ = app_client
        app_id = insert_app(db, description_path="/nonexistent/path.html")

        res = client.get(f"/api/applications/{app_id}/description")
        assert res.status_code == 404

    def test_get_description_returns_404_for_unknown_app(self, app_client):
        """Returns 404 for non-existent application ID."""
        client, _, _ = app_client
        res = client.get("/api/applications/9999/description")
        assert res.status_code == 404


class TestJobDescriptionStorage:
    """FR-075: Job description saved as HTML during bot loop."""

    def test_description_path_stored_in_db(self, tmp_path):
        """description_path column is stored and retrieved."""
        db = Database(tmp_path / "test.db")
        app_id = db.save_application(
            external_id="jd1", platform="linkedin", job_title="Dev",
            company="Acme", location="NYC", salary="100k",
            apply_url="https://example.com", match_score=80,
            resume_path=None, cover_letter_path=None,
            cover_letter_text=None, status="applied",
            error_message=None, description_path="/path/to/desc.html",
        )
        app = db.get_application(app_id)
        assert app.description_path == "/path/to/desc.html"

    def test_description_path_defaults_to_none(self, tmp_path):
        """description_path defaults to None when not provided."""
        db = Database(tmp_path / "test.db")
        app_id = db.save_application(
            external_id="jd2", platform="indeed", job_title="Dev",
            company="BigCo", location="SF", salary=None,
            apply_url="https://example.com", match_score=70,
            resume_path=None, cover_letter_path=None,
            cover_letter_text=None, status="applied",
            error_message=None,
        )
        app = db.get_application(app_id)
        assert app.description_path is None

    def test_migration_adds_column_to_existing_db(self, tmp_path):
        """Migration adds description_path to a DB created without it."""
        import sqlite3
        db_path = tmp_path / "old.db"
        # Create old schema without description_path
        conn = sqlite3.connect(str(db_path))
        conn.executescript("""
            CREATE TABLE applications (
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
                status TEXT NOT NULL DEFAULT 'applied',
                error_message TEXT,
                applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                notes TEXT
            );
            CREATE TABLE feed_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                job_title TEXT,
                company TEXT,
                platform TEXT,
                message TEXT,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.close()

        # Opening with Database class triggers migration
        db = Database(db_path)
        # Should be able to insert with description_path
        app_id = db.save_application(
            external_id="migrated", platform="linkedin", job_title="Test",
            company="Co", location=None, salary=None,
            apply_url="https://example.com", match_score=50,
            resume_path=None, cover_letter_path=None,
            cover_letter_text=None, status="applied",
            error_message=None, description_path="/migrated/path.html",
        )
        app = db.get_application(app_id)
        assert app.description_path == "/migrated/path.html"
