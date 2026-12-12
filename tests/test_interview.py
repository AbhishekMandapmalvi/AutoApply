"""Interview state, evidence, and country-scoped declarations."""

import json
from unittest.mock import Mock

import pytest

from config.settings import CareerEntry
from core import interview
from routes.assistant import current_config


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    return current_config()


def test_interview_api_saves_turns_and_checks_revision(tmp_path, monkeypatch):
    import app_state
    from app import app

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    client = app.test_client()
    auth = {"Authorization": f"Bearer {app_state.api_token}"}
    url = "/api/assistant/interview"

    def update(action, revision=None, **kw):
        return client.post(url, headers=auth, json=dict(action=action, revision=revision, **kw))

    assert client.get(url, headers=auth).json["interview"] is None
    start = update("start").json["interview"]
    assert start["topic"] == "goals"
    assert client.post("/api/assistant/search", headers=auth).status_code == 409
    assert update("answer", start["revision"], answer="   ").status_code == 400
    response = update("answer", start["revision"], answer="Desenvolvimento, QA", use_ai=True)
    answered = response.json["interview"]
    assert answered["preferences"] == {"job_titles": ["Desenvolvimento", "QA"]}
    assert not answered["exchanges"][0]["used_ai"]
    assert update("skip", start["revision"]).status_code == 409
    paused = update("pause", answered["revision"]).json["interview"]
    assert client.get(url, headers=auth).json["interview"] == paused
    resumed = update("resume", paused["revision"]).json["interview"]
    assert resumed["question"] == paused["question"]
    finished = update("finish", resumed["revision"]).json["interview"]
    assert update("approve", finished["revision"]).json["interview"]["status"] == "approved"


def test_interview_uses_known_imported_data_without_confirming_it(config):
    config.profile.career_entries = [
        CareerEntry(id="experience-1", category="experience", text="Atendimento ao público", source_document_id="cv"),
        CareerEntry(id="education-1", category="education", text="Engenharia", source_document_id="cv",
                    uncertainties=["Curso em andamento?"]),
    ]
    config.search_criteria.job_titles = ["Analista"]
    state = interview.start_interview(config)
    assert state.topic == "project"
    assert "education" in state.queue
    assert not config.profile.career_entries[0].confirmed


def test_adaptive_follow_up_requires_evidence(config, monkeypatch):
    state = interview.Interview(queue=["experience", "project"])
    answer = "Atuei em suporte na Oficina Exemplo."
    fact = dict(category="experience", text=answer, title="suporte",
                organization="Oficina Exemplo", start_date="", end_date="",
                proficiency="", technologies=[], source_excerpt=answer)
    provider = Mock(return_value=json.dumps({
        "facts": [fact], "follow_up": "Em que período você trabalhou com suporte na Oficina Exemplo?",
    }))
    monkeypatch.setattr(interview, "invoke_llm", provider)
    interview.record_answer(state, config, answer, use_ai=True)
    assert state.question.startswith("Em que período")
    assert state.facts[0]["source_excerpt"] == answer
    assert not state.facts[0]["confirmed"]
    assert not config.profile.career_entries
    assert provider.call_args.kwargs["response_format"]["strict"] is True
    assert "job_titles" not in provider.call_args.args[0]
    before = state.model_dump()
    fact["organization"] = "Empresa inventada"
    new_answer = "Fiz suporte na Oficina Exemplo de 2020 a 2023."
    fact["text"] = fact["source_excerpt"] = new_answer
    provider.return_value = json.dumps({"facts": [fact], "follow_up": ""})
    with pytest.raises(ValueError, match="sem origem verificável"):
        interview.record_answer(state, config, new_answer, use_ai=True)
    assert state.model_dump() == before
    interview.record_answer(state, config, new_answer)
    assert state.topic == "project"
    assert state.facts[-1]["text"] == new_answer


def test_citizenship_passport_and_work_declarations_are_separate(config, monkeypatch):
    provider = Mock(side_effect=AssertionError("Mobility must stay local"))
    monkeypatch.setattr(interview, "invoke_llm", provider)
    state = interview.Interview(queue=["international"])
    interview.record_answer(state, config, "sim")
    interview.record_answer(state, config, "Brasil, Portugal, Itália", use_ai=True)
    with pytest.raises(ValueError, match="apenas nomes"):
        interview.record_answer(state, config, "PP123456")
    assert state.topic == "valid_passport_countries"
    interview.record_answer(state, config, "Portugal, PT")
    interview.record_answer(state, config, "Portugal")
    interview.record_answer(state, config, "Canadá")
    assert state.status == "review"
    assert state.preferences == {
        "citizenship_countries": ["Brasil", "Portugal", "Itália"],
        "valid_passport_countries": ["Portugal"],
        "work_authorization_countries": ["Portugal"],
        "sponsorship_countries": ["Canadá"],
    }
    provider.assert_not_called()
