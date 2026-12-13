"""Regression for locally enforced named disclosure and grounded skill evidence."""

import json
from unittest.mock import Mock

import pytest
from docx import Document
from PyPDF2 import PdfReader

from config.settings import AppConfig, CareerEntry
from core.disclosure import disclosure_filter, disclosure_revision, profile_for_resume
from core.pasted_assessment import assess_pasted_job
from core.pasted_resume import draft_pasted_resume, export_pasted_resume

CONFIDENTIAL = "Cliente Sigiloso Arco"
PUBLIC_FACT = "Conferi entradas e registrei divergências de estoque diariamente."


@pytest.fixture
def config():
    return AppConfig(
        profile={
            "first_name": "Lia",
            "last_name": "Teste",
            "email": "lia@example.invalid",
            "phone": "",
            "city": "",
            "state": "",
            "bio": "",
            "career_entries": [
                {
                    "id": "public",
                    "confirmed": True,
                    "organization": CONFIDENTIAL,
                    "title": "Auxiliar de estoque",
                    "text": PUBLIC_FACT,
                    "source_excerpt": f"{PUBLIC_FACT} {CONFIDENTIAL}",
                    "activities": [
                        {"title": "Prospecção", "text": f"Atendi o {CONFIDENTIAL}."},
                        {"title": "Inventário", "text": "Organizei caixas no armazém."},
                    ],
                },
                {
                    "id": "confidential",
                    "confirmed": True,
                    "text": f"Participei de uma auditoria do {CONFIDENTIAL}.",
                },
            ],
            "generation_constraints": [
                {"text": f"Não divulgar o nome {CONFIDENTIAL} no currículo"}
            ],
        },
        search_criteria={"job_titles": [], "locations": []},
    )


def test_disclosure_preserves_unaffected_facts_and_original_profile(config):
    profile = config.profile
    clean = disclosure_filter(profile)
    assert clean("Para CLIENTE-SIGILOSO-ÁRCO.") == "Para [dado omitido]."
    assert clean("Cliente Sigiloso Arcobaleno") == "Cliente Sigiloso Arcobaleno"
    public = profile_for_resume(profile)
    serialized = public.model_dump_json()
    assert CONFIDENTIAL not in serialized
    assert "Organizei caixas" in serialized and PUBLIC_FACT in serialized
    assert len(public.career_entries) == 1
    assert profile.career_entries[0].organization == CONFIDENTIAL
    assert disclosure_revision(profile)
    assert CONFIDENTIAL.casefold() not in disclosure_revision(profile)


def test_unresolved_named_disclosure_requests_the_exact_name_before_provider(config, monkeypatch):
    config.profile.generation_constraints = [{"text": "Não divulgar o nome do cliente"}]
    provider = Mock()
    monkeypatch.setattr("core.pasted_assessment.invoke_llm", provider)
    with pytest.raises(ValueError, match="nome exato"):
        assess_pasted_job(config.profile, "Obrigatório ter experiência em estoque.", None)
    provider.assert_not_called()
    config.profile.generation_constraints = [{"text": 'Omitir o nome "sigiloso arco"'}]
    assert disclosure_filter(config.profile)(f"Atuei para {CONFIDENTIAL}.") == (
        "Atuei para Cliente [dado omitido]."
    )


