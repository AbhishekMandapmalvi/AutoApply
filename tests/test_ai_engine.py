"""AI provider availability, invocation, and retry tests."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from core.ai_engine import (
    MAX_RETRIES,
    RETRY_BASE_DELAY,
    _call_anthropic,
    _call_google,
    _call_llm,
    _call_openai_compatible,
    check_ai_available,
    invoke_llm,
    validate_api_key,
)

# ===================================================================
# FR-031 — AI Availability Check
# ===================================================================


class TestCheckAIAvailable:
    """FR-031: Detect whether an AI provider is configured."""

    # Validates AC-031-1
    def test_available_when_key_configured(self):
        """AC-031-1: Provider and API key set -> True."""
        llm = SimpleNamespace(provider="anthropic", api_key="sk-test-123")
        assert check_ai_available(llm) is True

    # Validates AC-031-2
    def test_unavailable_when_no_key(self):
        """AC-031-2: Empty API key -> False."""
        llm = SimpleNamespace(provider="anthropic", api_key="")
        assert check_ai_available(llm) is False

    def test_unavailable_when_no_provider(self):
        """No provider set -> False."""
        llm = SimpleNamespace(provider="", api_key="sk-test")
        assert check_ai_available(llm) is False

    # Validates AC-031-3
    def test_unavailable_when_none(self):
        """AC-031-3: None config -> False."""
        assert check_ai_available(None) is False


# ===================================================================
# FR-032 — LLM Invocation
# ===================================================================


class TestInvokeLLM:
    """FR-032: Invoke LLM API for text generation."""

    # Validates AC-032-1
    def test_returns_text_on_success(self):
        """AC-032-1: Successful API call returns text."""
        llm = SimpleNamespace(provider="anthropic", api_key="sk-test", model="")
        with patch("core.ai_engine._call_llm", return_value="Generated text"):
            result = invoke_llm("test prompt", llm)
            assert result == "Generated text"

    # Validates AC-032-2
    def test_raises_when_no_config(self):
        """AC-032-2: No config -> RuntimeError."""
        with pytest.raises(RuntimeError, match="No AI provider"):
            invoke_llm("test", None)

    # Validates AC-032-3
    def test_raises_when_no_api_key(self):
        """AC-032-3: Empty API key -> RuntimeError."""
        llm = SimpleNamespace(provider="anthropic", api_key="", model="")
        with pytest.raises(RuntimeError, match="No AI provider"):
            invoke_llm("test", llm)

    def test_uses_default_model_when_empty(self):
        """Uses provider default model when model field is empty."""
        llm = SimpleNamespace(provider="openai", api_key="sk-test", model="")
        with patch("core.ai_engine._call_llm", return_value="ok") as mock:
            invoke_llm("test", llm)
            mock.assert_called_once_with("openai", "sk-test", "gpt-6.1-sol", "test", 120,
                endpoint="", protocol="auto", max_output_tokens=8192, test_request=False,
                response_format=None, retries=0)


# ===================================================================
# FR-032b — Provider-Specific API Calls
# ===================================================================


class TestAnthropicCall:
    """Test Anthropic API call."""

    def test_success(self):
        """Anthropic returns content[0].text."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "content": [{"text": "  Resume text  "}]
        }
        with patch("core.ai_engine.requests.post", return_value=mock_resp):
            result = _call_anthropic("sk-test", "claude-sonnet-4-20250514", "prompt", 30)
            assert result == "Resume text"

    def test_error(self):
        """Anthropic error raises RuntimeError."""
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_resp.json.return_value = {"error": {"message": "Invalid key"}}
        mock_resp.text = "Invalid key"
        with patch("core.ai_engine.requests.post", return_value=mock_resp):
            with pytest.raises(RuntimeError, match="Anthropic"):
                _call_anthropic("bad-key", "model", "prompt", 30)


class TestOpenAICompatibleCall:
    """Test OpenAI-compatible API call (OpenAI and DeepSeek)."""

    def test_success(self):
        """OpenAI returns choices[0].message.content."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "  Cover letter  "}}]
        }
        with patch("core.ai_engine.requests.post", return_value=mock_resp):
            result = _call_openai_compatible("openai", "sk-test", "gpt-4o", "prompt", 30,
                endpoint="https://api.openai.com/v1/chat/completions")
            assert result == "Cover letter"

    def test_deepseek(self):
        """DeepSeek uses same format as OpenAI."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "result"}}]
        }
        with patch("core.ai_engine.requests.post", return_value=mock_resp) as mock_post:
            _call_openai_compatible("deepseek", "sk-test", "deepseek-chat", "p", 30)
            call_url = mock_post.call_args[0][0]
            assert "deepseek.com" in call_url


