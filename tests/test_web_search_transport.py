"""Exercise the OpenAI web-search request and grounded source parsing."""

from unittest.mock import Mock

import pytest

from config.ai_destination import API_ENDPOINTS
from config.settings import LLMConfig
from core.ai_engine import (
    AIProviderError,
    invoke_web_search,
    web_search_available,
)

FORMAT = {
    "type": "json_schema",
    "name": "jobs",
    "strict": True,
    "schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
}
POSTED = "https://jobs.example.com/eng/123?ref=site"
CITED = "https://example.org/jobs/456"
RESULT = '{"url": "https://inventado.example/jobs/123"}'


def mock_response(monkeypatch, output, *, status="completed", http_status=200):
    response = Mock(status_code=http_status, headers={})
    response.json.return_value = {"status": status, "output": output}
    post = Mock(return_value=response)
    monkeypatch.setattr("core.ai_engine._post", post)
    return post


def search_call(*urls, status="completed", kind="search"):
    return {
        "type": "web_search_call",
        "status": status,
        "action": {"type": kind, "sources": [{"type": "url", "url": url} for url in urls]},
    }


def message(*annotations, text=RESULT, kind="output_text"):
    return {
        "type": "message",
        "status": "completed",
        "content": [{"type": kind, "text": text, "annotations": list(annotations)}],
    }


@pytest.fixture
def config(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return LLMConfig(provider="openai", api_key="fixture-secret")


def test_web_search_uses_the_official_endpoint_and_only_reports_tool_sources(config, monkeypatch):
    post = mock_response(
        monkeypatch,
        [
            search_call(POSTED, "https://br.linkedin.com/jobs/123", "http://example.com/job"),
            search_call("https://example.org/not-searched", status="failed"),
            message(
                {"type": "url_citation", "url": CITED},
                {"type": "url_citation", "url": "https://br.jooble.org./job/777"},
                {"type": "url_citation", "url": "https://fake@example.org/job"},
                {"type": "other_annotation", "url": "https://example.org/unrelated"},
            ),
        ],
    )
    assert invoke_web_search(config, "busque vagas reais", response_format=FORMAT) == (
        RESULT,
        {POSTED, CITED},
    )

    args, kwargs = post.call_args
    assert args == (API_ENDPOINTS["openai"],)
    assert kwargs["headers"]["Authorization"] == "Bearer fixture-secret"
    assert kwargs["timeout"] == 75
    body = kwargs["json"]
    assert body["tool_choice"] == "required" and body["max_tool_calls"] == 6
    assert body["include"] == ["web_search_call.action.sources"]
    assert body["text"] == {"format": FORMAT}
    assert body["store"] is False
    assert body["tools"][0]["type"] == "web_search"
    assert body["tools"][0]["external_web_access"] is True
    assert "linkedin.com" in body["tools"][0]["filters"]["blocked_domains"]
    assert "jooble.org" in body["tools"][0]["filters"]["blocked_domains"]
    post.assert_called_once()


@pytest.mark.parametrize(
    ("status", "output", "category"),
    [
        ("completed", [message()], "search_not_run"),
        ("completed", [search_call(status="failed"), message()], "search_not_run"),
        ("completed", [search_call(kind="open_page"), message()], "search_not_run"),
        ("completed", [search_call(), message(kind="refusal")], "refusal"),
        ("completed", [search_call()], "empty_response"),
        ("completed", {}, "invalid_response"),
        ("incomplete", [search_call(), message()], "output_limit"),
        ("failed", [search_call(), message()], "provider"),
    ],
)
def test_web_search_rejects_incompatible_or_ungrounded_response(
    config, monkeypatch, status, output, category
):
    mock_response(monkeypatch, output, status=status)
    with pytest.raises(AIProviderError) as error:
        invoke_web_search(config, "busque vagas", response_format=FORMAT)
    assert error.value.details["category"] == category


def test_web_search_accepts_empty_grounded_result_and_uses_environment_key(monkeypatch, config):
    config.api_key = ""
    assert not web_search_available(config)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-environment")
    assert web_search_available(config)
    post = mock_response(monkeypatch, [search_call(), message(text='{"jobs": []}')])
    assert invoke_web_search(config, "busque vagas", response_format=FORMAT) == ('{"jobs": []}', set())
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer fixture-environment"


@pytest.mark.parametrize(
    "config",
    [
        LLMConfig(provider="google", api_key="fake"),
        LLMConfig(provider="openai", api_key="fake", protocol="chat_completions"),
        LLMConfig(provider="openai", api_key="fake", endpoint="https://third-party.example/v1/responses"),
    ],
)
def test_web_search_rejects_other_providers_protocols_and_destinations(monkeypatch, config):
    post = Mock()
    monkeypatch.setattr("core.ai_engine._post", post)
    assert not web_search_available(config)
    with pytest.raises(AIProviderError) as error:
        invoke_web_search(config, "busque vagas", response_format=FORMAT)
    assert error.value.details["category"] == "configuration"
    post.assert_not_called()
