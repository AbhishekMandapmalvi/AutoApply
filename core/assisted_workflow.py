"""Assisted workflow on the existing application database and document renderer."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from contextlib import closing
from pathlib import Path

from pypdf import PdfReader

from config.ai_destination import DEFAULT_MODELS, destination
from core.assisted_matching import evaluate, select_entries, use_ai_selection
from core.disclosure import disclosure_filter, disclosure_revision, profile_for_resume
from core.geo_names import countries_in, country
from core.job_discovery import canonical_url, discover, now, verify_url
from core.location_rules import geographic_rank
from core.resume_renderer import render_resume_to_docx, render_resume_to_pdf
from core.web_job_sources import source_reference

STATES = {
    "saved",
    "skipped",
    "selected",
    "resume_prepared",
    "applied",
    "response_received",
    "interview",
    "rejected",
    "accepted",
}
_search_lock = threading.Lock()
_resume_lock = threading.Lock()


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def persist_job(db, job, analysis, *, existing_only=False):
    """Keep each source posting and its application history on the same record."""
    original = canonical_url(job.get("original_url"))
    reference = source_reference(job.get("original_url")) or source_reference(job["apply_url"])
    provider, board, posting_id = reference or ("", "", "")
    provider_key = f"{provider}:{board}:{posting_id}" if reference else ""
    aliases = job.get("links") or []
    dedupe_key = job.get("dedupe_key") or ""
    incoming = job.copy()
    previous = {}
    with closing(db._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT a.id, j.payload, j.discovered_at FROM applications a
            LEFT JOIN discovered_jobs j ON j.application_id=a.id
            WHERE (a.external_id=? AND a.platform=?) OR j.canonical_url=?
               OR (j.canonical_url=? AND j.canonical_url<>'')
               OR (? <> '' AND ((a.platform=? AND a.external_id=?)
                   OR json_extract(j.payload, '$.provider_key')=?))
               OR (? <> '' AND json_extract(j.payload, '$.dedupe_key')=?)
               OR EXISTS (SELECT 1 FROM json_each(?) incoming_link
                   WHERE incoming_link.value=j.canonical_url OR EXISTS (
                       SELECT 1 FROM json_each(j.payload, '$.links') old_link
                       WHERE old_link.value=incoming_link.value))
            ORDER BY a.id
            LIMIT 1""",
            (job["external_id"], job["source"], job["canonical_url"], original,
             provider_key, provider, f"{board}:{posting_id}", provider_key,
             dedupe_key, dedupe_key, encode(aliases)),
        ).fetchone()
        stamp = now()
        if row:
            app_id = row["id"]
            first_seen = row["discovered_at"] or stamp
            if row["payload"]:
                previous = json.loads(row["payload"])
                if job.get("origin") == "web":
                    job["web_original_url"] = job.get("web_original_url") or job["original_url"]
                elif previous.get("web_original_url"):
                    job["web_original_url"] = previous["web_original_url"]
                if job.get("description_status") == "missing" and previous.get("description"):
                    web_url = job.get("web_original_url")
                    latest_check = {
                        key: job[key]
                        for key in ("availability", "url_status", "url_message", "checked_at")
                        if key in job
                    }
                    job, analysis = previous, previous.get("match", analysis)
                    if web_url:
                        job["web_original_url"] = web_url
                    if latest_check.get("checked_at") or latest_check.get("availability") == "closed":
                        job.update(latest_check)
                        if job.get("availability") == "unknown":
                            job["url_message"] = (
                                "A consulta mais recente não confirmou se a vaga está aberta. "
                                "A descrição é de uma consulta anterior."
                            )
                elif (
                    previous["description"] == job["description"]
                    and previous["apply_url"] == job["apply_url"]
                    and job["url_status"] == "unverified"
                    and not job.get("checked_at")
                ):
                    for key in ("url_status", "url_message", "checked_at", "availability"):
                        if key in previous:
                            job[key] = previous[key]
        else:
            if existing_only:
                return None
            cur = conn.execute(
                """INSERT INTO applications(external_id, platform, job_title, company, location,
                apply_url, match_score, status) VALUES(?,?,?,?,?,?,?, 'saved')""",
                (
                    job["external_id"],
                    job["source"],
                    job["title"],
                    job["company"],
                    job["location"],
                    job["apply_url"],
                    analysis["score"],
                ),
            )
            app_id, first_seen = cur.lastrowid, stamp
        if aliases or previous.get("links"):
            job["links"] = list(dict.fromkeys([
                *aliases, *previous.get("links", []),
                *(value for value in [previous.get("original_url"), job.get("original_url")] if value),
            ]))
            job["sources"] = list(dict.fromkeys([
                *incoming.get("sources", [incoming["source"]]),
                *previous.get("sources", [previous["source"]] if previous else []),
            ]))
            job["dedupe_key"] = dedupe_key or previous.get("dedupe_key", "")
            trusted_links = [item for item in (incoming, previous) if item.get("link_confirmed") and item.get("is_direct")]
            if trusted_links:
                preferred = trusted_links[0]
                for field in ("canonical_url", "original_url", "apply_url", "source_label", "is_direct", "link_confirmed"):
                    job[field] = preferred[field]
        if job.get("origin") == "web":
            job.setdefault("web_original_url", job["original_url"])
        if reference:
            job["provider_key"] = provider_key
        job["discovered_at"], job["match"] = first_seen, analysis
        conn.execute(
            """INSERT INTO discovered_jobs VALUES(?,?,?,?,?,?) ON CONFLICT(application_id)
            DO UPDATE SET canonical_url=excluded.canonical_url, fingerprint=excluded.fingerprint,
            payload=excluded.payload, last_seen_at=excluded.last_seen_at""",
            (app_id, job["canonical_url"], job["fingerprint"], encode(job), first_seen, stamp),
        )
        conn.execute(
            "UPDATE applications SET match_score=?, apply_url=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (analysis["score"], job["apply_url"], app_id),
        )
        return app_id


