"""Source binding, privacy boundaries, and trusted job metadata for the web search."""

import json
from unittest.mock import Mock

import pytest

from config.settings import AppConfig, CareerEntry
from core import web_job_discovery

BR_JOB = "https://carreiras.acme.com.br/vagas/assistente-de-estoque"
GREENHOUSE = "https://job-boards.greenhouse.io/acme/jobs/42"


def _candidate(url, **fields):
    return {
        "url": url,
        "title": "Assistente de estoque",
        "company": "Acme",
        "location_hint": "Curitiba, Brasil",
        "work_mode_hint": "remote",
        **fields,
    }


@pytest.fixture
def config():
    return AppConfig(
        profile={
            "first_name": "Jane",
            "last_name": "Pessoa",
            "email": "jane-pessoa@example.com",
            "phone": "+55 11 98765-4321",
            "city": "Cidade da residência pessoal",
            "state": "RS",
            "country": "Brasil",
            "bio": "Texto bruto pessoal",
            "career_entries": [
                CareerEntry(
                    id="1",
                    text="Texto identificável do currículo",
                    title="Analista de estoque",
                    organization="Empresa anterior confidencial",
                    technologies=["Excel", "jane-pessoa@example.com"],
                    confirmed=True,
                ),
                CareerEntry(
                    id="2",
                    text="Rascunho de SAP",
                    title="Consultora SAP",
                    technologies=["SAP"],
                ),
            ],
        },
        search_criteria={
            "job_titles": ["Assistente de estoque", "Jane Pessoa"],
            "locations": [],
            "mobility": {
                "direct_locations": ["Curitiba, PR", "Rua Privada 245"],
                "citizenship_countries": ["Argentina"],
                "valid_passport_countries": ["México"],
                "work_authorization_countries": ["Suíça"],
                "sponsorship_countries": ["Bélgica"],
            },
            "max_results": 9,
        },
    )


def _provider(monkeypatch, rows, urls):
    provider = Mock(return_value=(json.dumps({"jobs": rows}), set(urls)))
    monkeypatch.setattr(web_job_discovery, "invoke_web_search", provider)
    return provider


def test_provider_receives_only_minimal_search_terms(config, monkeypatch):
    provider = _provider(monkeypatch, [], [])
    assert web_job_discovery.discover_web(config) == ([], [])
    query = provider.call_args.args[1]
    criteria = json.loads(query.split("CRITÉRIOS:\n")[1])
    assert criteria["cargos"] == ["Assistente de estoque"]
    assert criteria["competencias"] == ["Excel"]
    assert criteria["cidades_aceitas"] == ["Curitiba, PR"]
    assert criteria["limite"] == 9
    for value in (
        "Jane Pessoa", "jane-pessoa@example.com", "98765", "Cidade da residência pessoal",
        "Texto bruto pessoal", "Texto identificável", "Empresa anterior", "Rua Privada",
        "Rascunho", "SAP", "Argentina", "México", "Suíça", "Bélgica",
    ):
        assert value not in query
    assert provider.call_args.kwargs["response_format"]["strict"]


def test_chatgpt_job_search_bounds_the_research_and_keeps_the_result_limit(config, monkeypatch):
    provider = _provider(monkeypatch, [], [])
    config.llm.provider = "chatgpt"
    assert web_job_discovery.discover_web(config) == ([], [])
    prompt = provider.call_args.args[1]
    assert "até três pesquisas" in prompt
    assert json.loads(prompt.split("CRITÉRIOS:\n")[1])["limite"] == config.search_criteria.max_results
    assert provider.call_args.kwargs["timeout_seconds"] == web_job_discovery.CHATGPT_JOB_SEARCH_TIMEOUT


def test_requires_searchable_terms_and_works_with_confirmed_title(config, monkeypatch):
    provider = _provider(monkeypatch, [], [])
    config.search_criteria.job_titles = []
    web_job_discovery.discover_web(config)
    assert "Analista de estoque" in provider.call_args.args[1]
    config.profile.career_entries[0].confirmed = False
    with pytest.raises(ValueError, match="ao menos um cargo"):
        web_job_discovery.discover_web(config)
    provider.assert_called_once()


