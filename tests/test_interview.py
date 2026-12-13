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
    paused = update("pause", answered["revision"], draft="Um rascunho\n  ").json["interview"]
    assert paused["draft"] == "Um rascunho\n  "
    assert paused["exchanges"] == answered["exchanges"]
    assert client.get(url, headers=auth).json["interview"] == paused
    resumed = update("resume", paused["revision"]).json["interview"]
    assert resumed["question"] == paused["question"]
    assert resumed["draft"] == paused["draft"]
    skipped = update("skip", resumed["revision"]).json["interview"]
    assert skipped["draft"] == ""
    finished = update("finish", skipped["revision"]).json["interview"]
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


def test_local_follow_up_preserves_exact_evidence_and_survives_legacy_state(tmp_path, config):
    old = interview.Interview.model_validate({
        "queue": ["experience", "project"],
        "revision": 12,
        "exchanges": [{"topic": "goals", "question": "Que cargo?", "answer": "Vendedor"}],
    })
    prompt = old.snapshot()
    assert prompt["example"] == "Eu separava pedidos e conferia quantidades no estoque."
    answer = "Atendi clientes no balcão."
    interview.record_answer(old, config, answer)
    assert old.facts[0]["text"] == answer
    assert old.snapshot()["ai_allowed"] is False
    assert "Qual era o seu cargo" in old.question
    interview.save_interview(tmp_path, old)
    resumed = interview.load_interview(tmp_path)
    interview.record_answer(resumed, config, "Atendente")
    assert resumed.topic == "project"
    assert len(resumed.facts) == 1
    fact = resumed.facts[0]
    assert fact["text"] == answer
    assert fact["title"] == "Atendente"
    assert fact["source_excerpt"] == answer + "\nAtendente"
    assert not fact["confirmed"]


def test_brief_answer_prompts_for_concrete_task_and_keeps_it_if_skipped(config):
    state = interview.Interview(queue=["experience", "project"])
    interview.record_answer(state, config, "Vendas")
    assert "qual era uma tarefa" in state.question
    interview.record_answer(state, config, None)
    assert state.topic == "project"
    assert state.facts[0]["text"] == "Vendas"


@pytest.mark.parametrize("answer, amount", [("3500", 3500), ("R$ 3.500", 3500), ("3,5 mil", 3500)])
def test_salary_accepts_common_brazilian_formats(config, answer, amount):
    state = interview.Interview(queue=["salary"])
    interview.record_answer(state, config, answer)
    assert state.preferences["salary_min"] == amount


@pytest.mark.parametrize("mode,next_topic", [("Remoto", "salary"), ("Remoto, Híbrido", "locations")])
def test_locations_only_skipped_when_candidate_chooses_exclusively_remote(config, mode, next_topic):
    state = interview.Interview(queue=["work_modes", "locations", "salary"])
    assert state.snapshot()["choices"] == ("Remoto", "Híbrido", "Presencial")
    interview.record_answer(state, config, mode)
    assert state.topic == next_topic
