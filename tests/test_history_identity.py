"""Posting identity and the latest availability evidence survive rediscovery."""

from core.assisted_matching import evaluate
from core.assisted_workflow import get_job, list_jobs, persist_job
from core.job_discovery import normalize_job
from db.database import Database


def _posting(posting_id, description):
    return normalize_job("greenhouse", "acme", {
        "id": posting_id,
        "title": "Analista de dados",
        "content": description,
        "location": {"name": "São Paulo, SP, Brasil"},
        "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{posting_id}",
    }, "Acme")


def test_same_title_at_same_company_does_not_share_application_state(
    tmp_path, valid_app_config_data,
):
    from config.settings import AppConfig

    db = Database(tmp_path / "history.db")
    config = AppConfig.model_validate(valid_app_config_data)
    first = _posting(100, "Trabalhe com estoque.")
    second = _posting(101, "Trabalhe com logística.")
    assert first["fingerprint"] == second["fingerprint"]

    def keep(job):
        return persist_job(db, job, evaluate(config.profile, config.search_criteria, job))

    first_id = keep(first)
    db.update_status(first_id, "applied")
    second_id = keep(second)
    assert first_id != second_id
    assert len(list_jobs(db)) == 2
    assert get_job(db, first_id)["status"] == "applied"
    assert get_job(db, second_id)["status"] == "saved"
    assert get_job(db, first_id)["apply_url"] == first["apply_url"]
    assert get_job(db, second_id)["description"] == second["description"]


def test_new_unknown_status_retains_description_without_stale_confirmation(
    tmp_path, valid_app_config_data,
):
    from config.settings import AppConfig

    db = Database(tmp_path / "history.db")
    config = AppConfig.model_validate(valid_app_config_data)
    first = _posting(100, "Trabalhe com estoque.")
    first.update(
        url_status="verified",
        availability="listed",
        checked_at="2026-12-10T10:00:00+00:00",
        url_message="Confirmada",
    )
    analysis = evaluate(config.profile, config.search_criteria, first)
    first_id = persist_job(db, first, analysis)
    current = {
        **first,
        "source": "web",
        "external_id": "web-copy",
        "origin": "web",
        "description": "",
        "description_status": "missing",
        "url_status": "unverified",
        "availability": "unknown",
        "checked_at": "2026-12-12T10:00:00+00:00",
        "url_message": "Não foi possível confirmar.",
    }
    assert persist_job(db, current, analysis) == first_id
    job = get_job(db, first_id)
    assert job["description"] == first["description"]
    assert job["availability"] == "unknown"
    assert job["url_status"] == "unverified"
    assert job["checked_at"] == current["checked_at"]
    assert "consulta anterior" in job["url_message"]
