"""Removal of portal credentials stored by earlier versions (#122)."""

from __future__ import annotations

import json
import sqlite3
import sys

from db.database import Database

# ---------------------------------------------------------------------------
# Purge of credentials stored by earlier versions
# ---------------------------------------------------------------------------

OLD_TABLE = """
CREATE TABLE portal_credentials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL UNIQUE,
    portal_type TEXT NOT NULL,
    username TEXT NOT NULL,
    password_hash TEXT,
    has_keyring_password INTEGER NOT NULL DEFAULT 0,
    notes TEXT
)
"""


class FakeKeyring:
    """In-memory stand-in for the ``keyring`` module."""

    def __init__(self, entries, broken=False):
        self.entries = dict(entries)
        self.broken = broken

    def get_password(self, service, name):
        if self.broken:
            raise RuntimeError("keyring locked")
        return self.entries.get((service, name))

    def delete_password(self, service, name):
        del self.entries[(service, name)]


def _old_database(tmp_path):
    """A database as the previous version left it, holding credentials."""
    path = tmp_path / "old.db"
    Database(path)
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("INSERT INTO feed_events (event_type, message) VALUES ('FOUND', 'kept')")
        conn.execute(OLD_TABLE)
        conn.executemany(
            "INSERT INTO portal_credentials (domain, portal_type, username, "
            "password_hash, has_keyring_password) VALUES (?, 'generic', ?, ?, ?)",
            [("a.example", "user-a", "", 1),
             ("b.example", "user-b", "plaintext-secret-b", 0)],
        )
    conn.close()
    return path


def _query(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


ENTRIES = {
    ("autoapply", "llm_api_key"): "key",
    ("autoapply", "portal_a.example"): "secret-a",
    ("autoapply", "portal_unrelated.example"): "not in the table",
    ("other", "portal_a.example"): "other service",
}


class TestPurgePortalCredentials:
    def test_removes_rows_and_only_their_keyring_entries(self, tmp_path, monkeypatch):
        path = _old_database(tmp_path)
        fake = FakeKeyring(ENTRIES)
        monkeypatch.setitem(sys.modules, "keyring", fake)

        Database(path)
        Database(path)  # safe to run twice

        assert _query(path, "SELECT * FROM portal_credentials") == []
        assert _query(path, "SELECT message FROM feed_events") == [("kept",)]
        expected = dict(ENTRIES)
        del expected[("autoapply", "portal_a.example")]
        assert fake.entries == expected
        for file in tmp_path.glob("old.db*"):
            assert b"plaintext-secret-b" not in file.read_bytes()

    def test_keyring_unavailable_logs_and_retries_later(
        self, tmp_path, monkeypatch, caplog,
    ):
        path = _old_database(tmp_path)
        fake = FakeKeyring(ENTRIES, broken=True)
        monkeypatch.setitem(sys.modules, "keyring", fake)

        Database(path)

        assert "not removed" in caplog.text
        assert _query(
            path,
            "SELECT domain, username, password_hash FROM portal_credentials",
        ) == [("a.example", "", None)]
        assert fake.entries == ENTRIES

        fake.broken = False
        Database(path)
        assert _query(path, "SELECT * FROM portal_credentials") == []
        assert ("autoapply", "portal_a.example") not in fake.entries

    def test_new_database_has_no_credential_table(self, tmp_path):
        Database(tmp_path / "new.db")
        assert _query(
            tmp_path / "new.db",
            "SELECT name FROM sqlite_master WHERE name = 'portal_credentials'",
        ) == []


def test_load_config_drops_workday_password(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(settings, "_keyring_available", False)
    profile = dict.fromkeys(
        ["first_name", "last_name", "email", "phone", "city", "state", "bio"], "x",
    )
    profile["screening_answers"] = {"workday_password": "old", "gender": "x"}
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "profile": profile,
        "search_criteria": {"job_titles": [], "locations": []},
    }), encoding="utf-8")

    config = settings.load_config()

    assert config.profile.screening_answers == {"gender": "x"}
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["profile"]["screening_answers"] == {"gender": "x"}
