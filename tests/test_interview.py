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
    assert update("approve", finished["revision"]).status_code == 409
    prepared = update("prepare", finished["revision"]).json["interview"]
    assert prepared["prepared"]
    assert update("approve", prepared["revision"]).json["interview"]["status"] == "approved"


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


def test_revising_previous_answer_replaces_evidence_and_keeps_current_draft(tmp_path, config):
    from app import app

    state = interview.Interview(queue=["experience", "project"])
    interview.record_answer(state, config, "Conduzi ensaios de clarinete com a orquestra.")
    assert state.local_follow_up == "experience_role"
    interview.save_interview(tmp_path, state)
    client = app.test_client()
    url = "/api/assistant/interview"
    saved = client.post(url, json={
        "action": "draft", "revision": 0, "draft": "Diretora musical",
    }).json["interview"]
    assert saved["revisable_prompt"]["question"] == saved["exchanges"][0]["question"]
    assert client.get(url).json["interview"]["draft"] == "Diretora musical"

    response = client.post(url, json={
        "action": "revise", "revision": 1, "answer": "Dirigi ensaios de clarinete e oboé.",
    })
    assert response.status_code == 200
    edited = response.json["interview"]
    assert edited["question"] == saved["question"]
    assert edited["draft"] == "Diretora musical"
    assert [turn["answer"] for turn in edited["exchanges"]] == ["Dirigi ensaios de clarinete e oboé."]
    assert [fact["source_excerpt"] for fact in edited["facts"]] == ["Dirigi ensaios de clarinete e oboé."]
    assert client.post(url, json={"action": "revise", "revision": 1}).status_code == 409


def test_revising_choice_cannot_replace_a_different_questions_draft(tmp_path, config):
    from app import app

    state = interview.Interview(queue=["work_modes", "locations", "salary"])
    interview.record_answer(state, config, "Remoto")
    state.draft = "3,5 mil"
    interview.save_interview(tmp_path, state)
    client = app.test_client()
    url = "/api/assistant/interview"
    command = {"action": "revise", "revision": 0, "answer": "Híbrido"}
    response = client.post(url, json=command)
    assert response.status_code == 400
    assert "rascunho" in response.json["error"]
    before = client.get(url).json["interview"]
    assert before["topic"] == "salary" and before["draft"] == "3,5 mil"
    assert before["preferences"]["work_modes"] == ["remote"]

    assert client.post(url, json={"action": "draft", "revision": 0, "draft": ""}).status_code == 200
    after = client.post(url, json=dict(command, revision=1)).json["interview"]
    assert after["topic"] == "locations" and after["draft"] == ""
    assert after["preferences"]["work_modes"] == ["hybrid"]


def test_adaptive_follow_up_requires_evidence(config, monkeypatch):
    state = interview.Interview(queue=["experience", "project"])
    answer = "Atuei em suporte na Oficina Exemplo."
    fact = dict(category="experience", text=answer, title="suporte",
                organization="Oficina Exemplo", start_date="", end_date="",
                proficiency="", technologies=[], source_excerpt=answer)
    extraction = {
        "facts": [fact], "follow_up": "Em que período você trabalhou com suporte na Oficina Exemplo?",
    }
    provider = Mock(side_effect=[
        json.dumps(extraction), json.dumps({"verdicts": [{"index": 0, "supported": True}]}),
    ])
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
    provider.side_effect = None
    provider.return_value = json.dumps({"facts": [fact], "follow_up": ""})
    with pytest.raises(ValueError, match="sem origem verificável"):
        interview.record_answer(state, config, new_answer, use_ai=True)
    assert state.model_dump() == before
    interview.record_answer(state, config, new_answer)
    assert state.topic == "project"
    assert state.facts[-1]["text"] == answer
    assert state.facts[-1]["source_excerpt"] == answer + "\n" + new_answer
    assert state.facts[-1]["start_date"] == "2020"
    assert state.facts[-1]["end_date"] == "2023"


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
    assert prompt["example"]
    assert prompt["revisable_prompt"] is None
    assert prompt["exchanges"][0]["answer"] == "Vendedor"
    answer = "Atendi clientes no balcão."
    interview.record_answer(old, config, answer)
    assert old.facts[0]["text"] == answer
    assert old.snapshot()["ai_allowed"] is False
    assert "Qual era o seu cargo" in old.question
    interview.save_interview(tmp_path, old)
    resumed = interview.load_interview(tmp_path)
    interview.record_answer(resumed, config, "Atendente")
    assert "empresa" in resumed.question
    interview.record_answer(resumed, config, None)
    assert "período" in resumed.question
    interview.record_answer(resumed, config, None)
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
    for prompt in ("cargo", "empresa", "período"):
        interview.record_answer(state, config, None)
        assert prompt in state.question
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


