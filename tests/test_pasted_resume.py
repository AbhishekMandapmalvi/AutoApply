"""Pasted résumé evidence validation and PDF/DOCX consistency."""

import json
from unittest.mock import Mock

import pytest
from docx import Document
from PyPDF2 import PdfReader

from config.settings import AppConfig
from core.pasted_resume import draft_pasted_resume, export_pasted_resume


@pytest.fixture
def resume_case():
    config = AppConfig(
        profile={
            "first_name": "Maria",
            "last_name": "Diniz",
            "email": "maria@example.invalid",
            "phone": "",
            "city": "",
            "state": "",
            "bio": "",
            "career_entries": [
                {
                    "id": "stock",
                    "text": "Conferi produtos e atualizei as planilhas do estoque.",
                    "category": "experience",
                    "organization": "Loja Exemplo",
                    "title": "Assistente de estoque",
                    "start_date": "2024-05",
                    "end_date": "2025-06",
                    "confirmed": True,
                    "source": "Entrevista",
                },
                {
                    "id": "unconfirmed",
                    "text": "Usei SAP e fui responsável por compras internacionais.",
                    "category": "experience",
                    "confirmed": False,
                    "source": "Currículo",
                },
            ],
        },
        search_criteria={"job_titles": [], "locations": []},
    )
    job = {
        "title": "Inventory assistant",
        "description": "Inventory assistant. Applicants must keep inventory spreadsheets current.",
    }
    assessment = {
        "language": "en",
        "requirements": [
            {
                "text": "Keep inventory spreadsheets current",
                "status": "supported",
                "priority": "required",
                "evidence": [{"fact_id": "stock", "quote": "atualizei as planilhas"}],
            },
            {
                "text": "SAP expertise",
                "status": "no_evidence",
                "priority": "required",
                "evidence": [],
            },
        ],
    }
    return config, job, assessment


def candidate(
    text, fact_id="stock", excerpt="Conferi produtos e atualizei as planilhas do estoque."
):
    return json.dumps({"claims": [{"fact_id": fact_id, "excerpt": excerpt, "text": text}]})


def test_pasted_resume_translated_draft_and_approved_exports_match_review(
    resume_case, monkeypatch, tmp_path
):
    translated = "Checked products and updated inventory spreadsheets."
    provider = Mock(
        side_effect=[
            candidate(translated),
            json.dumps({"verdicts": [{"claim_index": 0, "supported": True}]}),
        ]
    )
    monkeypatch.setattr("core.pasted_resume.invoke_llm", provider)
    config, job, assessment = resume_case
    draft = draft_pasted_resume(config, job, assessment, use_ai=True)
    claim = draft["claims"][0]
    assert draft["language"] == draft["content_language"] == "en"
    assert claim["text"] == translated
    assert claim["section"] == "Experience"
    assert claim["heading"] == "Loja Exemplo - Assistente de estoque"
    assert claim["fact_ids"] == ["stock"]
    assert claim["evidence"][0]["excerpt"].startswith("Conferi produtos")
    assert [call.kwargs["response_format"]["strict"] for call in provider.call_args_list] == [
        True,
        True,
    ]
    for call in provider.call_args_list:
        prompt = call.args[0]
        assert "Maria" not in prompt and "maria@example.invalid" not in prompt
        assert "SAP" not in prompt and "compras internacionais" not in prompt
    assert not list(tmp_path.iterdir())
    target = tmp_path / "export"
    result = export_pasted_resume(config, draft, target)
    assert result["validation"]["valid"]
    pdf = PdfReader(str(target / "resume.pdf"))
    pdf_text = " ".join(" ".join(page.extract_text().split()) for page in pdf.pages)
    docx = Document(target / "resume.docx")
    docx_text = " ".join(p.text for p in docx.paragraphs)
    assert translated in pdf_text and translated in docx_text
    assert "2024-05 — 2025-06" in pdf_text and "2024-05 — 2025-06" in docx_text
    assert "SAP" not in pdf_text and "SAP" not in docx_text
    assert len(docx.tables) == 0 and len(docx.inline_shapes) == 0
    provenance = json.loads((target / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["claims"] == draft["claims"]
    assert provider.call_count == 2


@pytest.mark.parametrize("fact_id", ["unconfirmed", "fabricated"])
def test_pasted_resume_rejects_unknown_and_unconfirmed_references(
    resume_case, monkeypatch, fact_id
):
    provider = Mock(return_value=candidate("Worked in inventory.", fact_id))
    monkeypatch.setattr("core.pasted_resume.invoke_llm", provider)
    with pytest.raises(ValueError, match="fato que não está confirmado"):
        draft_pasted_resume(*resume_case, use_ai=True)
    provider.assert_called_once()


def test_pasted_resume_rejects_fabricated_numbers_and_wrong_excerpts(resume_case, monkeypatch):
    provider = Mock(return_value=candidate("Kept 2,000 items up to date."))
    monkeypatch.setattr("core.pasted_resume.invoke_llm", provider)
    with pytest.raises(ValueError, match="números sem respaldo"):
        draft_pasted_resume(*resume_case, use_ai=True)
    provider.return_value = candidate("Used SAP regularly.", excerpt="Usei SAP regularmente.")
    with pytest.raises(ValueError, match="trecho não fornecido"):
        draft_pasted_resume(*resume_case, use_ai=True)


def test_pasted_resume_preserves_negation_and_rejects_semantic_invention(resume_case, monkeypatch):
    config, _, _ = resume_case
    config.profile.career_entries[0].text = "Não fiz compras nem negociação com fornecedores."
    # The quotation is literal in isolation but drops the candidate's negation.
    provider = Mock(
        side_effect=[
            candidate("negociação com fornecedores", excerpt="negociação com fornecedores"),
            json.dumps({"verdicts": [{"claim_index": 0, "supported": False}]}),
        ]
    )
    monkeypatch.setattr("core.pasted_resume.invoke_llm", provider)
    with pytest.raises(ValueError, match="sem respaldo no texto original"):
        draft_pasted_resume(*resume_case, use_ai=True)
    assert "Não fiz compras" in provider.call_args.args[0]


def test_pasted_resume_rejects_unsupported_skill_with_a_real_id(resume_case, monkeypatch):
    provider = Mock(
        side_effect=[
            candidate("Performed advanced work with SAP."),
            json.dumps({"verdicts": [{"claim_index": 0, "supported": False}]}),
        ]
    )
    monkeypatch.setattr("core.pasted_resume.invoke_llm", provider)
    with pytest.raises(ValueError, match="sem respaldo no texto original"):
        draft_pasted_resume(*resume_case, use_ai=True)


def test_pasted_resume_local_draft_flags_original_and_stale_facts_cannot_export(
    resume_case, tmp_path, monkeypatch
):
    config, _, _ = resume_case
    provider = Mock(side_effect=AssertionError("A local draft never contacts the provider."))
    monkeypatch.setattr("core.pasted_resume.invoke_llm", provider)
    draft = draft_pasted_resume(*resume_case)
    assert draft["content_language"] == "original"
    assert [claim["text"] for claim in draft["claims"]] == [
        config.profile.career_entries[0].text,
    ]
    config.profile.career_entries[0].confirmed = False
    target = tmp_path / "export"
    with pytest.raises(ValueError, match="fato que não está confirmado"):
        export_pasted_resume(config, draft, target)
    assert not target.exists()
    provider.assert_not_called()
