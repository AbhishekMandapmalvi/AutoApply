"""Tests for BotConfig/LatexConfig defaults, and generate_documents skip_cover_letter.

Covers:
  - LatexConfig.template default
  - generate_documents skip_cover_letter parameter
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from config.settings import LatexConfig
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
    monkeypatch.setattr("routes.profile.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("routes.applications.get_data_dir", lambda: tmp_path)

    # Create required directory structure
    (tmp_path / "profile" / "experiences").mkdir(parents=True)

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
# TestConfigDefaults
# ---------------------------------------------------------------------------


class TestConfigDefaults:
    """Tests for LatexConfig default values."""

    def test_latex_config_template_default(self):
        """LatexConfig().template defaults to 'classic'."""
        config = LatexConfig()
        assert config.template == "classic"

# ---------------------------------------------------------------------------
# TestGenerateDocumentsSkipCL
# ---------------------------------------------------------------------------


class TestGenerateDocumentsSkipCL:
    """Tests for generate_documents with skip_cover_letter=True."""

    @staticmethod
    def _make_job():
        """Create a mock job object."""
        job = MagicMock()
        job.id = "job-123"
        job.raw.company = "TestCorp"
        job.raw.description = "We need a Python developer."
        return job

    @staticmethod
    def _make_profile():
        """Create a mock profile object."""
        profile = MagicMock()
        profile.full_name = "Jane Doe"
        profile.email = "jane@example.com"
        profile.phone_full = "+1555-0100"
        profile.location = "NYC, NY"
        profile.linkedin_url = "https://linkedin.com/in/janedoe"
        profile.portfolio_url = None
        profile.bio = "Experienced engineer."
        return profile

    @staticmethod
    def _make_llm_config():
        """Create a mock LLM config."""
        cfg = MagicMock()
        cfg.provider = "anthropic"
        cfg.api_key = "test-key-123"
        cfg.model = "claude-sonnet-4-20250514"
        return cfg

    def test_skip_cover_letter_returns_none_cl_path(self, tmp_path):
        """With skip_cover_letter=True, cl_path should be None."""
        from core.ai_engine import generate_documents

        job = self._make_job()
        profile = self._make_profile()
        llm_config = self._make_llm_config()

        resumes_dir = tmp_path / "resumes"
        cl_dir = tmp_path / "cover_letters"

        with patch("core.ai_engine.invoke_llm", return_value="# Jane Doe\n## Experience\n- Built APIs"), \
             patch("core.resume_renderer.render_resume_to_pdf"):
            resume_path, cl_path, version_meta = generate_documents(
                job=job,
                profile=profile,
                experience_dir=tmp_path / "experiences",
                output_dir_resumes=resumes_dir,
                output_dir_cover_letters=cl_dir,
                llm_config=llm_config,
                skip_cover_letter=True,
            )

        assert resume_path is not None
        assert cl_path is None

    def test_skip_cover_letter_no_llm_call_for_cl(self, tmp_path):
        """With skip_cover_letter=True, invoke_llm should be called only once (for resume)."""
        from core.ai_engine import generate_documents

        job = self._make_job()
        profile = self._make_profile()
        llm_config = self._make_llm_config()

        resumes_dir = tmp_path / "resumes"
        cl_dir = tmp_path / "cover_letters"

        with patch("core.ai_engine.invoke_llm", return_value="# Jane Doe\n## Experience\n- Built APIs") as mock_llm, \
             patch("core.resume_renderer.render_resume_to_pdf"):
            generate_documents(
                job=job,
                profile=profile,
                experience_dir=tmp_path / "experiences",
                output_dir_resumes=resumes_dir,
                output_dir_cover_letters=cl_dir,
                llm_config=llm_config,
                skip_cover_letter=True,
            )

        # Only one call for resume, none for cover letter
        assert mock_llm.call_count == 1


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
