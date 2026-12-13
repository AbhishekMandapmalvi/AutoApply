"""Paste a vacancy, compare facts, and review each resume claim before export."""

import hashlib
import json
import uuid
from pathlib import Path
from typing import Annotated

from flask import Blueprint, abort, jsonify, request, send_file
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from requests import RequestException

import app_state
from config.settings import get_data_dir
from core.ai_configuration import public_llm
from core.assisted_workflow import STATES, encode, get_job
from core.disclosure import disclosure_revision
from core.job_discovery import canonical_url, fetch_board, now
from core.pasted_assessment import (
    MAX_DESCRIPTION_LENGTH,
    assess_pasted_job,
    validate_pasted_description,
)
from core.pasted_resume import draft_pasted_resume, export_pasted_resume
from core.web_job_sources import source_reference
from routes.assistant import _task, current_config

pasted_jobs_bp = Blueprint("pasted_jobs", __name__, url_prefix="/api/assistant/pasted-jobs")
_ANALYSIS_REVISION = 2


class Vacancy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=160)
    company: str = Field(default="", max_length=160)
    url: str = Field(default="", max_length=2048)
    description: str = Field(min_length=1, max_length=MAX_DESCRIPTION_LENGTH)
    application_id: Annotated[int, Field(strict=True, gt=0)] | None = None


class VacancyLink(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=2048)


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force: StrictBool = False


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[Annotated[int, Field(strict=True, ge=0)]] = Field(min_length=1, max_length=200)


def _key(value) -> str:
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def _profile_key(config) -> str:
    profile = config.profile.model_dump()
    profile["career_entries"] = [entry for entry in profile["career_entries"] if entry["confirmed"]]
    return _key((_ANALYSIS_REVISION, profile, config.search_criteria.resume_language))


def _job(job_id: int):
    with app_state.db._connect() as conn:
        row = conn.execute(
            """SELECT p.*, COALESCE(a.status, p.status) AS current_status
               FROM pasted_jobs p LEFT JOIN applications a ON a.id=p.application_id WHERE p.id=?""",
            (job_id,),
        ).fetchone()
    if not row:
        abort(404, description="Vaga colada não encontrada.")
    return row


def _check_current(row, config):
    if row["profile_key"] != _profile_key(config):
        abort(409, description="O perfil ou a validação mudou. Analise a descrição novamente.")


def _check_ai(config):
    if not public_llm(config.llm)["available"]:
        abort(422, description="Configure um provedor de IA em Configurações para analisar a vaga e preparar o currículo.")


def _export_folder(job_id: int, token: str) -> Path:
    return get_data_dir() / "outputs" / "vagas-coladas" / str(job_id) / token


@pasted_jobs_bp.get("")
def list_pasted():
    with app_state.db._connect() as conn:
        rows = conn.execute(
            """SELECT p.id, p.title, p.company, p.updated_at, p.application_id,
                      COALESCE(a.status, p.status) AS status
               FROM pasted_jobs p LEFT JOIN applications a ON a.id=p.application_id
               ORDER BY p.updated_at DESC, p.id DESC"""
        ).fetchall()
    return jsonify(jobs=[dict(row) for row in rows])


@pasted_jobs_bp.get("/<int:job_id>")
def get_pasted(job_id):
    row = _job(job_id)
    config = current_config()
    stale = row["profile_key"] != _profile_key(config)
    vacancy = {
        key: row[key]
        for key in ("id", "title", "company", "url", "description", "updated_at", "application_id")
    }
    vacancy["status"] = row["current_status"]
    revision = disclosure_revision(config.profile)
    with app_state.db._connect() as conn:
        versions = [
            dict(token=version["token"], created_at=version["created_at"],
                 available=(version["disclosure_revision"] or "") == revision)
            for version in conn.execute(
                """SELECT token, created_at, disclosure_revision FROM pasted_resume_exports
                   WHERE job_id=? ORDER BY created_at DESC, rowid DESC""",
                (job_id,),
            )
        ]
    return jsonify(
        job=vacancy,
        versions=versions,
        stale=stale,
        assessment=None if stale else json.loads(row["assessment"]),
        draft=json.loads(row["draft"]) if row["draft"] and not stale else None,
        approved=bool(row["export_token"] and not stale),
        selected_claims=json.loads(row["selected_claims"]) if row["selected_claims"] and not stale else [],
    )


@pasted_jobs_bp.patch("/<int:job_id>")
def update_status(job_id):
    row = _job(job_id)
    params = request.get_json(silent=True)
    state = params.get("status") if isinstance(params, dict) else None
    if not isinstance(state, str) or state not in STATES:
        abort(400, description="Estado de candidatura inválido.")
    if row["application_id"] is not None:
        app_state.db.update_status(row["application_id"], state)
    else:
        with app_state.db._connect() as conn:
            conn.execute("UPDATE pasted_jobs SET status=?, updated_at=? WHERE id=?", (state, now(), job_id))
    return jsonify(status=state)


