"""Exercise source isolation, query privacy and history preservation without network."""

from types import SimpleNamespace
from unittest.mock import Mock

from config.settings import AppConfig, MobilityPreferences, save_config
from core.ai_engine import AIError
from core.assisted_matching import evaluate
from core.assisted_workflow import get_job, persist_job, search_all_jobs
from core.sources import ats, discovery, jsearch, serpapi, web
from core.sources.candidates import normalize_candidate
from core.sources.query import manual_links, search_query
from core.sources.title_matching import title_compatibility
from db.database import Database


def _config(profile):
    return AppConfig(
        profile=profile,
        search_criteria={
            "job_titles": ["Assistente de estoque", profile["email"]],
            "locations": ["Curitiba, PR, Brasil"],
            "keywords_include": ["Excel"],
            "search_variants": ["Estoquista", "Stock clerk"],
            "work_modes": ["remote"],
            "max_results": 4,
        },
    )


def _job(url, **values):
    return {
        "url": url, "title": "Estoquista", "company": "Armazém do Sul",
        "location": "Curitiba, PR", **values,
    }


def test_private_search_terms_rejected_locally_and_manual_links_encoded(valid_profile_data):
    cfg = _config({**valid_profile_data, "city": "Curitiba", "state": "PR", "country": "Brasil"})
    query, titles, rejected = search_query(cfg)
    assert query["city"] == "Curitiba"
    assert query["region"] == "Paraná"
    assert query["country"] == "br"
    assert titles == ["Assistente de estoque", "Estoquista", "Stock clerk"]
    assert valid_profile_data["email"] not in repr((query, titles, rejected))
    assert rejected[0]["title"] == "Cargos desejados · item 2"
    shortcuts = {item["label"]: item["url"] for item in manual_links(query, titles)}
    assert "f_WT=2" in shortcuts["LinkedIn"]
    assert "job-search/term=Assistente" in shortcuts["Gupy"]
    assert "em-curitiba" in shortcuts["Vagas.com"]
    assert title_compatibility("Estoquista", ["Auxiliar de estoque"]) == 100
    assert title_compatibility("Cirurgião", titles) == 0


def test_aggregator_visits_variants_and_broadens_one_filter():
    query = {"limit": 5, "city": "Curitiba", "region": "PR", "contracts": ["CLT"],
             "levels": [], "radius_km": None}
    search = Mock(side_effect=[
        ([], {"state": "ok", "has_more": True, "next_cursor": "cursor-1"}),
        ([], {"state": "ok", "has_more": False}),
        ([], {"state": "ok", "has_more": False}),
        ([_job("https://jobs.example.org/jobs/10")], {"state": "ok", "has_more": False}),
        ([], {"state": "ok", "has_more": False}),
    ])
    rows, status = discovery._aggregated(SimpleNamespace(search=search), query, ["Assistente", "Estoquista"], "fixture")
    assert len(rows) == 1
    calls = [call.args[0] for call in search.call_args_list]
    assert [(call["title"], call["page"]) for call in calls[:3]] == [
        ("Assistente", 1), ("Estoquista", 1), ("Assistente", 2),
    ]
    assert calls[2]["cursor"] == "cursor-1"
    assert calls[3]["city"] == "" and calls[3]["region"] == "PR" and calls[3]["contracts"] == ["CLT"]
    assert status["rounds"] == ["Segunda rodada ampliou o filtro de cidade."]


