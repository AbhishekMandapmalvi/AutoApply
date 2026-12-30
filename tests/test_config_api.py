"""Tests for PUT /api/config with retired job sources."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from db.database import Database

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config_payload() -> dict:
    """Return a minimal valid AppConfig payload."""
    return {
        "profile": {
            "first_name": "Test",
            "last_name": "User",
            "email": "test@example.com",
            "phone": "555-0100",
            "city": "NYC",
            "state": "NY",
            "bio": "A test user",
        },
        "search_criteria": {
            "job_titles": ["Engineer"],
            "locations": ["NYC"],
        },
        "bot": {},
    }


def _write_config(tmp_path: Path, extra: dict | None = None) -> None:
    """Write a minimal config.json to tmp_path, optionally merging extra keys."""
    payload = _make_config_payload()
    if extra:
        for key, value in extra.items():
            if key in payload and isinstance(payload[key], dict) and isinstance(value, dict):
                payload[key].update(value)
            else:
                payload[key] = value
    (tmp_path / "config.json").write_text(json.dumps(payload), encoding="utf-8")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    """Yield (test_client, tmp_path) with all paths redirected to tmp_path."""
    monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("app.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("routes.applications.get_data_dir", lambda: tmp_path)

    # Create required directory structure

    # Write a minimal config
    _write_config(tmp_path)

    # Re-initialise database in the tmp location
    test_db = Database(tmp_path / "test.db")
    monkeypatch.setattr("app.db", test_db)
    monkeypatch.setattr("app_state.db", test_db)

    from app import app

    app.config["TESTING"] = True
    return app.test_client(), tmp_path


# ---------------------------------------------------------------------------
# Retired job sources
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name,label", [("linkedin", "LinkedIn"), ("Indeed", "Indeed")])
def test_put_config_rejects_retired_source(app_client, name, label):
    client, tmp_path = app_client
    before = (tmp_path / "config.json").read_text(encoding="utf-8")

    resp = client.put("/api/config", json={"bot": {"enabled_platforms": [name]}})

    assert resp.status_code == 400
    assert label in resp.get_json()["error"]
    assert (tmp_path / "config.json").read_text(encoding="utf-8") == before
