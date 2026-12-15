"""Test the ChatGPT Responses contract without using an account or consuming credits."""

import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from config.settings import LLMConfig, environment_credential
from core import chatgpt_transport as transport
from core.ai_configuration import resolve_draft
from core.ai_engine import AIError, diagnose_provider, invoke_llm, invoke_web_search

LLM = LLMConfig(provider="chatgpt", model="fixture-model")
SCHEMA = {"type": "json_schema", "name": "example", "schema": {"type": "object"}}
SOURCE_URL = "https://developers.openai.com/"


def _upstream(body, *, status=200, sse=False):
    if sse:
        payload = b": keepalive\r\n\r\n" + b"".join(
            b"event: " + event["type"].encode() + b"\r\ndata: " + json.dumps(event).encode() + b"\r\n\r\n"
            for event in body
        )
    else:
        payload = json.dumps(body).encode()
    response = Mock(status_code=status)
    response.headers = {
        "Content-Type": "text/event-stream" if sse else "application/json",
        "x-request-id": "req_simulated",
    }
    response.iter_content.return_value = (
        payload[offset:offset + 27] for offset in range(0, len(payload), 27)
    )
    return nullcontext(response)


def _completion(text, *, web=False, output_items_only=False):
    output = [{
        "type": "message",
        "status": "completed",
        "content": [{"type": "output_text", "text": text}],
    }]
    if web:
        output.insert(0, {
            "type": "web_search_call",
            "status": "completed",
            "action": {"type": "search", "sources": [{"url": SOURCE_URL}]},
        })
    events = [{"type": "response.output_text.delta", "delta": "partial"}]
    if output_items_only:
        events.extend(
            {"type": "response.output_item.done", "output_index": index, "item": item}
            for index, item in enumerate(output)
        )
        output = []
    events.append({"type": "response.completed", "response": {"status": "completed", "output": output}})
    return _upstream(events, sse=True)


@pytest.fixture
def connection(monkeypatch):
    token = Mock(return_value="fixture-oauth-token")
    http = Mock()
    monkeypatch.setattr(transport.chatgpt_auth, "access_token", token)
    monkeypatch.setattr(transport.requests, "Session", lambda: nullcontext(http))
    return token, http.request


def test_streaming_schema_uses_only_official_endpoint_and_oauth(connection, monkeypatch):
    token, http = connection
    http.return_value = _completion('{"ok":true}')
    monkeypatch.setenv("AUTOAPPLY_LLM_PROVIDER", "chatgpt")
    monkeypatch.setenv("AUTOAPPLY_LLM_API_KEY", "fixture-env-key")
    assert environment_credential(LLM) == ("", "")
    assert invoke_llm("synthetic", LLM, max_output_tokens=8, response_format=SCHEMA) == '{"ok":true}'
    token.assert_called_once_with(force_refresh_for=None)
    assert http.call_args.args == ("POST", "https://api.openai.com/v1/responses")
    assert http.call_args.kwargs["headers"] == {"Authorization": "Bearer fixture-oauth-token"}
    assert http.call_args.kwargs["allow_redirects"] is False
    assert http.call_args.kwargs["json"] == {
        "model": LLM.model,
        "input": [{"role": "user", "content": "synthetic"}],
        "store": False, "stream": True,
        "text": {"format": SCHEMA},
    }
    with pytest.raises(ValueError, match="endpoint oficial"):
        resolve_draft({"provider": "chatgpt", "endpoint": "https://other.example"}, LLM)
    with pytest.raises(ValueError, match="Entrar com ChatGPT"):
        resolve_draft({"provider": "chatgpt", "api_key": "fixture-key"}, LLM)


@pytest.mark.parametrize("output_items_only", [False, True])
def test_web_search_preserves_structured_output_and_sources(connection, output_items_only):
    _, http = connection
    http.return_value = _completion("public result", web=True, output_items_only=output_items_only)
    assert invoke_web_search(LLM, "public query", response_format=SCHEMA) == (
        "public result", {SOURCE_URL},
    )
    body = http.call_args.kwargs["json"]
    assert body["tools"][0]["type"] == "web_search"
    assert body["text"]["format"] == SCHEMA
    assert {"max_tool_calls", "max_output_tokens", "temperature"}.isdisjoint(body)


def test_sse_can_complete_without_a_content_type_header(connection):
    _, http = connection
    with _completion("confirmed") as response:
        response.headers.pop("Content-Type")
    http.return_value = nullcontext(response)
    assert invoke_llm("synthetic", LLM) == "confirmed"