@pasted_jobs_bp.post("/from-link")
def import_link():
    try:
        payload = VacancyLink.model_validate(request.get_json(silent=True))
    except ValidationError:
        abort(400, description="Informe o link da vaga.")
    reference = source_reference(payload.url)
    incomplete = "Não foi possível obter a descrição completa pelo link. Abra a vaga e cole a descrição aqui."
    if not reference:
        abort(400, description=incomplete)

    def fetch():
        source, board, source_id = reference
        try:
            candidates = fetch_board(source, board)
        except (RequestException, ValueError, TypeError, KeyError):
            raise ValueError(incomplete) from None
        job = next((item for item in candidates if item["source_id"] == source_id), None)
        if not job or len(job["description"]) > MAX_DESCRIPTION_LENGTH:
            raise ValueError(incomplete)
        text = validate_pasted_description(job["description"])
        return {"title": job["title"], "company": job["company"], "description": text, "url": payload.url}

    return _task(fetch)


@pasted_jobs_bp.post("")
def compare_pasted():
    try:
        vacancy = Vacancy.model_validate(request.get_json(silent=True))
        description = validate_pasted_description(vacancy.description)
    except ValidationError:
        abort(400, description="Informe o cargo e cole a descrição completa da vaga, com até 50 mil caracteres.")
    except ValueError as error:
        abort(400, description=str(error))
    try:
        normalized_url = canonical_url(vacancy.url)
    except ValueError:
        normalized_url = ""
    if vacancy.url and not normalized_url:
        abort(400, description="Informe um link HTTPS válido ou deixe o campo em branco.")
    if vacancy.application_id is not None:
        found = get_job(app_state.db, vacancy.application_id)
        if not found or not normalized_url or normalized_url not in {
            canonical_url(found.get(key))
            for key in ("apply_url", "original_url", "web_original_url")
        }:
            abort(409, description="O link mudou. Abra a vaga novamente para vincular a candidatura.")
    job = vacancy.model_dump()
    job["description"] = description
    config = current_config()
    if not config.ai_consent.assessment:
        abort(403, description="Ative a autorização de comparação de vagas em Configurações.")
    _check_ai(config)
    profile_key = _profile_key(config)
    reference = normalized_url or (job["title"].casefold(), job["company"].casefold())
    content_key = _key((reference, " ".join(description.split())))

    def compare():
        with app_state.db._connect() as conn:
            entry = conn.execute(
                "SELECT id, profile_key FROM pasted_jobs WHERE content_key=?", (content_key,)
            ).fetchone()
        if entry and entry["profile_key"] == profile_key:
            with app_state.db._connect() as conn:
                conn.execute(
                    """UPDATE pasted_jobs SET title=?, company=?, url=?,
                       application_id=COALESCE(?, application_id) WHERE id=?""",
                    (job["title"], job["company"], job["url"], job["application_id"], entry["id"]),
                )
            return {"job_id": entry["id"]}
        assessment = assess_pasted_job(config.profile, description, config.llm)
        if _profile_key(current_config()) != profile_key:
            raise ValueError("O perfil mudou durante a análise. Tente novamente.")
        with app_state.db._connect() as conn:
            row = conn.execute(
                """INSERT INTO pasted_jobs
                (content_key, profile_key, title, company, url, description, assessment, updated_at, application_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_key) DO UPDATE SET
                    profile_key=excluded.profile_key, title=excluded.title, company=excluded.company,
                    url=excluded.url, description=excluded.description,
                    assessment=excluded.assessment, updated_at=excluded.updated_at,
                    application_id=COALESCE(excluded.application_id, pasted_jobs.application_id),
                    draft=NULL, export_token=NULL, selected_claims=NULL
                RETURNING id""",
                (content_key, profile_key, job["title"], job["company"], job["url"],
                 description, encode(assessment), now(), job["application_id"]),
            ).fetchone()
            return {"job_id": row["id"]}

    return _task(compare)


