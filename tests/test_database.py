"""Test the SQLite storage used by the assisted workflow."""

import pytest

from db.database import Database


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "test.db")


def insert_sample(db):
    with db._connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO applications (
                external_id, platform, job_title, company, apply_url, match_score, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("job1", "greenhouse", "Engineer", "Acme", "https://example.com", 85, "saved"),
        )
        return cursor.lastrowid


def test_update_status(db):
    application_id = insert_sample(db)

    db.update_status(application_id, "interview", notes="Went well")

    with db._connect() as conn:
        row = conn.execute(
            "SELECT status, notes FROM applications WHERE id = ?",
            (application_id,),
        ).fetchone()
    assert tuple(row) == ("interview", "Went well")




def test_existing_knowledge_base_remains_readable_for_profile_suggestions(db):
    with db._connect() as conn:
        role = conn.execute(
            "INSERT INTO roles (title, company) VALUES (?, ?)",
            ("Engineer", "Acme"),
        )
        conn.executemany(
            "INSERT INTO knowledge_base (category, text, role_id, is_active) VALUES (?, ?, ?, ?)",
            [
                ("experience", "Maintained internal tools", role.lastrowid, 1),
                ("experience", "Previously archived fact", role.lastrowid, 0),
            ],
        )

    reopened = Database(db.db_path)
    assert [entry["text"] for entry in reopened.get_kb_entries()] == ["Maintained internal tools"]
    assert [role["title"] for role in reopened.get_roles()] == ["Engineer"]
    with reopened._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_base").fetchone()[0] == 2


class TestSchema:
    """AC-004-1: Database initialisation creates the expected schema."""

    def test_init_creates_tables(self, db: Database):
        """Verify both applications and feed_events tables exist after init."""
        # Arrange — db fixture already called __init__ / init_schema
        # Act
        with db._connect() as conn:
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        # Assert
        assert "applications" in tables
        assert "feed_events" in tables
        assert "discovered_jobs" in tables
        assert "assisted_resumes" in tables

    def test_init_creates_indexes(self, db: Database):
        """Verify the dedup, status, and applied_at indexes exist."""
        # Arrange — schema applied during fixture creation
        # Act
        with db._connect() as conn:
            indexes = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
        # Assert
        assert "idx_dedup" in indexes
        assert "idx_status" in indexes
        assert "idx_applied_at" in indexes

class TestFeedEvents:
    """AC-004-8 / AC-004-9: Saving and retrieving activity feed events."""

    def test_save_feed_event_returns_id(self, db: Database):
        """AC-004-8: save_feed_event returns a positive integer id."""
        # Arrange / Act
        eid = db.save_feed_event(
            event_type="applied",
            job_title="Eng",
            company="Acme",
            platform="linkedin",
            message="Applied successfully",
        )
        # Assert
        assert isinstance(eid, int)
        assert eid > 0

    def test_get_feed_events_ordered_desc(self, db: Database):
        """AC-004-9: Events are returned newest-first (created_at DESC)."""
        # Arrange — insert with controlled timestamps via raw SQL
        with db._connect() as conn:
            for ts in ["2025-01-01 10:00:00", "2025-06-15 10:00:00", "2025-03-10 10:00:00"]:
                conn.execute(
                    "INSERT INTO feed_events (event_type, message, created_at) VALUES (?, ?, ?)",
                    ("info", f"msg-{ts}", ts),
                )
        # Act
        events = db.get_feed_events()
        dates = [e.created_at for e in events]
        # Assert
        assert dates == sorted(dates, reverse=True)

    def test_get_feed_events_respects_limit(self, db: Database):
        """AC-004-9: The limit parameter caps the number of returned events."""
        # Arrange
        for i in range(10):
            db.save_feed_event(event_type="info", message=f"event-{i}")
        # Act
        events = db.get_feed_events(limit=3)
        # Assert
        assert len(events) == 3

class TestSQLiteWALMode:
    """D-5: SQLite WAL journal mode and busy timeout."""

    def test_wal_mode_enabled(self, db: Database):
        """D-5: Database connections use WAL journal mode.  # AC-D5.1"""
        with db._connect() as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert mode.lower() == "wal"

    def test_busy_timeout_set(self, db: Database):
        """D-5: Database connections set busy_timeout=5000.  # AC-D5.2"""
        with db._connect() as conn:
            timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
            assert timeout == 5000

    def test_concurrent_reads_with_wal(self, db: Database):
        """D-5: WAL allows concurrent reads while writing.  # AC-D5.3"""
        insert_sample(db)
        # Open two connections simultaneously — WAL allows this
        conn1 = db._connect()
        conn2 = db._connect()
        try:
            rows1 = conn1.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
            rows2 = conn2.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
            assert rows1 == rows2 == 1
        finally:
            conn1.close()
            conn2.close()
