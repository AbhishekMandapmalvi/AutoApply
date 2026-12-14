"""Fixtures for the recorded vendor response formats, without external requests."""

import json
from unittest.mock import Mock

import pytest

from core.sources import jsearch, serpapi
from core.sources.aggregator_support import PageCache, ProviderError, description_fields
from scripts import benchmark_job_sources

QUERY = {"title": "Estoquista", "city": "São Paulo", "region": "SP", "country": "br"}
KEY = "fixture-key-not-for-output"


@pytest.fixture(params=[jsearch, serpapi], ids=["jsearch", "serpapi"])
def connector(request, monkeypatch):
    module = request.param
    cache = PageCache(module._load_page, module._load_quota)
    monkeypatch.setattr(module, "_cache", cache)
    monkeypatch.setattr(module, "quota_remaining", cache.quota_remaining)
    return module


def _jsearch_response():
    return {
        "status": "OK",
        "data": {
            "cursor": "cursor-2",
            "jobs": [
                {
                    "job_id": "js_1",
                    "job_title": "Estoquista",
                    "employer_name": "Empresa Exemplo",
                    "job_city": "São Paulo",
                    "job_state": "SP",
                    "job_country": "BR",
                    "job_apply_link": "https://www.linkedin.com/jobs/view/123",
                    "job_apply_is_direct": False,
                    "apply_options": [
                        {
                            "publisher": "Empresa Exemplo",
                            "apply_link": "https://jobs.lever.co/exemplo/123",
                            "is_direct": True,
                        },
                    ],
                    "job_description": "Descrição do anúncio.",
                    "job_is_remote": True,
                    "job_posted_at_datetime_utc": "2026-12-10T09:00:00.000Z",
                },
                {"job_title": "sem link"},
            ],
        },
    }


def _serpapi_response():
    return {
        "jobs_results": [
            {
                "job_id": "sp_1",
                "title": "Estoquista",
                "company_name": "Empresa Exemplo",
                "location": "São Paulo, SP",
                "source_link": "https://br.indeed.com/viewjob?jk=123",
                "apply_options": [{"title": "Lever", "link": "https://jobs.lever.co/exemplo/123"}],
                "description": "Descrição do anúncio.",
                "detected_extensions": {"posted_at": "3 dias atrás", "work_from_home": True},
            },
            {"title": "sem link", "share_link": "https://www.google.com/search?q=job"},
        ],
        "serpapi_pagination": {"next_page_token": "cursor-2"},
    }


def test_search_preserves_verified_provider_fields_pages_caches_and_quota(connector, monkeypatch):
    is_jsearch = connector is jsearch
    usage = {"data": {"quotas": [{"remaining": 3}]}} if is_jsearch else {
        "total_searches_left": 3, "api_key": KEY, "account_email": "fixture@example.invalid",
    }
    body = _jsearch_response() if is_jsearch else _serpapi_response()
    empty = {"data": {"cursor": None, "jobs": []}} if is_jsearch else {"jobs_results": []}
    get = Mock(side_effect=[usage, body, empty])
    monkeypatch.setattr(connector, "get_json", get)
    assert connector.quota_remaining(credential=KEY) is None
    get.assert_not_called()

    rows, status = connector.search({**QUERY, "radius_km": 15, "work_modes": ["remote"]}, credential=KEY)
    assert len(rows) == 1
    assert rows[0]["title"] == "Estoquista"
    assert rows[0]["url"] == "https://jobs.lever.co/exemplo/123"
    assert rows[0]["is_direct"] is True
    assert len(rows[0]["links"]) == 2
    assert rows[0]["description_status"] == "full"
    assert rows[0]["work_mode"] == "remote"
    assert rows[0]["published_at"] == ("2026-12-10T09:00:00.000Z" if is_jsearch else None)
    assert rows[0]["published_label"] == ("" if is_jsearch else "3 dias atrás")
    assert status["received"] == 2
    assert status["discarded"][0]["title"] == "sem link"
    assert status["has_more"] and status["quota_remaining"] == 2
    assert get.call_args.args[2]["radius" if is_jsearch else "lrad"] == 15
    assert KEY not in repr((rows, status))

    rows[0]["title"] = "Erro de mutação externa"
    _, cached = connector.search({**QUERY, "radius_km": 15, "work_modes": ["remote"]}, credential=KEY)
    assert cached["cached"] and get.call_count == 2
    rows, last_page = connector.search(
        {**QUERY, "radius_km": 15, "work_modes": ["remote"], "page": 2}, credential=KEY
    )
    assert rows == [] and not last_page["has_more"]
    assert get.call_args.args[2]["cursor" if is_jsearch else "next_page_token"] == "cursor-2"
    assert connector.quota_remaining(credential=KEY) == 1


def test_quota_rejects_new_searches_and_provider_failure_is_isolated(connector, monkeypatch):
    usage = {"data": {"quotas": [{"remaining": 0}]}} if connector is jsearch else {
        "total_searches_left": 0,
    }
    get = Mock(side_effect=[usage, ProviderError("Falha temporária."), ProviderError("Sem conexão.")])
    monkeypatch.setattr(connector, "get_json", get)
    jobs, missing = connector.search(QUERY, credential="")
    assert jobs == [] and missing["state"] == "skipped" and get.call_count == 0
    jobs, quota = connector.search(QUERY, credential=KEY)
    assert jobs == [] and quota["quota_remaining"] == 0 and get.call_count == 1
    jobs, error = connector.search(QUERY, credential="another-fixture")
    assert jobs == [] and error["state"] == "error" and error["message"] == "Sem conexão."


def test_country_wide_search_sends_the_destination_location(connector, monkeypatch):
    search = Mock()
    monkeypatch.setattr(connector._cache, "search", search)
    connector.search({**QUERY, "country": "pt", "country_name": "Portugal", "city": "", "region": ""},
                     credential=KEY)

    [params] = search.call_args.args
    if connector is jsearch:
        assert params["country"] == "pt" and params["query"].endswith("em Portugal")
    else:
        assert params["gl"] == "pt" and params["location"] == "Portugal"


@pytest.mark.parametrize("description", ["Anúncio truncado…", "x" * 40_001], ids=["ellipsis", "size"])
def test_truncated_descriptions_are_not_presented_as_complete(description):
    assert description_fields(description)["description_status"] == "snippet"


def test_benchmark_schedules_three_cases_without_printing_key(tmp_path, monkeypatch, capsys):
    path = tmp_path / "results.json"
    monkeypatch.setenv("OPENWEBNINJA_API_KEY", KEY)
    search = Mock(return_value=(
        [{"url": "https://jobs.lever.co/exemplo/123", "description": "Descrição.", "is_direct": True}],
        {"state": "ok", "message": "", "quota_remaining": 65, "received": 1},
    ))
    monkeypatch.setitem(benchmark_job_sources.PROVIDERS, "jsearch", (search, "OPENWEBNINJA_API_KEY", "JSearch"))
    assert benchmark_job_sources.main(["--source", "jsearch", "--output", str(path)]) == 0
    assert search.call_count == 3
    assert KEY not in capsys.readouterr().out + path.read_text(encoding="utf-8")
    results = json.loads(path.read_text(encoding="utf-8"))["results"]
    assert all(row["jobs"] == row["descriptions"] == row["direct"] == 1 for row in results)