@pytest.mark.parametrize("answer", ["não", "Não.", "nunca fiz nenhum projeto", "não tenho nenhum", "ainda não", "não tenho projetos."])
@pytest.mark.parametrize("use_ai", [False, True])
def test_negative_project_answer_creates_no_fact_or_follow_up(config, monkeypatch, answer, use_ai):
    provider = Mock(side_effect=AssertionError("Uma negativa simples deve avançar localmente"))
    monkeypatch.setattr(interview, "invoke_llm", provider)
    state = interview.Interview(queue=["project", "education"])
    interview.record_answer(state, config, answer, use_ai=use_ai)
    assert state.facts == []
    assert state.topic == "education"
    assert not state.local_follow_up
    assert not state.follow_up
    assert state.exchanges[-1].answer == answer
    provider.assert_not_called()


def test_negative_clause_does_not_discard_a_positive_statement(config):
    state = interview.Interview(queue=["skill"])
    answer = "Não usei SAP, mas usei Excel."
    interview.record_answer(state, config, answer)
    assert state.facts[0]["text"] == answer
    assert state.facts[0]["source_excerpt"] == answer


def test_local_role_company_and_date_answers_stay_separate(config):
    state = interview.Interview(queue=["experience", "project"])
    task = "Conferia entregas e registrava os produtos no sistema."
    compound = "Auxiliar de estoque na Loja Exemplo, de 2023 a 2025"
    interview.record_answer(state, config, task)
    assert "cargo" in state.question
    interview.record_answer(state, config, compound)
    assert "empresa" in state.question
    assert state.facts[0]["title"] == "Auxiliar de estoque"
    assert state.facts[0]["organization"] == ""
    assert state.facts[0]["start_date"] == ""
    interview.record_answer(state, config, "Loja Exemplo")
    assert "período" in state.question
    interview.record_answer(state, config, "De 2023 a 2025.")
    assert state.topic == "project"
    fact, = state.facts
    assert fact["title"] == "Auxiliar de estoque"
    assert fact["organization"] == "Loja Exemplo"
    assert fact["start_date"] == "2023"
    assert fact["end_date"] == "2025"
    assert fact["text"] == task
    assert fact["source_excerpt"] == "\n".join([task, compound, "Loja Exemplo", "De 2023 a 2025."])
    assert not fact["confirmed"]


def test_ai_experience_with_no_follow_up_still_asks_for_missing_fields(config, monkeypatch):
    state = interview.Interview(queue=["experience", "project"])
    first = "Trabalhei como repositor e organizava mercadorias."
    payload = {
        "category": "experience", "title": "repositor", "organization": "",
        "start_date": "", "end_date": "", "text": first, "source_excerpt": first,
        "proficiency": "", "technologies": [],
    }
    provider = Mock(side_effect=[
        json.dumps({"facts": [payload], "follow_up": ""}),
        json.dumps({"verdicts": [{"index": 0, "supported": True}]}),
    ])
    monkeypatch.setattr(interview, "invoke_llm", provider)

    interview.record_answer(state, config, first, use_ai=True)
    assert "empresa" in state.question
    interview.record_answer(state, config, "Loja Exemplo")
    assert "período" in state.question
    interview.record_answer(state, config, "2021 a 2023")

    fact, = state.facts
    assert state.topic == "project"
    assert fact["title"] == "repositor"
    assert fact["organization"] == "Loja Exemplo"
    assert fact["start_date"] == "2021"
    assert fact["end_date"] == "2023"
    assert fact["source_excerpt"] == "\n".join([first, "Loja Exemplo", "2021 a 2023"])
    assert provider.call_count == 2