def test_multi_source_visits_relocation_markets_even_when_home_fills_limit(monkeypatch, valid_profile_data):
    cfg = _config({**valid_profile_data, "city": "Curitiba", "state": "PR", "country": "Brasil"})
    cfg.search_criteria.max_results = 1
    cfg.search_criteria.radius_km = 20
    cfg.search_criteria.greenhouse_boards = ["company"]
    cfg.search_criteria.mobility = MobilityPreferences(
        domestic_relocation=False, international_relocation=True,
        destinations=[
            {"country": "Alemanha", "priority": "C"},
            {"country": "Portugal", "priority": "S"},
            {"country": "Brasil"},
        ],
    )
    monkeypatch.setattr(discovery, "load_sources", lambda: {
        "enabled": {source: source in {"jsearch", "serpapi", "smartrecruiters", "workable", "greenhouse"}
                    for source in discovery.LABELS},
        "boards": {"smartrecruiters": ["company"], "workable": ["company"]},
    })
    monkeypatch.setattr(discovery, "get_key", lambda source: "fixture")
    monkeypatch.setattr(discovery, "_enrich", lambda jobs: None)
    rows = [_job("https://job-boards.greenhouse.io/company/jobs/10")]
    searches = [Mock(return_value=(rows, {"state": "ok"})) for _ in range(3)]
    for module, search in zip((jsearch, serpapi, ats), searches, strict=True):
        monkeypatch.setattr(module, "search", search)
    fetch_board = Mock(return_value=rows)
    monkeypatch.setattr(discovery, "fetch_board", fetch_board)

    discovery.discover_all(cfg)

    for search in searches:
        queries = [call.args[0] for call in search.call_args_list if call.kwargs.get("provider") != "workable"]
        assert [(q["country"], q["city"], q["radius_km"]) for q in queries] == [
            ("br", "Curitiba", 20), ("pt", "", None), ("de", "", None),
        ]
    assert sum(call.kwargs["provider"] == "workable" for call in searches[-1].call_args_list) == 1
    fetch_board.assert_called_once_with("greenhouse", "company")

    query, titles, _ = search_query(cfg)
    shortcuts = {link["label"]: link["url"] for link in manual_links(query, titles)}
    assert "location=Portugal" in shortcuts["LinkedIn · Portugal"]
    assert "location=Curitiba" in shortcuts["LinkedIn"]
    cfg.search_criteria.mobility.international_relocation = False
    assert search_query(cfg)[0]["relocation_destinations"] == []


def test_parallel_sources_keep_results_and_explain_duplicate_and_failure(
    tmp_path, monkeypatch, valid_profile_data,
):
    cfg = _config(valid_profile_data)
    db = Database(tmp_path / "jobs.db")
    monkeypatch.setattr(discovery, "load_sources", lambda: {
        "enabled": dict.fromkeys(discovery.LABELS, True), "boards": {},
    })
    monkeypatch.setattr(discovery, "_enrich", lambda jobs: None)

    def fetch(source, *args):
        if source == "jsearch":
            return [_job("https://br.indeed.com/viewjob?jk=123456abcd",
                         description="Requisitos\nOrganização de estoque e Excel", is_direct=False)], {"state": "ok"}
        if source == "greenhouse":
            return [_job("https://job-boards.greenhouse.io/armazem/jobs/123")], {"state": "ok"}
        if source == "serpapi":
            raise OSError("internal credential or URL")
        return [], {"state": "skipped"}

    monkeypatch.setattr(discovery, "_fetch", fetch)
    result = search_all_jobs(db, cfg)
    assert len(result["job_ids"]) == 1
    assert "internal credential" not in repr(result)
    assert any(item["state"] == "error" for item in result["report"]["sources"])
    assert any("Duplicata" in item["reason"] for item in result["report"]["discarded"])
    saved = get_job(db, result["job_ids"][0])
    assert saved["source"] == "greenhouse" and saved["original_url"].endswith("/123")
    assert len(saved["links"]) == 2 and saved["description_status"] == "full"


def test_included_keywords_filter_full_postings_without_discarding_snippets(
    tmp_path, monkeypatch, valid_profile_data,
):
    cfg = _config(valid_profile_data)
    db = Database(tmp_path / "jobs.db")
    ads = [
        ("Estoquista", "Organização de estoque", "full"),
        ("Assistente de estoque", "Organização de estoque…", "snippet"),
        ("Assistente de estoque com EXCEL", "Organização de estoque", "full"),
    ]
    candidates = [
        normalize_candidate(_job(f"https://jobs.example.org/jobs/{index}", title=title,
                                 description=description, description_status=status), "jsearch")
        for index, (title, description, status) in enumerate(ads, start=1)
    ]
    monkeypatch.setattr(discovery, "discover_all", lambda config: (candidates, {
        "sources": [{"id": "jsearch", "received": len(candidates), "accepted": 0}], "discarded": [],
    }, []))

    result = search_all_jobs(db, cfg)

    assert {get_job(db, job_id)["title"] for job_id in result["job_ids"]} == {ads[1][0], ads[2][0]}
    [rejected] = result["report"]["discarded"]
    assert rejected["title"] == "Estoquista" and "palavras-chave" in rejected["reason"]