def list_jobs(db):
    with db._connect() as conn:
        rows = conn.execute("""SELECT j.payload, a.id, a.status FROM discovered_jobs j
            JOIN applications a ON a.id=j.application_id ORDER BY a.match_score DESC, j.last_seen_at DESC""").fetchall()
        jobs = []
        for row in rows:
            job = json.loads(row["payload"])
            job.update(id=row["id"], status=row["status"])
            job["resumes"] = [
                dict(r)
                for r in conn.execute(
                    """SELECT v.id, v.created_at, v.llm_provider FROM resume_versions v
                JOIN assisted_resumes r ON r.version_id=v.id WHERE v.application_id=? ORDER BY v.id DESC""",
                    (row["id"],),
                )
            ]
            jobs.append(job)
        return jobs


def get_job(db, job_id):
    return next((j for j in list_jobs(db) if j["id"] == job_id), None)


def save_payload(db, job):
    with db._connect() as conn:
        conn.execute(
            "UPDATE discovered_jobs SET payload=?, canonical_url=? WHERE application_id=?",
            (encode(job), canonical_url(job["apply_url"]), job["id"]),
        )
        conn.execute(
            "UPDATE applications SET apply_url=?,match_score=? WHERE id=?",
            (job["apply_url"], job["match"]["score"], job["id"]),
        )


