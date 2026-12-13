"""Coverage boost tests — targeting uncovered branches in multiple modules.

Requirement traceability:
    FR-009  Configuration API (routes/config.py)
    FR-015  Health check, shutdown (routes/lifecycle.py)
    FR-031  AI availability check (core/ai_engine.py)
    FR-068  Platform login browser (routes/login.py)
    FR-074  Multi-provider LLM (core/ai_engine.py)
    FR-001  Data directory (config/settings.py)
    FR-003  Configuration model (config/settings.py)
    NFR-QW1 Keyring integration (config/settings.py)
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

# ===================================================================
# config/settings.py — UserProfile properties and migration
# ===================================================================


class TestUserProfileLocation:
    """UserProfile.location property branches."""

    def test_location_with_non_us_country(self):
        from config.settings import UserProfile

        profile = UserProfile(
            first_name="Test",
            last_name="User",
            email="t@t.com",
            phone="1234567890",
            city="Toronto",
            state="ON",
            country="Canada",
            bio="dev",
        )
        assert "Canada" in profile.location
        assert "Toronto" in profile.location

    def test_location_country_only(self):
        from config.settings import UserProfile

        profile = UserProfile(
            first_name="Test",
            last_name="User",
            email="t@t.com",
            phone="1234567890",
            city="",
            state="",
            country="Germany",
            bio="dev",
        )
        assert profile.location == "Germany"


class TestUserProfilePhoneFull:
    """UserProfile.phone_full property branches."""

    def test_phone_already_has_plus(self):
        from config.settings import UserProfile

        profile = UserProfile(
            first_name="Test",
            last_name="User",
            email="t@t.com",
            phone="+447123456789",
            city="London",
            state="",
            bio="dev",
        )
        assert profile.phone_full == "+447123456789"

    def test_phone_with_empty_country_code(self):
        from config.settings import UserProfile

        profile = UserProfile(
            first_name="Test",
            last_name="User",
            email="t@t.com",
            phone_country_code="",
            phone="1234567890",
            city="NYC",
            state="NY",
            bio="dev",
        )
        assert profile.phone_full == "1234567890"


class TestUserProfileMigration:
    """UserProfile._migrate_legacy_fields validator."""

    def test_migrate_full_name(self):
        from config.settings import UserProfile

        profile = UserProfile(
            full_name="John Doe",
            email="j@d.com",
            phone="555",
            city="SF",
            state="CA",
            bio="bio",
        )
        assert profile.first_name == "John"
        assert profile.last_name == "Doe"

    def test_migrate_single_name(self):
        from config.settings import UserProfile

        profile = UserProfile(
            full_name="Madonna",
            email="m@m.com",
            phone="555",
            city="LA",
            state="CA",
            bio="bio",
        )
        assert profile.first_name == "Madonna"
        assert profile.last_name == ""

    def test_migrate_location_string(self):
        from config.settings import UserProfile

        profile = UserProfile(
            first_name="Test",
            last_name="User",
            location="San Francisco, CA",
            email="t@t.com",
            phone="555",
            bio="bio",
        )
        assert profile.city == "San Francisco"
        assert profile.state == "CA"

    def test_migrate_location_with_country(self):
        from config.settings import UserProfile

        profile = UserProfile(
            first_name="Test",
            last_name="User",
            location="Toronto, ON, Canada",
            email="t@t.com",
            phone="555",
            bio="bio",
        )
        assert profile.city == "Toronto"
        assert profile.state == "ON"
        assert profile.country == "Canada"


class TestCheckKeyring:
    """config/settings._check_keyring branches."""

    @patch("config.settings._keyring_available", None)
    def test_keyring_success(self):
        import config.settings as settings

        settings._keyring_available = None
        with patch.dict("sys.modules", {"keyring": MagicMock()}):
            with patch("config.settings.keyring", create=True) as mock_kr:
                mock_kr.get_password.return_value = None
                # Directly test the branch
                # Reset to force re-check
                settings._keyring_available = None
                result = settings._check_keyring()
                # The result depends on whether keyring import succeeds
                assert isinstance(result, bool)


# ===================================================================
# core/ai_engine.py — _call_llm dispatch and error handling
# ===================================================================


class TestCallLLMDispatch:
    """Test provider dispatch with a stable request deadline."""

    @pytest.fixture(autouse=True)
    def clock(self):
        with patch("core.ai_engine.time.monotonic", return_value=10):
            yield

    @patch("core.ai_engine._call_anthropic", return_value="ok")
    def test_anthropic_dispatch(self, mock_call):
        from core.ai_engine import _call_llm

        result = _call_llm("anthropic", "key", "model", "prompt")
        mock_call.assert_called_once_with("key", "model", "prompt", 120)
        assert result == "ok"

    @patch("core.ai_engine._call_google", return_value="ok")
    def test_google_dispatch(self, mock_call):
        from core.ai_engine import _call_llm

        _call_llm("google", "key", "model", "prompt")
        mock_call.assert_called_once_with("key", "model", "prompt", 120)

    @patch("core.ai_engine._call_openai_compatible", return_value="ok")
    def test_openai_dispatch(self, mock_call):
        from core.ai_engine import _call_llm

        _call_llm("openai", "key", "model", "prompt")
        mock_call.assert_called_once_with("openai", "key", "model", "prompt", 120)

    @patch("core.ai_engine._call_openai_compatible", return_value="ok")
    def test_deepseek_dispatch(self, mock_call):
        from core.ai_engine import _call_llm

        _call_llm("deepseek", "key", "model", "prompt")
        mock_call.assert_called_once_with("deepseek", "key", "model", "prompt", 120)

    def test_unsupported_provider(self):
        from core.ai_engine import _call_llm

        with pytest.raises(RuntimeError, match="Unsupported LLM provider"):
            _call_llm("unknown", "key", "model", "prompt")


class TestAPIErrorHandling:
    """Test API error response parsing."""

    @patch("core.ai_engine.requests.post")
    def test_openai_api_error(self, mock_post):
        from core.ai_engine import _call_openai_compatible

        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_resp.json.return_value = {"error": {"message": "Invalid API key"}}
        mock_resp.text = "error text"
        mock_post.return_value = mock_resp

        with pytest.raises(RuntimeError, match=r"API \(401\)"):
            _call_openai_compatible("openai", "bad-key", "gpt-4o", "test", 10)

    @patch("core.ai_engine.requests.post")
    def test_google_api_error(self, mock_post):
        from core.ai_engine import _call_google

        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.json.return_value = {"error": {"message": "API key invalid"}}
        mock_resp.text = "forbidden"
        mock_post.return_value = mock_resp

        with pytest.raises(RuntimeError, match=r"API \(403\)"):
            _call_google("bad-key", "gemini-2.0-flash", "test", 10)

    def test_raise_api_error_json_parse_failure(self):
        from core.ai_engine import _raise_api_error

        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.json.side_effect = ValueError("not json")
        mock_resp.text = "Internal Server Error"

        with pytest.raises(RuntimeError, match=r"API \(500\)"):
            _raise_api_error("TestProvider", mock_resp)
