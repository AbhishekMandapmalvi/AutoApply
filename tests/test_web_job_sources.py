"""ATS verification must keep source text and reject unverified destinations."""

from unittest.mock import Mock

import pytest
from requests import Timeout

from core.web_job_sources import (
    is_supported_source,
    resolve_web_source,
    source_reference,
)

GREENHOUSE_URL = "https://job-boards.greenhouse.io/acme/jobs/42?utm_source=search"
LEVER_URL = "https://jobs.lever.co/acme/123abc/apply"
PUBLISHED = {
    "id": 42,
    "title": "Analista de estoque",
    "company_name": "Acme",
    "location": {"name": "São Paulo, Brazil"},
    "content": "<p>Conferir entradas.</p><h2>Requisitos</h2><p>Excel avançado.</p>",
    "absolute_url": "https://careers.acme.example/vaga",
    "first_published": "2026-02-05T10:20:00Z",
}


@pytest.mark.parametrize(
    "url",
    [
        "https://linkedin.com/jobs/view/42",
        "https://br.jooble.org/jdp/42",
        "https://carreiras.acme.com.br/vagas/42",
        "https://job-boards.greenhouse.io/acme",
        "https://job-boards.greenhouse.io/acme/jobs/42/../43",
        "https://job-boards.greenhouse.io/acme/jobs/%34%32",
        "https://job-boards.greenhouse.io:8080/acme/jobs/42",
        "https://user@job-boards.greenhouse.io/acme/jobs/42",
        "https://@job-boards.greenhouse.io/acme/jobs/42",
        "https://job-boards.greenhouse.io.evil.example/acme/jobs/42",
        "http://job-boards.greenhouse.io/acme/jobs/42",
        "https://127.0.0.1/acme/jobs/42",
    ],
)
def test_unsupported_links_use_paste_fallback_without_network(url, monkeypatch):
    get = Mock()
    monkeypatch.setattr("core.web_job_sources.requests.get", get)
    assert not is_supported_source(url)
    result = resolve_web_source({"original_url": url, "description": "Trecho vindo do modelo."})
    assert result["description"] == ""
    assert result["description_status"] == "missing"
    assert result["availability"] == "unknown"
    assert result["url_status"] == "unverified"
    assert "cole a descrição" in result["url_message"]
    assert "checked_at" not in result
    get.assert_not_called()


def test_greenhouse_original_content_and_specific_endpoint(monkeypatch):
    get = Mock(return_value=Mock(status_code=200, **{"json.return_value": PUBLISHED}))
    monkeypatch.setattr("core.web_job_sources.requests.get", get)
    assert source_reference(GREENHOUSE_URL) == ("greenhouse", "acme", "42")
    assert source_reference(
        "https://boards.greenhouse.io/acme/jobs/42"
    ) == ("greenhouse", "acme", "42")
    result = resolve_web_source({
        "title": "Título aproximado",
        "original_url": GREENHOUSE_URL,
        "apply_url": "https://example.invalid/redirection",
        "description": "Resumo criado pela IA.",
    })
    assert "Resumo" not in result["description"]
    assert result["description"] == "Conferir entradas.\nRequisitos\nExcel avançado."
    assert result["description_status"] == "full"
    assert result["title"] == PUBLISHED["title"]
    assert result["company"] == "Acme"
    assert result["published_at"] == PUBLISHED["first_published"]
    assert result["url_status"] == "verified" and result["availability"] == "listed"
    assert result["provider_source_id"] == "42"
    assert "original_url" not in result and "apply_url" not in result
    get.assert_called_once()
    assert get.call_args.args == ("https://boards-api.greenhouse.io/v1/boards/acme/jobs/42",)
    assert get.call_args.kwargs["allow_redirects"] is False


def test_lever_preserves_sections_and_uses_posting_id(monkeypatch):
    posting = {
        "id": "123abc",
        "text": "Analista de suporte",
        "categories": {"location": "Brazil", "commitment": "Full-time"},
        "descriptionPlain": "Atenda chamados.",
        "lists": [{"text": "Requisitos", "content": "<li>Experiência em suporte.</li>"}],
        "additionalPlain": "Horários flexíveis.",
        "workplaceType": "remote",
    }
    get = Mock(return_value=Mock(status_code=200, **{"json.return_value": posting}))
    monkeypatch.setattr("core.web_job_sources.requests.get", get)
    assert source_reference(LEVER_URL) == ("lever", "acme", "123abc")
    result = resolve_web_source({"apply_url": LEVER_URL})
    assert result["provider_source"] == "lever"
    assert result["work_mode"] == "remote"
    assert result["description"] == (
        "Atenda chamados.\nRequisitos\nExperiência em suporte.\nHorários flexíveis."
    )
    get.assert_called_once()
    assert get.call_args.args == ("https://api.lever.co/v0/postings/acme/123abc",)


@pytest.mark.parametrize("status", [302, 403, 404, 429, 503])
def test_unavailable_api_does_not_mark_the_posting_closed(status, monkeypatch):
    response = Mock(status_code=status)
    get = Mock(return_value=response)
    monkeypatch.setattr("core.web_job_sources.requests.get", get)
    result = resolve_web_source({"original_url": GREENHOUSE_URL})
    assert result["url_status"] == "unverified"
    assert result["availability"] == "unknown"
    assert result["description_status"] == "missing"
    assert result["checked_at"]
    response.json.assert_not_called()
    get.assert_called_once()


@pytest.mark.parametrize("item", [{"id": 43}, {"id": 42, "content": ""}, ["different shape"]])
def test_wrong_id_or_missing_description_are_not_verified(item, monkeypatch):
    get = Mock(return_value=Mock(status_code=200, **{"json.return_value": item}))
    monkeypatch.setattr("core.web_job_sources.requests.get", get)
    result = resolve_web_source({"original_url": GREENHOUSE_URL})
    assert result["url_status"] == "unverified"
    assert result["availability"] == "unknown"
    assert result["description"] == ""


def test_timeout_gets_unknown_status(monkeypatch):
    get = Mock(side_effect=Timeout)
    monkeypatch.setattr("core.web_job_sources.requests.get", get)
    assert resolve_web_source({"original_url": LEVER_URL})["availability"] == "unknown"


@pytest.mark.parametrize(
    "response",
    [
        Mock(status_code=410),
        Mock(
            status_code=200,
            **{"json.return_value": {
                **PUBLISHED, "application_deadline": "2020-01-01T00:00:00Z"
            }},
        ),
    ],
)
def test_explicit_unavailability_marks_a_posting_closed(response, monkeypatch):
    monkeypatch.setattr("core.web_job_sources.requests.get", Mock(return_value=response))
    result = resolve_web_source({"original_url": GREENHOUSE_URL})
    assert result["availability"] == "closed"
    assert result["url_status"] == "closed"
