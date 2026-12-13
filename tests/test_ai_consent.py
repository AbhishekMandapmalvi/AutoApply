"""AI authorizations are persistent, scoped to each use, and revocable."""


def test_permissions_persist_and_reset_for_a_new_destination(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    from app import app

    client = app.test_client()
    route = "/api/assistant/config"
    config = client.get(route).json
    assert not any(config["ai_consent"].values())
    assert client.post("/api/assistant/search-web", json={"consent": True}).status_code == 403
    vacancy = {"title": "Analista", "description": "Experiência com análise de dados."}
    assert client.post("/api/assistant/pasted-jobs", json=vacancy).status_code == 403

    assert client.put(route, json={"ai_consent": {"assessment": "yes"}}).status_code == 400
    assert client.put(route, json={"llm": {"provider": "openai"}}).status_code == 200
    assert client.put(route, json={"ai_consent": {"assessment": True, "web_search": True}}).status_code == 200
    saved = client.get(route).json["ai_consent"]
    assert saved == dict(assessment=True, web_search=True, interview=False, resume=False)
    assert client.put(route, json={"ai_consent": {"web_search": False}}).status_code == 200
    assert client.post("/api/assistant/search-web").status_code == 403
    assert client.get(route).json["ai_consent"]["assessment"]
    assert client.put(route, json={"llm": {"provider": "google"}}).status_code == 200
    assert not any(client.get(route).json["ai_consent"].values())