def test_model_catalog_is_account_specific_ordered_and_curated(connection):
    _, http = connection
    http.return_value = _upstream({"models": [
        {"slug": "fast", "display_name": "Fast", "visibility": "list"},
        {"slug": "hidden", "display_name": "Private", "visibility": "hide"},
        {"slug": "deep", "display_name": "Deep", "visibility": "list"},
        {"slug": "invalid", "visibility": "list"},
    ]})
    assert transport.list_models() == [
        {"id": "fast", "label": "Fast"}, {"id": "deep", "label": "Deep"},
    ]
    assert http.call_args.args == ("GET", "https://api.openai.com/v1/models")


def test_model_catalog_can_exceed_generic_error_response_limit(connection):
    _, http = connection
    model = {
        "slug": "fixture-model", "display_name": "Fixture", "visibility": "list",
        "configuration": "x" * (transport.MAX_JSON_BYTES + 1),
    }
    http.return_value = _upstream({"models": [model]})
    assert transport.list_models() == [{"id": "fixture-model", "label": "Fixture"}]


def test_unauthorized_retries_once_but_limit_does_not(connection):
    token, http = connection
    token.side_effect = ["rejected", "refreshed"]
    http.side_effect = [
        _upstream({"detail": "admission failed"}, status=401),
        _upstream({"error": {
            "code": "subscription_sharing_usage_limit_exceeded",
            "message": "refreshed",
        }}, status=429),
    ]
    with pytest.raises(AIError, match="limite de uso") as exc:
        invoke_llm("synthetic", LLM)
    assert exc.value.details["http_status"] == 429
    assert exc.value.details["request_id"] == "req_simulated"
    assert "refreshed" not in str(exc.value)
    assert http.call_count == 2
    assert token.call_args.kwargs == {"force_refresh_for": "rejected"}


@pytest.mark.parametrize(("events", "category"), [
    ([{"type": "response.output_text.delta", "delta": "partial"}], "invalid_response"),
    ([{"type": "response.output_item.done", "output_index": 0, "item": {
        "type": "message", "content": [{"type": "output_text", "text": "partial"}],
    }}], "invalid_response"),
    ([{"type": "response.incomplete"}], "output_limit"),
    ([{"type": "response.failed", "response": {
        "error": {"code": "subscription_sharing_user_not_eligible"},
    }}], "ineligible"),
])
def test_partial_and_error_streams_never_count_as_success(connection, events, category):
    _, http = connection
    http.return_value = _upstream(events, sse=True)
    with pytest.raises(AIError) as raised:
        invoke_llm("synthetic", LLM)
    assert raised.value.details["category"] == category


def test_size_limits_apply_locally(connection, monkeypatch):
    _, http = connection
    http.return_value = _completion("completed")
    monkeypatch.setattr(transport, "MAX_STREAM_BYTES", 40)
    with pytest.raises(AIError, match="resposta do ChatGPT excedeu"):
        invoke_llm("synthetic", LLM)
    monkeypatch.setattr(transport, "MAX_REQUEST_BYTES", 20)
    with pytest.raises(AIError, match="solicitação ao ChatGPT excede"):
        invoke_llm("synthetic", LLM)
    assert http.call_count == 1


def test_diagnostic_checks_schema_and_real_tool_evidence(connection):
    _, http = connection
    http.side_effect = [_completion('{"ok":true}'), _completion("reference", web=True)]
    result = diagnose_provider(LLM)
    assert result["valid"]
    assert result["capabilities"] == {"structured_output": True, "web_search": True}
    assert http.call_count == 2


def test_diagnostic_reports_unsupported_schema_and_unconfirmed_web(connection):
    _, http = connection
    http.side_effect = [
        _upstream({"error": {"code": "unsupported_parameter", "param": "text.format"}}, status=400),
        _completion("OK"),
        _completion("The model skipped the actual search"),
    ]
    result = diagnose_provider(LLM)
    assert result["valid"]
    assert result["capabilities"] == {"structured_output": False, "web_search": False}
    assert http.call_args_list[1].kwargs["json"].get("text") is None


def test_local_settings_route_keeps_oauth_separate_and_requires_consent(tmp_path, monkeypatch):
    import app_state
    from app import create_app

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AUTOAPPLY_DEV")
    monkeypatch.setattr(transport.chatgpt_auth, "is_available", lambda: True)
    client = create_app().test_client()
    headers = {"Authorization": f"Bearer {app_state.api_token}"}
    assert client.get("/api/chatgpt/status").status_code == 401
    config_url = "/api/assistant/config"
    assert client.put(config_url, headers=headers, json={
        "llm": {"provider": "chatgpt", "model": LLM.model},
        "ai_consent": {"web_search": True},
    }).status_code == 200
    config = client.get(config_url, headers=headers).json
    assert config["llm"]["available"] and config["llm"]["api_key"] == ""
    assert not any(config["ai_consent"].values())
    assert client.post("/api/assistant/search-web", headers=headers).status_code == 403