def test_deduplication_survives_a_new_source_and_preserves_history(tmp_path, valid_profile_data):
    cfg = _config(valid_profile_data)
    db = Database(tmp_path / "jobs.db")
    first = normalize_candidate(_job(
        "https://jobs.example.org/jobs/10", description="Descrição completa", is_direct=True,
    ), "workable")
    second = normalize_candidate(_job("https://br.indeed.com/viewjob?jk=aaaabbbb"), "serpapi")
    app_id = persist_job(db, first, evaluate(cfg.profile, cfg.search_criteria, first))
    db.update_status(app_id, "applied")
    assert persist_job(db, second, evaluate(cfg.profile, cfg.search_criteria, second)) == app_id
    saved = get_job(db, app_id)
    assert saved["status"] == "applied"
    assert saved["original_url"] == first["original_url"]
    assert saved["description"] == first["description"]
    assert second["original_url"] in saved["links"]


def test_sources_settings_and_alert_import_are_usable_without_keys(tmp_path, monkeypatch, valid_profile_data):
    from app import create_app
    from routes import job_sources

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(job_sources, "get_key", lambda _: "")
    save_config(_config(valid_profile_data))
    client = create_app().test_client()
    sources = client.put("/api/job-sources", json={
        "enabled": {"jsearch": False}, "boards": {"ashby": ["linear"]},
    })
    assert sources.status_code == 200 and sources.json["boards"]["ashby"] == ["linear"]
    assert "api_key" not in repr(sources.json)
    assert client.put("/api/job-sources", json={"boards": {"ashby": ["../local"]}}).status_code == 400
    result = client.post("/api/job-sources/import", json={
        "text": "Estoquista\nhttps://www.linkedin.com/jobs/view/123456789/"
    })
    assert len(result.json["job_ids"]) == 1
    assert client.get("/api/job-sources/manual").status_code == 200


def test_web_retries_without_approximate_location_and_keeps_link_provenance(monkeypatch):
    import json

    cited = "https://www.linkedin.com/jobs/view/estoquista-123456789/?trk=secondary"
    candidate = {"title": "Estoquista", "company": "Empresa", "location_hint": "", "work_mode_hint": ""}
    provider = Mock(side_effect=[
        AIError("request", "Localização não aceita", status=400),
        (json.dumps({"jobs": [
            {**candidate, "url": "https://www.linkedin.com/jobs/view/123456789/"},
            {**candidate, "url": "https://jobs.example.org/jobs/10"},
        ]}), {cited}),
    ])
    monkeypatch.setattr(web, "invoke_web_search", provider)
    rows, status = web.search({"country": "br", "city": "Curitiba", "region": "PR", "limit": 5},
                              llm=None, titles=["Estoquista"])
    assert provider.call_args_list[0].kwargs["user_location"]["country"] == "BR"
    assert "user_location" not in provider.call_args_list[1].kwargs
    assert provider.call_args_list[1].kwargs["allow_job_boards"]
    assert [row["link_confirmed"] for row in rows] == [True, False]
    assert "localização" in status["message"]


def test_web_considers_relocation_destinations_without_biasing_to_home(monkeypatch):
    provider = Mock(return_value=('{"jobs": []}', set()))
    monkeypatch.setattr(web, "invoke_web_search", provider)

    web.search({"city": "Curitiba", "country": "br", "region": "PR", "limit": 4,
                "locations": ["Curitiba"], "relocation_destinations": ["Portugal"]},
               llm=None, titles=["Estoquista"])

    assert '"relocation_destinations": ["Portugal"]' in provider.call_args.args[1]
    assert "user_location" not in provider.call_args.kwargs