def test_old_negative_drafts_do_not_reappear_in_review(tmp_path):
    fact = {"id": "old-negative", "source": "Entrevista", "category": "project",
            "text": "Não.", "source_excerpt": "Não.", "confirmed": False}
    state = interview.Interview(
        queue=["project"], facts=[fact], local_follow_up="project_contribution",
        follow_up="Qual parte foi feita por você?",
        exchanges=[interview.Exchange(topic="project", question="Que projeto?", answer="Não.")],
    )
    interview.save_interview(tmp_path, state)
    resumed = interview.load_interview(tmp_path)
    assert resumed.facts == []
    assert not resumed.local_follow_up
    assert resumed.exchanges[0].answer == "Não."



def test_name_and_email_are_reviewable_locally_and_never_sent_in_ai_context(config, monkeypatch):
    provider = Mock(return_value=json.dumps({
        "facts": [], "follow_up": "", "next_topic": "",
    }))
    monkeypatch.setattr(interview, "invoke_llm", provider)
    state = interview.Interview(queue=["contact_name", "contact_email", "project"])
    interview.record_answer(state, config, "Ana Teste", use_ai=True)
    with pytest.raises(ValueError, match="e-mail válido"):
        interview.record_answer(state, config, "ana", use_ai=True)
    interview.record_answer(state, config, "ana@example.com", use_ai=True)
    provider.assert_not_called()
    assert state.snapshot()["contacts"] == {
        "first_name": "Ana", "last_name": "Teste", "email": "ana@example.com",
    }
    assert config.profile.email != "ana@example.com"

    interview.record_answer(state, config, "Sou Ana Teste, ana@example.com, e montei uma planilha.", use_ai=True)
    prompt = provider.call_args.args[0]
    assert "Ana Teste" not in prompt and "ana@example.com" not in prompt
    assert "montei uma planilha" in prompt
    assert not state.exchanges[0].used_ai and not state.exchanges[1].used_ai


def test_model_can_prioritize_remaining_topics_and_reuse_verified_answers(config, monkeypatch):
    state = interview.Interview(queue=["skill", "experience", "language", "project", "contact_name"])
    answer = "Falo espanhol avançado e uso Excel para planilhas."
    fact = dict(category="language", text="Falo espanhol avançado", title="espanhol",
                organization="", start_date="", end_date="", proficiency="avançado",
                technologies=[], source_excerpt="Falo espanhol avançado")
    provider = Mock(side_effect=[
        json.dumps({"facts": [fact], "follow_up": state.question, "next_topic": "project"}),
        json.dumps({"verdicts": [{"index": 0, "supported": True}]}),
    ])
    monkeypatch.setattr(interview, "invoke_llm", provider)
    interview.record_answer(state, config, answer, use_ai=True)
    assert state.queue == ["project", "experience", "contact_name"]
    assert not state.follow_up
    assert state.facts[0]["source_excerpt"] == "Falo espanhol avançado"
    assert not state.facts[0]["confirmed"]
    prompt = provider.call_args_list[0].args[0]
    assert "remaining_topics" in prompt and "contact_name" not in prompt


def test_ai_turn_requires_saved_interview_permission(tmp_path, monkeypatch):
    import app_state
    from app import app

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    interview.save_interview(tmp_path, interview.Interview(queue=["project"]))
    provider = Mock(side_effect=AssertionError("A IA não pode receber uma resposta sem autorização"))
    monkeypatch.setattr(interview, "invoke_llm", provider)
    response = app.test_client().post(
        "/api/assistant/interview",
        headers={"Authorization": f"Bearer {app_state.api_token}"},
        json={"action": "answer", "revision": 0, "answer": "Montei uma planilha.", "use_ai": True},
    )
    assert response.status_code == 403
    assert interview.load_interview(tmp_path).revision == 0
    provider.assert_not_called()