def test_cited_original_is_preserved_without_promoting_ai_metadata(config, monkeypatch):
    cited = BR_JOB + "?utm_campaign=rh"
    _provider(
        monkeypatch,
        [_candidate(BR_JOB), _candidate(BR_JOB + "?utm_source=feed")],
        [cited],
    )
    verify = Mock()
    monkeypatch.setattr(web_job_discovery, "resolve_web_source", verify)
    jobs, warnings = web_job_discovery.discover_web(config)
    assert len(jobs) == 1 and not warnings
    job = jobs[0]
    assert job["source"] == job["origin"] == "web"
    assert job["source_label"] == "carreiras.acme.com.br"
    assert job["original_url"] == job["apply_url"] == cited
    assert job["canonical_url"] == BR_JOB
    assert job["description"] == "" and job["description_status"] == "missing"
    assert job["availability"] == "unknown" and job["url_status"] == "unverified"
    assert job["location"] == "" and job["work_mode"] is None
    assert job["location_hint"] == "Curitiba, Brasil" and job["work_mode_hint"] == "remote"
    verify.assert_not_called()


def test_rejects_non_cited_generic_aggregate_and_unsafe_links(config, monkeypatch):
    generic = "https://acme.com/careers/search"
    linkedin = "https://br.linkedin.com/jobs/view/123"
    jooble = "https://br.jooble.org/jobs/123"
    indeed = "https://br.indeed.com/jobs/123"
    loopback = "https://127.0.0.1/jobs/5"
    credential = "https://username@acme.com/jobs/123"
    wrong_posting = BR_JOB + "?job_id=7"
    _provider(
        monkeypatch,
        [_candidate(url) for url in (generic, linkedin, jooble, indeed, loopback, credential, wrong_posting)],
        [generic, linkedin, jooble, indeed, loopback, credential, BR_JOB],
    )
    jobs, warnings = web_job_discovery.discover_web(config)
    assert jobs == []
    assert warnings and "7 resultados descartados" in warnings[0]


def test_supported_sources_are_deduplicated_checked_and_kept_original(config, monkeypatch):
    alternate = "https://boards.greenhouse.io/acme/jobs/42?utm_medium=job"
    _provider(monkeypatch, [_candidate(alternate), _candidate(GREENHOUSE)], [alternate, GREENHOUSE])
    resolve = Mock(return_value={
        "description": "Requisitos: acompanhar saldos.",
        "description_status": "full",
        "location": "Curitiba, Brasil",
        "work_mode": "on-site",
        "availability": "listed",
        "url_status": "verified",
        "provider_source_id": "42",
    })
    monkeypatch.setattr(web_job_discovery, "resolve_web_source", resolve)
    jobs, warnings = web_job_discovery.discover_web(config)
    assert not warnings
    job, = jobs
    assert job["original_url"] == alternate
    assert job["location"] == "Curitiba, Brasil" and job["work_mode"] == "on-site"
    assert job["source"] == "web" and job["provider_source_id"] == "42"
    assert job["description_status"] == "full" and job["availability"] == "listed"
    assert job["fingerprint"] == web_job_discovery.fingerprint(job)
    resolve.assert_called_once()


def test_verification_cost_is_bounded(config, monkeypatch):
    urls = [f"https://job-boards.greenhouse.io/acme/jobs/{number}" for number in range(8)]
    _provider(monkeypatch, [_candidate(url) for url in urls], urls)
    resolve = Mock(return_value={})
    monkeypatch.setattr(web_job_discovery, "resolve_web_source", resolve)
    jobs, _ = web_job_discovery.discover_web(config)
    assert len(jobs) == 8
    assert resolve.call_count == 5
    assert all(job["url_status"] == "unverified" for job in jobs)


def test_configured_remote_only_search_does_not_send_cities(config, monkeypatch):
    config.search_criteria.remote_only = True
    provider = _provider(monkeypatch, [], [])
    web_job_discovery.discover_web(config)
    criteria = json.loads(provider.call_args.args[1].split("CRITÉRIOS:\n")[1])
    assert criteria["modalidades"] == ["remote"]
    assert not criteria["cidades_aceitas"]