class TestGoogleCall:
    """Test Google Gemini API call."""

    def test_success(self):
        """Google returns candidates[0].content.parts[0].text."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "  Generated  "}]}}]
        }
        with patch("core.ai_engine.requests.post", return_value=mock_resp):
            result = _call_google("key", "gemini-2.0-flash", "prompt", 30)
            assert result == "Generated"


class TestValidateAPIKey:
    """Test API key validation."""

    def test_valid_key(self):
        """Valid key returns True."""
        with patch("core.ai_engine._call_llm", return_value="OK"):
            assert validate_api_key("anthropic", "sk-valid") is True

    def test_invalid_key(self):
        """Invalid key returns False."""
        with patch("core.ai_engine._call_llm", side_effect=RuntimeError("401")):
            assert validate_api_key("anthropic", "bad-key") is False


# ===================================================================
# D-6 — LLM Retry with Exponential Backoff
# ===================================================================


class TestLLMRetry:
    """D-6: LLM API calls retry on transient errors with exponential backoff."""

    def test_retry_on_500_then_succeed(self):
        """D-6: Retries on 500 error and succeeds on second attempt.  # AC-D6.1"""
        mock_resp_500 = MagicMock()
        mock_resp_500.status_code = 500
        mock_resp_500.text = "Internal Server Error"
        mock_resp_500.json.return_value = {"error": {"message": "server error"}}

        mock_resp_ok = MagicMock()
        mock_resp_ok.status_code = 200
        mock_resp_ok.json.return_value = {
            "content": [{"text": "success"}],
        }

        with patch("core.ai_engine.requests.post", side_effect=[mock_resp_500, mock_resp_ok]), \
             patch("core.ai_engine.time.sleep") as mock_sleep:
            result = _call_llm("anthropic", "key", "model", "test")
            assert result == "success"
            mock_sleep.assert_called_once_with(RETRY_BASE_DELAY)

    def test_retry_on_429_rate_limit(self):
        """D-6: Retries on 429 rate limit.  # AC-D6.2"""
        mock_resp_429 = MagicMock()
        mock_resp_429.status_code = 429
        mock_resp_429.text = "Rate limited"
        mock_resp_429.json.return_value = {"error": {"message": "rate limited"}}

        mock_resp_ok = MagicMock()
        mock_resp_ok.status_code = 200
        mock_resp_ok.json.return_value = {
            "content": [{"text": "ok"}],
        }

        with patch("core.ai_engine.requests.post", side_effect=[mock_resp_429, mock_resp_ok]), \
             patch("core.ai_engine.time.sleep"):
            result = _call_llm("anthropic", "key", "model", "test")
            assert result == "ok"

    def test_no_retry_on_401(self):
        """D-6: Does not retry on 401 auth error.  # AC-D6.3"""
        mock_resp = MagicMock()
        mock_resp.status_code = 401
        mock_resp.text = "Unauthorized"
        mock_resp.json.return_value = {"error": {"message": "invalid key"}}

        with patch("core.ai_engine.requests.post", return_value=mock_resp), \
             patch("core.ai_engine.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError, match="401"):
                _call_llm("anthropic", "key", "model", "test")
            mock_sleep.assert_not_called()

    def test_no_retry_on_400(self):
        """D-6: Does not retry on 400 client error.  # AC-D6.4"""
        mock_resp = MagicMock()
        mock_resp.status_code = 400
        mock_resp.text = "Bad Request"
        mock_resp.json.return_value = {"error": {"message": "bad request"}}

        with patch("core.ai_engine.requests.post", return_value=mock_resp), \
             patch("core.ai_engine.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError, match="400"):
                _call_llm("openai", "key", "model", "test")
            mock_sleep.assert_not_called()

    def test_retry_on_connection_error(self):
        """D-6: Retries on network connection error.  # AC-D6.5"""
        import requests as req

        mock_resp_ok = MagicMock()
        mock_resp_ok.status_code = 200
        mock_resp_ok.json.return_value = {
            "content": [{"text": "recovered"}],
        }

        with patch("core.ai_engine.requests.post",
                    side_effect=[req.ConnectionError("network down"), mock_resp_ok]), \
             patch("core.ai_engine.time.sleep"):
            result = _call_llm("anthropic", "key", "model", "test")
            assert result == "recovered"

    def test_retry_on_timeout(self):
        """D-6: Retries on request timeout.  # AC-D6.6"""
        import requests as req

        mock_resp_ok = MagicMock()
        mock_resp_ok.status_code = 200
        mock_resp_ok.json.return_value = {
            "choices": [{"message": {"content": "done"}}],
        }

        with patch("core.ai_engine.requests.post",
                    side_effect=[req.Timeout("timed out"), mock_resp_ok]), \
             patch("core.ai_engine.time.sleep"):
            result = _call_llm("openai", "key", "model", "test", endpoint="https://api.openai.com/v1/chat/completions")
            assert result == "done"

    def test_exponential_backoff_delays(self):
        """D-6: Sleep delays double on each retry (1s, 2s, 4s).  # AC-D6.7"""
        mock_resp_500 = MagicMock()
        mock_resp_500.status_code = 500
        mock_resp_500.text = "error"
        mock_resp_500.json.return_value = {"error": {"message": "fail"}}

        with patch("core.ai_engine.requests.post", return_value=mock_resp_500), \
             patch("core.ai_engine.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError, match="500"):
                _call_llm("anthropic", "key", "model", "test")
            assert mock_sleep.call_count == MAX_RETRIES
            delays = [call.args[0] for call in mock_sleep.call_args_list]
            assert delays == [1.0, 2.0, 4.0]

    def test_unsupported_provider_no_retry(self):
        """D-6: Unsupported provider raises immediately without retry.  # AC-D6.8"""
        with patch("core.ai_engine.time.sleep") as mock_sleep:
            with pytest.raises(RuntimeError, match="Unsupported"):
                _call_llm("unknown", "key", "model", "test")
            mock_sleep.assert_not_called()

    def test_max_retries_constant(self):
        """D-6: MAX_RETRIES is 3.  # AC-D6.9"""
        assert MAX_RETRIES == 3