@pasted_jobs_bp.post("/<int:job_id>/draft")
def prepare_pasted(job_id):
    row, config = _job(job_id), current_config()
    _check_current(row, config)
    if not config.ai_consent.resume:
        abort(403, description="Ative a autorização de redação de currículos em Configurações.")
    _check_ai(config)
    if not any(entry.confirmed for entry in config.profile.career_entries):
        abort(400, description="Confirme ao menos um fato profissional em Meu perfil.")
    if not config.profile.full_name.strip() or not config.profile.email.strip():
        abort(400, description="Preencha seu nome e e-mail em Meu perfil para montar o currículo.")
    try:
        options = DraftRequest.model_validate(request.get_json(silent=True) or {})
    except ValidationError:
        abort(400, description="Opções de currículo inválidas.")
    if row["draft"] and not options.force:
        return jsonify(job_id=job_id)

    def prepare():
        job = {key: row[key] for key in ("id", "title", "company", "url", "description")}
        draft = draft_pasted_resume(config, job, json.loads(row["assessment"]), use_ai=True)
        if _profile_key(current_config()) != row["profile_key"]:
            raise ValueError("O perfil mudou durante a redação. Analise a descrição de novo.")
        with app_state.db._connect() as conn:
            conn.execute(
                """UPDATE pasted_jobs SET draft=?, updated_at=?, export_token=NULL,
                   selected_claims=NULL WHERE id=?""",
                (encode(draft), now(), job_id),
            )
        return {"job_id": job_id}

    return _task(prepare)


@pasted_jobs_bp.post("/<int:job_id>/approve")
def approve_pasted(job_id):
    row, config = _job(job_id), current_config()
    _check_current(row, config)
    if not row["draft"]:
        abort(409, description="Prepare e revise o rascunho antes de exportar.")
    draft = json.loads(row["draft"])
    try:
        selected = sorted(set(Approval.model_validate(request.get_json(silent=True)).claims))
    except ValidationError:
        abort(400, description="Selecione ao menos um item revisado do currículo.")
    if selected[-1] >= len(draft["claims"]):
        abort(400, description="Há itens inválidos na seleção. Revise o rascunho novamente.")
    if row["export_token"] and selected == json.loads(row["selected_claims"]):
        folder = _export_folder(job_id, row["export_token"])
        if all((folder / f"resume.{extension}").is_file() for extension in ("pdf", "docx")):
            return jsonify(job_id=job_id)
    approved_draft = {**draft, "claims": [draft["claims"][index] for index in selected]}

    def export():
        token = uuid.uuid4().hex
        folder = _export_folder(job_id, token)
        export_pasted_resume(config, approved_draft, folder)
        if _profile_key(current_config()) != row["profile_key"]:
            raise ValueError("O perfil mudou durante a exportação. Analise a descrição de novo.")
        with app_state.db._connect() as conn:
            conn.execute(
                "UPDATE pasted_jobs SET export_token=?, selected_claims=?, updated_at=? WHERE id=?",
                (token, encode(selected), now(), job_id),
            )
            conn.execute(
                """INSERT INTO pasted_resume_exports (job_id, token, created_at, disclosure_revision)
                   VALUES (?, ?, ?, ?)""",
                (job_id, token, now(), disclosure_revision(config.profile)),
            )
            conn.execute(
                "UPDATE pasted_jobs SET status='resume_prepared' WHERE id=? AND status IN ('saved','selected')",
                (job_id,),
            )
            if row["application_id"] is not None:
                conn.execute(
                    """UPDATE applications SET status='resume_prepared', updated_at=CURRENT_TIMESTAMP
                       WHERE id=? AND status IN ('saved','selected')""",
                    (row["application_id"],),
                )
        return {"job_id": job_id}

    return _task(export)


@pasted_jobs_bp.get("/<int:job_id>/download/<format>")
def download_pasted(job_id, format):
    row = _job(job_id)
    _check_current(row, current_config())
    if not row["export_token"]:
        abort(409, description="Revise e aprove o currículo antes de baixar.")
    return send_pasted_file(job_id, row["export_token"], format)


@pasted_jobs_bp.get("/<int:job_id>/versions/<token>/<format>")
def download_version(job_id, token, format):
    with app_state.db._connect() as conn:
        export = conn.execute(
            "SELECT disclosure_revision FROM pasted_resume_exports WHERE job_id=? AND token=?",
            (job_id, token),
        ).fetchone()
    if not export:
        abort(404)
    if (export["disclosure_revision"] or "") != disclosure_revision(current_config().profile):
        abort(409, description="Gere outra versão para aplicar as restrições atuais de divulgação.")
    return send_pasted_file(job_id, token, format)


def send_pasted_file(job_id, token, format):
    mime = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    if format not in mime:
        abort(404)
    outputs = (get_data_dir() / "outputs" / "vagas-coladas").resolve()
    path = (_export_folder(job_id, token) / f"resume.{format}").resolve()
    if not path.is_relative_to(outputs) or not path.is_file():
        abort(404, description="Arquivo indisponível. Gere uma nova versão para recriar.")
    return send_file(path, mimetype=mime[format], as_attachment=True, download_name=f"curriculo.{format}")
