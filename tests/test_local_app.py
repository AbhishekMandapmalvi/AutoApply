"""Checks for the browser-only assisted application."""

import app_state
from app import app
from config.settings import AppConfig


def test_local_page_and_api_use_token(monkeypatch):
    monkeypatch.delenv("AUTOAPPLY_DEV", raising=False)
    client = app.test_client()
    headers = {"Authorization": f"Bearer {app_state.api_token}"}

    index = client.get("/")
    assert index.status_code == 200
    assert app_state.api_token in index.get_data(as_text=True)
    assert index.headers["Cache-Control"] == "no-store"
    assert client.get("/api/health").get_json() == {"status": "ok"}
    assert client.get("/api/assistant/config").status_code == 401
    assert client.get("/api/assistant/config", headers=headers).status_code == 200
    assert client.get("/", headers={"Host": "outside.example"}).status_code == 400


def test_server_exposes_only_assisted_workflow():
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert {
        "/",
        "/api/health",
        "/api/assistant/import",
        "/api/assistant/search",
        "/api/assistant/pasted-jobs/<int:job_id>/draft",
        "/api/ai/validate",
    } <= rules
    assert "/api/assistant/jobs/<int:job_id>/resume" not in rules
    assert not any(
        rule.startswith(("/api/bot/", "/api/login/", "/api/analytics/", "/api/shutdown", "/socket.io"))
        for rule in rules
    )


def test_legacy_config_retains_match_threshold_and_profile(valid_app_config_data):
    valid_app_config_data["bot"] = {
        "min_match_score": 42,
        "apply_mode": "full_auto",
        "enabled_platforms": ["linkedin"],
        "schedule": {"enabled": True},
    }
    config = AppConfig.model_validate(valid_app_config_data)

    assert config.bot.model_dump() == {"min_match_score": 42}
    assert config.profile.full_name == "Jane Doe"
    assert config.search_criteria.job_titles == ["Software Engineer"]
