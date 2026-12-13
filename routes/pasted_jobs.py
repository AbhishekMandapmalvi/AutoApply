"""Paste a vacancy, compare facts, and review each resume claim before export."""

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from flask import Blueprint, abort, jsonify, request, send_file
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from requests import RequestException

import app_state
from config.settings import get_data_dir
from core.ai_configuration import public_llm
from core.assisted_workflow import encode
from core.job_discovery import canonical_url, fetch_board, now
from core.pasted_assessment import (
    MAX_DESCRIPTION_LENGTH,
    assess_pasted_job,
    validate_pasted_description,
)
from core.pasted_resume import draft_pasted_resume, export_pasted_resume
from routes.assistant import _task, current_config

pasted_jobs_bp = Blueprint("pasted_jobs", __name__, url_prefix="/api/assistant/pasted-jobs")


class Vacancy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=160)
    company: str = Field(default="", max_length=160)
    url: str = Field(default="", max_length=2048)
    description: str = Field(min_length=1, max_length=MAX_DESCRIPTION_LENGTH)
    consent: StrictBool


class VacancyLink(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: str = Field(min_length=1, max_length=2048)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[Annotated[int, Field(strict=True, ge=0)]] = Field(min_length=1, max_length=200)


def _key(value) -> str:
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def _profile_key(config) -> str:
    profile = config.profile.model_dump()
    profile["career_entries"] = [entry for entry in profile["career_entries"] if entry["confirmed"]]
    return _key((profile, config.search_criteria.resume_language))


def _job(job_id: int):
    with app_state.db._connect() as conn:
        row = conn.execute("SELECT * FROM pasted_jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        abort(404, description="Vaga colada não encontrada.")
    return row


def _check_current(row, config):
    if row["profile_key"] != _profile_key(config):
        abort(409, description="O perfil mudou. Analise a descrição de novo com os fatos atuais.")


def _check_ai(config):
    if not public_llm(config.llm)["available"]:
        abort(422, description="Configure um provedor de IA em Configurações para analisar a vaga e preparar o currículo.")


def _export_folder(job_id: int, token: str) -> Path:
    return get_data_dir() / "outputs" / "vagas-coladas" / str(job_id) / token


@pasted_jobs_bp.get("")
def list_pasted():
    with app_state.db._connect() as conn:
        rows = conn.execute(
            "SELECT id, title, company, updated_at FROM pasted_jobs ORDER BY updated_at DESC, id DESC"
        ).fetchall()
    return jsonify(jobs=[dict(row) for row in rows])


@pasted_jobs_bp.get("/<int:job_id>")
def get_pasted(job_id):
    row = _job(job_id)
    stale = row["profile_key"] != _profile_key(current_config())
    vacancy = {key: row[key] for key in ("id", "title", "company", "url", "description", "updated_at")}
    return jsonify(
        job=vacancy,
        stale=stale,
        assessment=None if stale else json.loads(row["assessment"]),
        draft=json.loads(row["draft"]) if row["draft"] and not stale else None,
        approved=bool(row["export_token"] and not stale),
        selected_claims=json.loads(row["selected_claims"]) if row["selected_claims"] and not stale else [],
    )


def _link_reference(url: str):
    try:
        parsed = urlsplit(url)
        if not canonical_url(url) or parsed.port not in (None, 443):
            return None
    except ValueError:
        return None
    path = parsed.path.rstrip("/")
    if parsed.hostname in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
        match = re.fullmatch(r"/([a-zA-Z0-9_-]{1,80})/jobs/(\d{1,20})", path)
        source = "greenhouse"
    elif parsed.hostname == "jobs.lever.co":
        match = re.fullmatch(r"/([a-zA-Z0-9_-]{1,80})/([a-zA-Z0-9-]{1,80})(?:/apply)?", path)
        source = "lever"
    else:
        return None
    return (source, *match.groups()) if match else None


@pasted_jobs_bp.post("/from-link")
def import_link():
    try:
        payload = VacancyLink.model_validate(request.get_json(silent=True))
    except ValidationError:
        abort(400, description="Informe o link da vaga.")
    reference = _link_reference(payload.url)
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
    if not vacancy.consent:
        abort(400, description="Autorize o envio ao provedor para analisar a vaga.")
    try:
        normalized_url = canonical_url(vacancy.url)
    except ValueError:
        normalized_url = ""
    if vacancy.url and not normalized_url:
        abort(400, description="Informe um link HTTPS válido ou deixe o campo em branco.")
    job = vacancy.model_dump(exclude={"consent"})
    job["description"] = description
    config = current_config()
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
                    "UPDATE pasted_jobs SET title=?, company=?, url=? WHERE id=?",
                    (job["title"], job["company"], job["url"], entry["id"]),
                )
            return {"job_id": entry["id"]}
        assessment = assess_pasted_job(config.profile, description, config.llm)
        if _profile_key(current_config()) != profile_key:
            raise ValueError("O perfil mudou durante a análise. Tente novamente.")
        with app_state.db._connect() as conn:
            row = conn.execute(
                """INSERT INTO pasted_jobs
                (content_key, profile_key, title, company, url, description, assessment, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_key) DO UPDATE SET
                    profile_key=excluded.profile_key, title=excluded.title, company=excluded.company,
                    url=excluded.url, description=excluded.description,
                    assessment=excluded.assessment, updated_at=excluded.updated_at,
                    draft=NULL, export_token=NULL, selected_claims=NULL
                RETURNING id""",
                (content_key, profile_key, job["title"], job["company"], job["url"],
                 description, encode(assessment), now()),
            ).fetchone()
            return {"job_id": row["id"]}

    return _task(compare)


@pasted_jobs_bp.post("/<int:job_id>/draft")
def prepare_pasted(job_id):
    row, config = _job(job_id), current_config()
    _check_current(row, config)
    params = request.get_json(silent=True)
    if not isinstance(params, dict) or params.get("consent") is not True:
        abort(400, description="Autorize o envio ao provedor para redigir o currículo.")
    _check_ai(config)
    if not any(entry.confirmed for entry in config.profile.career_entries):
        abort(400, description="Confirme ao menos um fato profissional em Meu perfil.")
    if not config.profile.full_name.strip() or not config.profile.email.strip():
        abort(400, description="Preencha seu nome e e-mail em Meu perfil para montar o currículo.")
    if row["draft"]:
        return jsonify(job_id=job_id)

    def prepare():
        job = {key: row[key] for key in ("id", "title", "company", "url", "description")}
        draft = draft_pasted_resume(config, job, json.loads(row["assessment"]), use_ai=True)
        if _profile_key(current_config()) != row["profile_key"]:
            raise ValueError("O perfil mudou durante a redação. Analise a descrição de novo.")
        with app_state.db._connect() as conn:
            conn.execute(
                "UPDATE pasted_jobs SET draft=?, updated_at=? WHERE id=?",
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
        return {"job_id": job_id}

    return _task(export)


@pasted_jobs_bp.get("/<int:job_id>/download/<format>")
def download_pasted(job_id, format):
    mime = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    if format not in mime:
        abort(404)
    row = _job(job_id)
    _check_current(row, current_config())
    if not row["export_token"]:
        abort(409, description="Revise e aprove o currículo antes de baixar.")
    folder = _export_folder(job_id, row["export_token"])
    path = folder / f"resume.{format}"
    if not path.is_file():
        abort(404, description="Arquivo indisponível. Aprove o currículo novamente para recriar.")
    return send_file(path, mimetype=mime[format], as_attachment=True, download_name=f"curriculo.{format}")