def test_named_disclosure_never_reaches_pasted_job_prompts_or_exports(
    config, monkeypatch, tmp_path
):
    comparison = Mock(
        return_value=json.dumps(
            {
                "language": "pt-BR",
                "requirements": [
                    {
                        "text": "registre divergências de estoque",
                        "priority": "required",
                        "evidence": [
                            {"fact_id": "public", "quote": "registrei divergências de estoque"}
                        ],
                    }
                ],
            }
        )
    )
    drafting = Mock(
        return_value=json.dumps(
            {"claims": [{"fact_id": "public", "excerpt": PUBLIC_FACT, "text": PUBLIC_FACT}]}
        )
    )
    monkeypatch.setattr("core.pasted_assessment.invoke_llm", comparison)
    monkeypatch.setattr("core.pasted_resume.invoke_llm", drafting)
    job = {
        "title": "Vaga de estoque",
        "description": f"Vaga do {CONFIDENTIAL}. Requisito: registre divergências de estoque.",
    }
    assessment = assess_pasted_job(config.profile, job["description"], None)
    draft = draft_pasted_resume(config, job, assessment, use_ai=True)
    assert all(
        CONFIDENTIAL not in call.args[0]
        for provider in (comparison, drafting)
        for call in provider.call_args_list
    )
    assert CONFIDENTIAL not in json.dumps(draft, ensure_ascii=False)
    assert draft["claims"][0]["text"] == PUBLIC_FACT
    target = tmp_path / "export"
    export_pasted_resume(config, draft, target)
    pdf = " ".join(page.extract_text() for page in PdfReader(str(target / "resume.pdf")).pages)
    docx = " ".join(p.text for p in Document(target / "resume.docx").paragraphs)
    provenance = (target / "provenance.json").read_text(encoding="utf-8")
    assert CONFIDENTIAL not in pdf and CONFIDENTIAL not in docx and CONFIDENTIAL not in provenance

    draft["claims"][0]["text"] += f" {CONFIDENTIAL}."
    with pytest.raises(ValueError, match="material protegido"):
        export_pasted_resume(config, draft, tmp_path / "unsafe")


@pytest.mark.parametrize(
    "fact,quote,expected",
    [
        ("Não usei SAP.", "usei SAP", "no_evidence"),
        ("Organizei caixas no armazém.", "Organizei caixas", "no_evidence"),
        ("Nunca trabalhei com SAP.", "SAP", "no_evidence"),
        ("Usei SAP para inventário, mas não Excel.", "Usei SAP para inventário", "supported"),
    ],
)
def test_tool_requirement_rejects_negated_and_irrelevant_quotes(
    config, monkeypatch, fact, quote, expected
):
    profile = config.profile
    profile.career_entries.append(CareerEntry(id="tested", text=fact, confirmed=True))
    monkeypatch.setattr(
        "core.pasted_assessment.invoke_llm",
        Mock(
            return_value=json.dumps(
                {
                    "language": "pt-BR",
                    "requirements": [
                        {
                            "text": "domínio de SAP",
                            "priority": "required",
                            "evidence": [{"fact_id": "tested", "quote": quote}],
                        }
                    ],
                }
            )
        ),
    )
    result = assess_pasted_job(profile, "É obrigatório ter domínio de SAP.", None)
    assert result["requirements"][0]["status"] == expected


def test_legacy_resume_omits_named_disclosure_from_prompt_and_files(config, monkeypatch, tmp_path):
    from pathlib import Path

    from core.assisted_workflow import generate_resume
    from db.database import Database

    db = Database(tmp_path / "test.db")
    job = {
        "id": 123,
        "title": "Vaga de estoque",
        "company": "Loja de Teste",
        "description": f"Conferência de estoque para o {CONFIDENTIAL}.",
    }
    model = Mock(return_value='["public"]')
    monkeypatch.setattr("core.ai_engine.invoke_llm", model)
    config.llm.provider = "openai"
    result = generate_resume(db, config, job, tmp_path, use_ai=True)
    prompt = model.call_args.args[0]
    assert PUBLIC_FACT in prompt and CONFIDENTIAL not in prompt
    version = db.get_resume_version(result["version_id"])
    folder = Path(version["resume_pdf_path"]).parent
    pdf = " ".join(page.extract_text() for page in PdfReader(str(folder / "resume.pdf")).pages)
    docx = " ".join(p.text for p in Document(folder / "resume.docx").paragraphs)
    provenance = (folder / "provenance.json").read_text(encoding="utf-8")
    assert PUBLIC_FACT in pdf and PUBLIC_FACT in docx
    assert CONFIDENTIAL not in pdf and CONFIDENTIAL not in docx and CONFIDENTIAL not in provenance
