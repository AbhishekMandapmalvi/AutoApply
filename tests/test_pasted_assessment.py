"""The pasted-job comparison grounds each requirement and citation independently."""

import json
from unittest.mock import Mock

import pytest

from config.settings import CareerEntry, UserProfile
from core import pasted_assessment as assessment


@pytest.fixture
def profile():
    return UserProfile(
        first_name="Candidata",
        last_name="Sigilosa",
        email="email-pessoal@example.invalid",
        phone="11912345678",
        address_line1="Rua dos Dados 340",
        city="Residência Privada",
        state="Estado Privado",
        bio="Biografia fora da análise",
        career_entries=[
            CareerEntry(
                id="inventory",
                text="Organizei contagens mensais e controle de estoque.",
                title="Auxiliar de almoxarifado",
                organization="Loja Exemplo",
                confirmed=True,
                source_excerpt="Trecho de origem privado",
                activities=[
                    dict(
                        title="Inventário",
                        text="Conferi a entrada de produtos e registrei divergências.",
                    )
                ],
            ),
            CareerEntry(
                id="draft",
                text="Domino Excel avançado, SAP e processos de compras.",
                confirmed=False,
            ),
            CareerEntry(
                id="privacy",
                text=(
                    "Candidata Sigilosa preparou relatórios por email-pessoal@example.invalid."
                    " Telefone 11912345678. Contato alternativo: outro@example.invalid."
                ),
                confirmed=True,
            ),
        ],
    )


def mock_provider(monkeypatch, requirements, language="pt-BR"):
    provider = Mock(return_value=json.dumps(dict(language=language, requirements=requirements)))
    monkeypatch.setattr(assessment, "invoke_llm", provider)
    return provider


def requirement(text, evidence=(), priority="required"):
    return {"text": text, "priority": priority, "evidence": list(evidence)}


def test_inventory_job_keeps_required_excel_and_sap_gaps(profile, monkeypatch):
    source = (
        "Vaga de estoque\nRequisitos obrigatórios:\n- Controle de estoque\n"
        "- Excel avançado\n- Operação do SAP\nDiferencial:\n- Experiência em compras."
    )
    provider = mock_provider(
        monkeypatch,
        [
            requirement(
                "Controle de estoque", [dict(fact_id="inventory", quote="controle de estoque")]
            ),
            requirement("Excel avançado", [dict(fact_id="draft", quote="Excel avançado")]),
            requirement("Operação do SAP", [dict(fact_id="inventory", quote="Operação do SAP")]),
            requirement("Experiência em compras", priority="preferred"),
        ],
    )
    result = assessment.assess_pasted_job(profile, source, None)
    assert result["language"] == "pt-BR"
    assert [
        row["text"]
        for row in result["requirements"]
        if row["priority"] == "required" and row["status"] == "no_evidence"
    ] == ["Excel avançado", "Operação do SAP"]
    assert result["requirements"][0]["evidence"] == [
        {"fact_id": "inventory", "quote": "controle de estoque"}
    ]
    assert result["requirements"][-1] == dict(
        text="Experiência em compras", priority="preferred", status="no_evidence", evidence=[]
    )
    assert provider.call_count == 1
    prompt = provider.call_args.args[0]
    for value in (
        "Candidata Sigilosa",
        "email-pessoal@example.invalid",
        "11912345678",
        "Rua dos Dados 340",
        "Residência Privada",
        "Estado Privado",
        "Biografia fora da análise",
        "outro@example.invalid",
        "Trecho de origem privado",
        "Domino Excel",
        '"draft"',
    ):
        assert value not in prompt
    assert provider.call_args.kwargs["response_format"]["strict"] is True


def test_english_source_and_activity_quotes_allow_normalized_whitespace(profile, monkeypatch):
    description = "Warehouse associate\nRequired: record\n inventory discrepancies."
    citation = dict(fact_id="inventory", quote="registrei\n divergências")
    mock_provider(
        monkeypatch,
        [requirement("record inventory discrepancies", [citation, citation])],
        language="en",
    )
    result = assessment.assess_pasted_job(profile, description, None)
    assert result == {
        "language": "en",
        "requirements": [
            {
                "text": "record inventory discrepancies",
                "priority": "required",
                "status": "supported",
                "evidence": [{"fact_id": "inventory", "quote": "registrei divergências"}],
            }
        ],
    }


@pytest.mark.parametrize("description", ["", "Estágio TI", "https://example.invalid/vaga"])
def test_asks_for_full_text_before_calling_provider(profile, monkeypatch, description):
    provider = mock_provider(monkeypatch, [])
    with pytest.raises(ValueError, match="descrição completa"):
        assessment.assess_pasted_job(profile, description, None)
    provider.assert_not_called()


def test_requirements_must_be_verbatim_and_cannot_be_empty(profile, monkeypatch):
    description = "Vaga de estoque. Requisito: Excel avançado."
    mock_provider(monkeypatch, [requirement("domínio de planilhas")])
    with pytest.raises(ValueError, match="sem trecho correspondente"):
        assessment.assess_pasted_job(profile, description, None)

    mock_provider(monkeypatch, [])
    with pytest.raises(ValueError, match="descrição completa"):
        assessment.assess_pasted_job(profile, description, None)


def test_model_cannot_cite_unknown_fact_or_partial_word(profile, monkeypatch):
    description = "Vaga de almoxarifado. Domínio de Excel é obrigatório."
    mock_provider(
        monkeypatch,
        [
            requirement(
                "Domínio de Excel",
                [
                    dict(fact_id="inventado", quote="controle de estoque"),
                    dict(fact_id="inventory", quote="estoq"),
                    dict(fact_id="privacy", quote="[dado omitido]"),
                ],
            )
        ],
    )
    result = assessment.assess_pasted_job(profile, description, None)
    assert result["requirements"][0]["status"] == "no_evidence"
    assert result["requirements"][0]["evidence"] == []