def search_jobs(db, config):
    if not _search_lock.acquire(blocking=False):
        raise ValueError("Já existe uma busca em andamento")
    try:
        jobs, errors = discover(config.search_criteria)
        for message in errors:
            db.save_feed_event("error", message=message)
        criteria = config.search_criteria
        filtered = []
        for job in jobs:
            title, text = job["title"].lower(), job["description"].lower()
            if criteria.keywords_include and not any(
                k.lower() in text + " " + title for k in criteria.keywords_include
            ):
                continue
            analysis = evaluate(config.profile, criteria, job, config.company_blacklist)
            # Exclusions are explicit. Unknown metadata is never a rejection.
            if any(
                b in ("Palavra-chave excluída encontrada", "Empresa bloqueada")
                for b in analysis["blockers"]
            ):
                continue
            filtered.append((job, analysis))
        filtered.sort(key=lambda x: geographic_rank(x[1]), reverse=True)
        ids = []
        for job, analysis in filtered[: criteria.max_results]:
            ids.append(persist_job(db, job, analysis))
        # Bound verification cost. Other results are explicitly unverified.
        for job_id in list(dict.fromkeys(ids))[:5]:
            job = get_job(db, job_id)
            if job["url_status"] != "verified":
                job.update(verify_url(job))
                save_payload(db, job)
        db.save_feed_event(
            "info",
            message=f"Busca ATS: {len(jobs)} registros recebidos; {len(set(ids))} vagas no resultado; {len(errors)} falhas de fonte",
        )
        return dict(
            job_ids=list(dict.fromkeys(ids)),
            received=len(jobs),
            matching=len(filtered),
            errors=errors,
        )
    finally:
        _search_lock.release()


def web_job_priority(profile, job, analysis):
    if job.get("origin") != "web" and not job.get("web_original_url"):
        return 0
    eligibility = analysis["eligibility"]
    if eligibility["category"] == "outside":
        return 0
    if country(eligibility.get("country") or "") == "brasil" or (
        eligibility["category"] == "remote"
        and not profile.location_is_reference
        and country(profile.country) == "brasil"
    ):
        return 2
    return int("brasil" in countries_in(job.get("location_hint", "")))


def _matches_included_keywords(job, criteria):
    if job.get("description_status") != "full" or not criteria.keywords_include:
        return True
    content = (job["description"] + " " + job["title"]).casefold()
    return any(keyword.casefold() in content for keyword in criteria.keywords_include)


def search_all_jobs(db, config):
    from core.sources.discovery import discover_all

    if not _search_lock.acquire(blocking=False):
        raise ValueError("Já existe uma busca em andamento")
    try:
        jobs, report, errors = discover_all(config)
        criteria = config.search_criteria
        accepted = []
        for job in jobs:
            match = evaluate(config.profile, criteria, job, config.company_blacklist)
            exclusions = [item for item in match["blockers"] if item in (
                "Palavra-chave excluída encontrada", "Empresa bloqueada",
            )]
            if job.get("availability") == "closed":
                exclusions.append("Vaga encerrada na fonte.")
                persist_job(db, job, match, existing_only=True)
            if not _matches_included_keywords(job, criteria):
                exclusions.append("Nenhuma das palavras-chave incluídas aparece no anúncio completo.")
            if exclusions:
                report["discarded"].append({"source": job["source"], "title": job["title"], "reason": " ".join(exclusions)})
                continue
            accepted.append((job, match))
        accepted.sort(key=lambda pair: (
            pair[1]["eligibility"]["category"] != "outside",
            pair[1]["title_compatibility"] or 0,
            pair[0]["link_confirmed"],
            pair[1]["score"] if pair[0]["description_status"] == "full" else -1,
            geographic_rank(pair[1]),
        ), reverse=True)
        found = {}
        all_sources = {item["id"]: item for item in report["sources"]}
        for job, match in accepted:
            if len(found) >= criteria.max_results:
                report["discarded"].append({
                    "source": job["source"], "title": job["title"],
                    "reason": "Ficou fora do limite configurado para esta busca.",
                })
                continue
            app_id = persist_job(db, job, match)
            found.setdefault(app_id, set()).update(job["sources"])
        for sources in found.values():
            for source in sources:
                all_sources[source]["accepted"] += 1
        for status in all_sources.values():
            status["discarded"] = sum(row["source"] == status["id"] for row in report["discarded"])
        received = sum(item["received"] for item in report["sources"])
        db.save_feed_event("info", message=f"Busca em várias fontes: {received} anúncios recebidos e {len(found)} vagas no resultado.")
        return {"job_ids": list(found), "received": received, "errors": errors, "report": report}
    finally:
        _search_lock.release()


