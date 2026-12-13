"""Legacy and downloaded resume versions enforce current disclosure rules."""

import json
from pathlib import Path
from unittest.mock import Mock

from docx import Document
from PyPDF2 import PdfReader

from config.settings import AppConfig, CareerEntry, save_config
from core.assisted_matching import evaluate
from core.assisted_workflow import generate_resume, get_job, persist_job
from core.job_discovery import normalize_job
from db.database import Database


def test_resumes_created_before_a_privacy_rule_require_regeneration(
    tmp_path, monkeypatch, valid_app_config_data,
):
    import app_state
    from app import app

    monkeypatch.setenv("AUTOAPPLY_DATA_DIR", str(tmp_path))
    db = Database(tmp_path / "history.db")
    monkeypatch.setattr(app_state, "db", db)
    target = "Cliente Sigiloso Arco"
    safe_text = "Organizei entregas de mercadorias e validei a documentação de transporte."
    config = AppConfig.model_validate(valid_app_config_data)
    config.profile.career_entries = [
        CareerEntry(id="public", category="experience", text=safe_text, confirmed=True),
        CareerEntry(
            id="protected", category="experience",
            text=f"Gerenciei a conta de {target} durante a implantação da plataforma.",
            confirmed=True,
        ),
    ]
    original = normalize_job("lever", "acme", {
        "id": "resume-example",
        "text": "Logistics Analyst",
        "descriptionPlain": f"Manage transport records and shipments. Customer example: {target}.",
        "hostedUrl": "https://jobs.lever.co/acme/resume-example",
        "workplaceType": "remote",
    }, "Acme")
    assessment = evaluate(config.profile, config.search_criteria, original)
    vacancy = get_job(db, persist_job(db, original, assessment))
    save_config(config)
    first = generate_resume(db, config, vacancy, tmp_path)
    client = app.test_client()

    config.profile.generation_constraints = [{"text": f"Não divulgar o nome {target} no currículo."}]
    save_config(config)
    for extension in ("pdf", "docx", "provenance"):
        old = client.get(f"/api/assistant/resumes/{first['version_id']}/{extension}")
        assert old.status_code == 409

    provider = Mock(return_value=json.dumps(["public"]))
    monkeypatch.setattr("core.ai_engine.invoke_llm", provider)
    second = generate_resume(db, config, vacancy, tmp_path, use_ai=True)
    assert second["version_id"] != first["version_id"]
    assert safe_text in provider.call_args.args[0]
    assert target not in provider.call_args.args[0]

    version = second["version_id"]
    pdf = client.get(f"/api/assistant/resumes/{version}/pdf")
    docx = client.get(f"/api/assistant/resumes/{version}/docx")
    provenance = client.get(f"/api/assistant/resumes/{version}/provenance")
    assert pdf.status_code == docx.status_code == provenance.status_code == 200
    with db._connect() as conn:
        row = conn.execute(
            """SELECT v.resume_pdf_path, r.docx_path FROM resume_versions v
               JOIN assisted_resumes r ON r.version_id=v.id WHERE v.id=?""",
            (version,),
        ).fetchone()
    pdf_text = " ".join(" ".join(page.extract_text().split()) for page in PdfReader(row[0]).pages)
    docx_text = " ".join(paragraph.text for paragraph in Document(Path(row[1])).paragraphs)
    assert safe_text in pdf_text and safe_text in docx_text
    assert target not in pdf_text and target not in docx_text
    assert target not in provenance.get_data(as_text=True)
    assert provenance.json["disclosure_revision"]
