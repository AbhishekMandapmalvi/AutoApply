"""Verify that professional paraphrases stay grounded in the applicant's answer."""

import json
from unittest.mock import Mock

import pytest

from config.settings import AppConfig
from core import interview


def _record(answer, rewrite, *, title=""):
    return json.dumps({
        "facts": [{
            "category": "experience", "text": rewrite, "title": title, "organization": "",
            "start_date": "", "end_date": "", "proficiency": "", "technologies": [],
            "source_excerpt": answer,
        }],
        "follow_up": "", "next_topic": "",
    })


@pytest.fixture
def config(valid_app_config_data):
    return AppConfig.model_validate(valid_app_config_data)


@pytest.mark.parametrize(("answer", "rewrite"), [
    (
        "Eu checava as fissuras nas peças de cerâmica e ajustava as curvas de queima.",
        "Fazia controle de qualidade em cerâmica e ajustava os ciclos de queima.",
    ),
    (
        "Recebia as crianças na entrada e, quando ficavam agitadas, ajudava a voltar pra roda.",
        "Acolhia as crianças e auxiliava na retomada das atividades em grupo.",
    ),
])
def test_accepts_grounded_paraphrases_across_professions(monkeypatch, config, answer, rewrite):
    verifier = {"verdicts": [{"index": 0, "supported": True}]}
    provider = Mock(side_effect=[_record(answer, rewrite), json.dumps(verifier)])
    monkeypatch.setattr(interview, "invoke_llm", provider)
    state = interview.Interview(queue=["experience"])

    interview.record_answer(state, config, answer, use_ai=True)

    assert state.facts[0]["text"] == rewrite
    assert state.facts[0]["source_excerpt"] == answer
    assert not state.facts[0]["confirmed"]
    assert provider.call_args.kwargs["response_format"]["name"] == "interview_grounding"


def test_does_not_turn_assisting_into_a_formal_role(monkeypatch, config):
    answer = "Acompanhei a enfermeira durante o atendimento e observei a triagem."
    verifier = {"verdicts": [{"index": 0, "supported": False}]}
    provider = Mock(side_effect=[_record(answer, answer, title="enfermeira"), json.dumps(verifier)])
    monkeypatch.setattr(interview, "invoke_llm", provider)
    state = interview.Interview(queue=["experience"])

    with pytest.raises(ValueError, match="sem origem verificável"):
        interview.record_answer(state, config, answer, use_ai=True)

    assert not state.facts and not state.exchanges


def test_rejects_invented_numbers_before_semantic_verification(monkeypatch, config):
    answer = "Adaptei moldes e conferi o caimento antes de costurar as peças."
    provider = Mock(return_value=_record(answer, "Ajustei o caimento de 30 peças por dia."))
    monkeypatch.setattr(interview, "invoke_llm", provider)
    state = interview.Interview(queue=["experience"])

    with pytest.raises(ValueError, match="sem origem verificável"):
        interview.record_answer(state, config, answer, use_ai=True)

    assert not state.facts and not state.exchanges
    provider.assert_called_once()


def test_experience_follow_up_keeps_new_verified_details_in_profile(monkeypatch, config):
    first = "Restaurava vitrais de igrejas."
    answer = "Separava as peças trincadas e refazia as emendas de chumbo."
    rewrite = "Identificava peças com trincas e restaurava as emendas de chumbo."
    initial = json.loads(_record(first, first))
    initial["follow_up"] = "Como você restaurava os vitrais?"
    verifier = {"verdicts": [{"index": 0, "supported": True}]}
    provider = Mock(side_effect=[json.dumps(initial), _record(answer, rewrite), json.dumps(verifier)])
    monkeypatch.setattr(interview, "invoke_llm", provider)
    state = interview.Interview(queue=["experience"])

    interview.record_answer(state, config, first, use_ai=True)
    interview.record_answer(state, config, answer, use_ai=True)

    fact, = state.facts
    assert fact["text"] == f"{first}\n{rewrite}"
    assert fact["source_excerpt"] == f"{first}\n{answer}"