def search_web_jobs(db, config):
    """Persist only source-backed job candidates, with missing details left unset."""
    from core.web_job_discovery import discover_web

    if not _search_lock.acquire(blocking=False):
        raise ValueError("Já existe uma busca em andamento")
    try:
        jobs, errors = discover_web(config)
        criteria = config.search_criteria
        filtered = []
        for job in jobs:
            analysis = evaluate(config.profile, criteria, job, config.company_blacklist)
            if job.get("availability") == "closed":
                persist_job(db, job, analysis, existing_only=True)
                continue
            if any(
                reason in ("Palavra-chave excluída encontrada", "Empresa bloqueada")
                for reason in analysis["blockers"]
            ):
                continue
            if not _matches_included_keywords(job, criteria):
                continue
            filtered.append((job, analysis))
        filtered.sort(
            key=lambda pair: (
                pair[1]["eligibility"]["category"] != "outside",
                web_job_priority(config.profile, *pair),
                geographic_rank(pair[1]),
            ),
            reverse=True,
        )
        ids = []
        for job, analysis in filtered:
            if len(ids) >= criteria.max_results:
                break
            app_id = persist_job(db, job, analysis)
            if app_id not in ids:
                ids.append(app_id)
        db.save_feed_event(
            "info", message=f"Busca na web: {len(jobs)} fontes de vaga; {len(ids)} vagas no resultado."
        )
        return dict(received=len(jobs), job_ids=ids, errors=errors)
    finally:
        _search_lock.release()


def _safe(value):
    value = re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip(".-")[:65]
    return (
        value
        if value and value.upper() not in {"CON", "PRN", "AUX", "NUL", "COM1", "LPT1"}
        else "company"
    )


def _literal(text):
    # Keep user text readable while preventing it from injecting Markdown layout.
    return str(text).replace("\r", " ").replace("\n", " ").replace("**", "").strip()


def build_markdown(profile, entries, language):
    pt = language == "pt-BR"
    headings = {
        "experience": "Experiência profissional" if pt else "Experience",
        "education": "Formação acadêmica" if pt else "Education",
        "project": "Projetos" if pt else "Projects",
        "skill": "Competências" if pt else "Skills",
        "language": "Idiomas" if pt else "Languages",
        "certification": "Certificações" if pt else "Certifications",
        "research": "Pesquisa e atividades acadêmicas"
        if pt
        else "Research and academic activities",
        "other": "Outras atividades" if pt else "Additional information",
    }
    contacts = [
        profile.email,
        profile.phone_full,
        profile.location,
        profile.linkedin_url,
        profile.github_url,
        profile.portfolio_url,
        *profile.professional_links,
    ]
    lines = ["# " + _literal(profile.full_name), " | ".join(_literal(x) for x in contacts if x), ""]
    for category, heading in headings.items():
        group = [
            e
            for e in entries
            if e["category"] == category or (category == "other" and e["category"] not in headings)
        ]
        if not group:
            continue
        lines.append("## " + heading)
        for entry in group:
            header = " - ".join(
                _literal(entry[k]) for k in ("organization", "title") if entry.get(k)
            )
            if header:
                lines.append("### " + header)
                dates = " - ".join(
                    _literal(entry[k]) for k in ("start_date", "end_date") if entry.get(k)
                )
                details = " - ".join(
                    x
                    for x in (
                        dates,
                        _literal(entry.get("location", "")),
                        _literal(entry.get("experience_type", "")),
                    )
                    if x
                )
                if details:
                    lines.append(details)
            lines.append("- " + _literal(entry["text"]))
            for activity in entry.get("activities", []):
                lines.append("- " + _literal(activity["title"]) + ": " + _literal(activity["text"]))
                period = " — ".join(
                    _literal(activity.get(k, ""))
                    for k in ("start_date", "end_date")
                    if activity.get(k)
                )
                if period:
                    lines.append("  " + period)
                if activity.get("technologies"):
                    lines.append(
                        "  "
                        + ("Tecnologias: " if pt else "Technologies: ")
                        + ", ".join(_literal(t) for t in activity["technologies"])
                    )
            if entry.get("technologies"):
                lines.append(
                    ("Tecnologias: " if pt else "Technologies: ") + ", ".join(entry["technologies"])
                )
            if (
                entry.get("proficiency")
                and entry["proficiency"].casefold() not in entry["text"].casefold()
            ):
                lines.append(_literal(entry["proficiency"]))
            if entry.get("url"):
                lines.append(_literal(entry["url"]))
            lines.append("")
    return "\n".join(lines)


