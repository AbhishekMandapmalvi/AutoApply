"""Local controls for vacancy sources and user-provided job links."""

import json

from flask import Blueprint, abort, jsonify, request

import app_state
from core.ai_engine import AIError, check_ai_available, invoke_llm
from core.assisted_matching import evaluate
from core.assisted_workflow import persist_job
from core.pasted_assessment import professional_text_filter
from core.sources import jsearch, serpapi
from core.sources.alerts import extract_alert
from core.sources.candidates import normalize_candidate
from core.sources.public_page import fetch_job
from core.sources.query import _short, manual_links, search_query
from core.sources.settings import KEYED, LABELS, delete_key, get_key, load_sources, update_sources
from core.sources.title_matching import equivalent_titles
from routes.assistant import current_config

job_sources_bp = Blueprint("job_sources", __name__, url_prefix="/api/job-sources")


@job_sources_bp.get("")
def get_sources():
    settings = load_sources()
    sources = []
    for source, label in LABELS.items():
        key = get_key(source) if source in KEYED else ""
        module = {"jsearch": jsearch, "serpapi": serpapi}.get(source)
        quota = module.quota_remaining(credential=key, cached_only=True) if key and module else None
        sources.append({
            "id": source, "label": label, "enabled": settings["enabled"][source],
            "has_key": bool(key), "quota_remaining": quota,
        })
    return jsonify(sources=sources, boards=settings["boards"])


@job_sources_bp.put("")
def put_sources():
    try:
        update_sources(request.get_json(silent=True))
    except ValueError as error:
        abort(400, description=str(error))
    return get_sources()


@job_sources_bp.delete("/<source>/credential")
def remove_source_key(source):
    try:
        delete_key(source)
    except ValueError as error:
        abort(400, description=str(error))
    return get_sources()


@job_sources_bp.get("/manual")
def source_shortcuts():
    query, titles, _ = search_query(current_config())
    return jsonify(links=manual_links(query, titles))


@job_sources_bp.post("/suggest")
def suggest_search_variants():
    config = current_config()
    query, titles, _ = search_query(config)
    if not titles:
        abort(400, description="Informe pelo menos um cargo ou competência em Preferências.")
    variants = equivalent_titles(titles)
    if config.ai_consent.web_search and check_ai_available(config.llm):
        schema = {
            "type": "json_schema", "name": "vacancy_title_variants", "strict": True,
            "schema": {"type": "object", "properties": {
                "variants": {"type": "array", "items": {"type": "string"}},
            }, "required": ["variants"], "additionalProperties": False},
        }
        try:
            raw = invoke_llm(
                "Sugira de três a oito nomes de cargos equivalentes em português e inglês. "
                "Use termos curtos, mantenha área e nível, e devolva JSON com a chave variants.\n"
                + json.dumps({"cargos": titles, "competencias": query["keywords"]}, ensure_ascii=False),
                config.llm, timeout_seconds=30, max_output_tokens=700, response_format=schema,
            )
            response = json.loads(raw)
            if isinstance(response, dict) and isinstance(response.get("variants"), list):
                variants = [*response["variants"][:12], *variants]
        except (AIError, ValueError):
            pass  # Local equivalents remain available when the selected provider fails.
    clean = professional_text_filter(config.profile)
    safe = list(dict.fromkeys(
        value for candidate in variants
        if isinstance(candidate, str) and (value := _short(candidate, clean))
        and value.casefold() not in {title.casefold() for title in titles}
    ))
    return jsonify(variants=safe[:10])


@job_sources_bp.post("/import")
def import_source():
    file = request.files.get("file")
    data = request.get_json(silent=True) if not file else None
    errors = []
    try:
        if file:
            if not (file.filename or "").lower().endswith(".eml"):
                raise ValueError("Envie um alerta no formato .eml.")
            payload = file.read(2_000_001)
            if len(payload) > 2_000_000:
                raise ValueError("Escolha um alerta de até 2 MB.")
            candidates, source = extract_alert(payload, eml=True), "alert"
        elif isinstance(data, dict) and isinstance(data.get("text"), str) and len(data["text"]) <= 100_000:
            candidates, source = extract_alert(data["text"]), "alert"
        elif isinstance(data, dict) and isinstance(data.get("url"), str):
            source = "manual"
            candidate = normalize_candidate({"url": data["url"]}, source)
            try:
                article = fetch_job(candidate["original_url"])
            except (ValueError, OSError):
                article = {}
            candidates = [{"url": candidate["original_url"], **article, "link_confirmed": bool(article)}]
            if not article:
                errors.append("Salvamos o link. Você pode colar a descrição para comparar a vaga.")
        else:
            raise ValueError("Envie um .eml, cole o texto do alerta ou informe um link de vaga.")
    except ValueError as error:
        abort(400, description=str(error))
    if not candidates:
        abort(400, description="Nenhum link direto de vaga foi encontrado no alerta.")
    config = current_config()
    job_ids = []
    for candidate in candidates[:40]:
        try:
            job = normalize_candidate(candidate, source)
        except ValueError as error:
            errors.append(str(error))
            continue
        match = evaluate(config.profile, config.search_criteria, job, config.company_blacklist)
        job_ids.append(persist_job(app_state.db, job, match))
    return jsonify(job_ids=list(dict.fromkeys(job_ids)), received=len(candidates), errors=list(dict.fromkeys(errors)))
