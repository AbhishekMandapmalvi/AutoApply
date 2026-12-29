"""Unit tests for core.portal_auth and bot.state login gate.

Tests: FR-087 (login detection), FR-089 (browser handoff login gate),
       removal of stored portal credentials (#122).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bot.state import BotState
from core.portal_auth import PortalAuthManager
from db.database import Database

# ---------------------------------------------------------------------------
# Domain extraction (FR-086)
# ---------------------------------------------------------------------------


class TestExtractDomain:
    def test_workday_subdomain(self):
        url = "https://adobe.myworkdayjobs.com/en-us/job/12345"
        assert PortalAuthManager.extract_domain(url) == "adobe.myworkdayjobs.com"

    def test_greenhouse_shared_domain(self):
        url = "https://boards.greenhouse.io/stripe/jobs/12345"
        assert PortalAuthManager.extract_domain(url) == "boards.greenhouse.io/stripe"

    def test_lever_shared_domain(self):
        url = "https://jobs.lever.co/openai/abc-123"
        assert PortalAuthManager.extract_domain(url) == "jobs.lever.co/openai"

    def test_ashby_shared_domain(self):
        url = "https://jobs.ashbyhq.com/ramp/def-456"
        assert PortalAuthManager.extract_domain(url) == "jobs.ashbyhq.com/ramp"

    def test_custom_career_site(self):
        url = "https://careers.google.com/apply?id=123"
        assert PortalAuthManager.extract_domain(url) == "careers.google.com"

    def test_greenhouse_no_path(self):
        url = "https://boards.greenhouse.io/"
        # No company path segment, falls back to hostname
        assert PortalAuthManager.extract_domain(url) == "boards.greenhouse.io"

    def test_empty_url(self):
        assert PortalAuthManager.extract_domain("") == ""

    def test_case_insensitive(self):
        url = "https://BOARDS.GREENHOUSE.IO/Stripe/jobs/123"
        assert PortalAuthManager.extract_domain(url) == "boards.greenhouse.io/stripe"


# ---------------------------------------------------------------------------
# Login detection (FR-087)
# ---------------------------------------------------------------------------


class TestDetectLoginWall:
    def test_url_with_login_path(self):
        page = MagicMock()
        page.url = "https://example.com/login?next=/apply"
        result = PortalAuthManager.detect_login_wall(page)
        assert result is True

    def test_url_with_signin_path(self):
        page = MagicMock()
        page.url = "https://example.com/signin"
        result = PortalAuthManager.detect_login_wall(page)
        assert result is True

    def test_url_with_sso_path(self):
        page = MagicMock()
        page.url = "https://example.com/sso/callback"
        result = PortalAuthManager.detect_login_wall(page)
        assert result is True

    def test_url_with_auth_path(self):
        page = MagicMock()
        page.url = "https://example.com/auth/login"
        result = PortalAuthManager.detect_login_wall(page)
        assert result is True

    def test_no_login_url_checks_dom(self):
        page = MagicMock()
        page.url = "https://example.com/jobs/apply"
        page.query_selector.return_value = None
        result = PortalAuthManager.detect_login_wall(page)
        assert result is False

    def test_dom_password_field_detected(self):
        page = MagicMock()
        page.url = "https://example.com/apply"
        # First call (password field) returns a mock element
        pw_el = MagicMock()
        page.query_selector.side_effect = [pw_el, None, None, None, None]
        result = PortalAuthManager.detect_login_wall(page)
        assert result is True

    def test_dom_workday_signin(self):
        page = MagicMock()
        page.url = "https://company.myworkdayjobs.com/apply"
        # First 3 selectors return None, Workday selector returns element
        page.query_selector.side_effect = [None, None, None, MagicMock(), None]
        result = PortalAuthManager.detect_login_wall(page)
        assert result is True

    def test_login_word_inside_a_segment_is_not_a_wall(self):
        page = MagicMock()
        page.url = "https://example.com/job/author-of-authentic-docs"
        page.query_selector.return_value = None
        assert PortalAuthManager.detect_login_wall(page) is False

    def test_url_error_handled_gracefully(self):
        page = MagicMock()
        page.url = None  # Will cause urlparse to fail
        page.query_selector.return_value = None
        # Should not crash
        result = PortalAuthManager.detect_login_wall(page)
        assert result is False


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
    Database(path).save_feed_event("FOUND", "Engineer", "Acme", "lever", "kept")
    conn = sqlite3.connect(path)
    with conn:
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


# ---------------------------------------------------------------------------
# Sign-in is reported, never attempted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("platform", ["lever", "workday"])
def test_login_wall_reports_sign_in_needed_without_typing(platform):
    from bot.bot import _apply_to_job

    page = MagicMock()
    page.url = f"https://portal.example/{platform}/login"
    scored = SimpleNamespace(raw=SimpleNamespace(
        apply_url=page.url, platform=platform,
    ))

    result = _apply_to_job(scored, None, "", MagicMock(), page)

    assert result.success is False
    assert result.login_required is True
    assert result.manual_required is True
    assert "Sign-in needed at portal.example" in result.error_message
    page.query_selector.return_value.type.assert_not_called()
    page.query_selector.return_value.fill.assert_not_called()


# ---------------------------------------------------------------------------
# Login gate in BotState (FR-089)
# ---------------------------------------------------------------------------


class TestLoginGate:
    def test_begin_and_wait_for_login(self):
        state = BotState()
        state.start()

        state.begin_login_gate("example.com", "generic", "https://example.com/login")
        assert state.awaiting_login is True
        assert state.login_context is not None
        assert state.login_context["domain"] == "example.com"

        # Simulate user responding in another thread
        def respond():
            time.sleep(0.05)
            state.set_login_decision("done")

        t = threading.Thread(target=respond)
        t.start()

        decision = state.wait_for_login()
        assert decision == "done"
        assert state.awaiting_login is False
        t.join()

    def test_login_gate_skip(self):
        state = BotState()
        state.start()
        state.begin_login_gate("example.com", "generic", "https://example.com/login")

        def respond():
            time.sleep(0.05)
            state.set_login_decision("skip")

        t = threading.Thread(target=respond)
        t.start()

        decision = state.wait_for_login()
        assert decision == "skip"
        t.join()

    def test_login_gate_stop_unblocks(self):
        state = BotState()
        state.start()
        state.begin_login_gate("example.com", "generic", "https://example.com/login")

        def stop():
            time.sleep(0.05)
            state.stop()

        t = threading.Thread(target=stop)
        t.start()

        decision = state.wait_for_login()
        assert decision == "stop"
        t.join()

    def test_status_dict_includes_login(self):
        state = BotState()
        state.start()
        status = state.get_status_dict()
        assert status["awaiting_login"] is False
        assert status["login_context"] is None

        state.begin_login_gate("example.com", "generic", "https://example.com/login")
        status = state.get_status_dict()
        assert status["awaiting_login"] is True
        assert status["login_context"]["domain"] == "example.com"


# ---------------------------------------------------------------------------
# ApplyResult login_required fields
# ---------------------------------------------------------------------------


class TestApplyResultLoginFields:
    def test_login_required_defaults(self):
        from bot.apply.base import ApplyResult

        result = ApplyResult(success=False)
        assert result.login_required is False
        assert result.login_domain is None
        assert result.login_portal_type is None

    def test_login_required_set(self):
        from bot.apply.base import ApplyResult

        result = ApplyResult(
            success=False,
            login_required=True,
            login_domain="example.com",
            login_portal_type="workday",
        )
        assert result.login_required is True
        assert result.login_domain == "example.com"
        assert result.login_portal_type == "workday"


# ---------------------------------------------------------------------------
# Detect portal type
# ---------------------------------------------------------------------------


class TestDetectPortalType:
    def test_workday(self):
        url = "https://company.myworkdayjobs.com/apply"
        assert PortalAuthManager.detect_portal_type(url) in ("workday", "generic")

    def test_generic_fallback(self):
        url = "https://unknown-careers.example.com/jobs"
        assert PortalAuthManager.detect_portal_type(url) == "generic"