def validate_pdf(path, profile, expected_claims=()):
    if not path.exists() or path.stat().st_size < 500:
        raise ValueError("PDF vazio ou ausente")
    reader = PdfReader(str(path))
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    normalized = " ".join(text.split())
    for claim in expected_claims:
        if " ".join(claim.split()) not in normalized:
            raise ValueError(
                "PDF perdeu texto de uma informação confirmada; verifique caracteres e formatação"
            )
    for value in (profile.full_name, profile.email, profile.phone_full):
        if value and " ".join(value.split()) not in normalized:
            raise ValueError("PDF não contém nome ou contato obrigatório")
    if len(normalized) < 70 or re.search(
        r"\[(?:full name|name|company|degree|year)\]|\b(?:TODO|PLACEHOLDER|LOREM IPSUM)\b",
        text,
        re.I,
    ):
        raise ValueError("PDF vazio ou com placeholders")
    return dict(pages=len(reader.pages), extracted_characters=len(text), valid=True)


def generate_resume(db, config, job, data_dir, use_ai=False, force=False):
    from core.profile_import import note_like

    if job.get("description_status") == "missing":
        raise ValueError("Cole a descrição completa da vaga antes de preparar um currículo.")
    revision = disclosure_revision(config.profile)
    public_profile = profile_for_resume(config.profile)
    clean = disclosure_filter(config.profile)
    job = {**job, **{key: clean(job[key]) for key in ("description", "title", "company")}}
    for entry in public_profile.career_entries:
        if not entry.confirmed:
            continue
        public_values = [
            entry.text,
            entry.title,
            entry.organization,
            entry.start_date,
            entry.end_date,
            *entry.technologies,
        ]
        public_values.extend(
            value
            for a in entry.activities
            for value in (a.title, a.text, a.start_date, a.end_date, *a.technologies)
        )
        if any(note_like(value) for value in public_values) or (
            "**Nome" in entry.text and "**Telefone" in entry.text
        ):
            raise ValueError(
                "Há texto bruto ou restrições misturadas às informações confirmadas. Revise a importação antes de gerar o currículo."
            )
    fresh_analysis = evaluate(public_profile, config.search_criteria, job, config.company_blacklist)
    if fresh_analysis["eligibility"]["state"] == "incompatible":
        raise ValueError(
            "Esta vaga é incompatível com suas regras de local de trabalho. Confira as preferências antes de preparar uma candidatura."
        )
    job["match"] = fresh_analysis
    if not public_profile.full_name.strip() or not public_profile.email.strip():
        raise ValueError("Preencha nome e e-mail no perfil")
    entries = select_entries(public_profile, job)
    if not entries:
        if revision:
            raise ValueError("Revise os dados reservados em Meu perfil e confirme um fato que possa entrar no currículo.")
        raise ValueError("Confirme ao menos uma informação profissional no perfil")
    language = config.search_criteria.resume_language
    if language == "auto":
        language = (
            "pt-BR"
            if job.get("language") in ("pt", "pt-BR")
            or re.search(r"\b(você|requisitos|experiência)\b", job["description"], re.I)
            else "en"
        )
    profile_input = public_profile.model_dump()
    profile_input["career_entries"] = [e for e in profile_input["career_entries"] if e["confirmed"]]
    cache_input = dict(
        profile=profile_input,
        description=job["description"],
        language=language,
        ai=use_ai,
        model=(config.llm.model or DEFAULT_MODELS.get(config.llm.provider, "")) if use_ai else "",
        provider=config.llm.provider if use_ai else "",
        endpoint=config.llm.endpoint if use_ai else "",
        protocol=destination(config.llm.provider, config.llm.endpoint, config.llm.protocol)[1]
        if use_ai
        else "",
        selection_prompt=4,
        disclosure_revision=revision,
        job_title=job["title"],
        renderer=4,
    )
    cache_key = hashlib.sha256(encode(cache_input).encode()).hexdigest()
    with _resume_lock:
        with db._connect() as conn:
            cached = conn.execute(
                """SELECT v.id,v.resume_pdf_path,r.docx_path FROM assisted_resumes r
                JOIN resume_versions v ON v.id=r.version_id WHERE v.application_id=? AND r.cache_key=? ORDER BY v.id DESC LIMIT 1""",
                (job["id"], cache_key),
            ).fetchone()
        if cached and not force and Path(cached["docx_path"]).exists():
            try:
                validation = validate_pdf(Path(cached["resume_pdf_path"]), public_profile)
                return dict(version_id=cached["id"], cached=True, validation=validation)
            except (ValueError, OSError):
                pass
        if use_ai:
            entries = use_ai_selection(entries, job, config.llm)
        from core.assisted_matching import select_activity_evidence

        entries = select_activity_evidence(entries, job)
        md = build_markdown(public_profile, entries, language)
        folder = (
            data_dir
            / "outputs"
            / _safe(job["company"])
            / str(job["id"])
            / (now()[:10] + "-" + uuid.uuid4().hex[:10])
        )
        folder.mkdir(parents=True, exist_ok=True)
        pdf_path, md_path, docx_path = (
            folder / "resume.pdf",
            folder / "resume.md",
            folder / "resume.docx",
        )
        md_path.write_text(md, encoding="utf-8")
        render_resume_to_pdf(md, pdf_path)
        claims = [_literal(e["text"]) for e in entries]
        claims.extend(_literal(a["text"]) for e in entries for a in e.get("activities", []))
        validation = validate_pdf(pdf_path, public_profile, claims)
        render_resume_to_docx(md, docx_path)
        provenance = dict(
            profile_snapshot=profile_input,
            disclosure_revision=revision,
            selected_facts=entries,
            job_id=job["id"],
            description_hash=hashlib.sha256(job["description"].encode()).hexdigest(),
            validation=validation,
            language=language,
            content_language="original confirmed text",
            ai_selection=use_ai,
        )
        provenance_path = folder / "provenance.json"
        provenance_path.write_text(encode(provenance), encoding="utf-8")
        (folder / "job_description.txt").write_text(job["description"], encoding="utf-8")
        (folder / "match_analysis.json").write_text(encode(job["match"]), encoding="utf-8")
        version_id = db.save_resume_version(
            job["id"],
            job["title"],
            job["company"],
            str(md_path),
            str(pdf_path),
            job["match"]["score"],
            config.llm.provider if use_ai else "local",
            config.llm.model if use_ai else "",
            "confirmed_profile",
            encode([e["id"] for e in entries]),
        )
        with db._connect() as conn:
            conn.execute(
                "INSERT INTO assisted_resumes VALUES(?,?,?,?)",
                (version_id, cache_key, str(docx_path), str(provenance_path)),
            )
            conn.execute(
                "UPDATE applications SET resume_path=?, status=CASE WHEN status IN ('saved','selected') THEN 'resume_prepared' ELSE status END WHERE id=?",
                (str(pdf_path), job["id"]),
            )
        db.save_feed_event(
            "info",
            job_title=job["title"],
            company=job["company"],
            message="Currículo validado e registrado",
        )
        return dict(version_id=version_id, cached=False, validation=validation)
