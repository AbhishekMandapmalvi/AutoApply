"""Normalize, merge and preserve vacancy provenance across providers."""

import hashlib
from datetime import date, datetime
from urllib.parse import urlsplit

from core.geo_names import fold
from core.job_discovery import now, requirements
from core.sources.links import is_posting_link, normalize_link, reference

_DESCRIPTION_RANK = {"missing": 0, "snippet": 1, "full": 2}


def _clean(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def normalize_candidate(candidate, source):
    raw_url = candidate.get("url") or candidate.get("original_url")
    url = normalize_link(raw_url)
    if not url or not is_posting_link(url):
        raise ValueError("URL inválida ou página genérica de busca.")
    title = _clean(candidate.get("title"), 160)
    if not title and source not in {"alert", "manual"}:
        raise ValueError("Cargo ausente na fonte.")
    # A saved manual link can be useful even when the page supplies only an address.
    title = title or "Vaga importada por link"
    location = _clean(candidate.get("location"), 160)
    company = _clean(candidate.get("company"), 160)
    description = candidate.get("description")
    description = description.strip()[:60000] if isinstance(description, str) else ""
    description_status = candidate.get("description_status") or ("full" if description else "missing")
    if not description or description_status not in ("full", "snippet"):
        description, description_status = "", "missing"
    required, preferred = requirements(description) if description_status == "full" else ([], [])
    identity = str(reference(url) or url)
    key = hashlib.sha256(identity.encode()).hexdigest()
    city = fold(location.split(",", 1)[0])
    same_posting = ""
    if company and city and city not in {"brasil", "brazil", "remote", "remoto", "hibrido"}:
        same_posting = hashlib.sha256(f"{fold(company)}|{fold(title)}|{city}".encode()).hexdigest()
    links = candidate.get("links")
    alternate = list(dict.fromkeys(link for value in (
        raw_url, candidate.get("apply_url"), *(links[:24] if isinstance(links, list) else [])
    ) if (link := normalize_link(value)) and is_posting_link(link)))
    work_mode = candidate.get("work_mode")
    return {
        **candidate,
        "external_id": candidate.get("external_id") or key,
        "source": source, "source_id": candidate.get("source_id") or key,
        "source_label": urlsplit(url).hostname, "sources": [source], "origin": "multisource",
        "original_url": url, "apply_url": url,
        "canonical_url": url, "links": list(dict.fromkeys([url, *alternate])),
        "fingerprint": f"source:{same_posting or key}", "dedupe_key": same_posting,
        "link_confirmed": bool(candidate.get("link_confirmed", source not in {"alert", "manual"})),
        "is_direct": bool(candidate.get("is_direct", source in {"greenhouse", "lever", "ashby", "smartrecruiters", "workable"})),
        "title": title, "company": company, "location": location,
        "location_hint": _clean(candidate.get("location_hint"), 160),
        "work_mode": work_mode if work_mode in ("remote", "hybrid", "on-site") else None,
        "description": description, "description_status": description_status,
        "required": required, "preferred": preferred,
        "discovered_at": now(), "published_at": _date(candidate.get("published_at")),
        "availability": candidate.get("availability") or "unknown",
        "url_status": candidate.get("url_status") or "unverified",
        "url_message": _clean(candidate.get("url_message"), 250) or "Consulte a vaga na fonte.",
    }


def identity_keys(job):
    keys = {("url", reference(url) or url) for url in job["links"]}
    if job["dedupe_key"]:
        keys.add(("posting", job["dedupe_key"]))
    return keys


def merge_candidates(first, second):
    preferred, alternate = sorted(
        (first, second), key=lambda job: (job["link_confirmed"], job["is_direct"]), reverse=True,
    )
    result = preferred.copy()
    for key in ("company", "location", "work_mode", "published_at", "dedupe_key"):
        if not result.get(key):
            result[key] = alternate.get(key)
    if _DESCRIPTION_RANK[alternate["description_status"]] > _DESCRIPTION_RANK[result["description_status"]]:
        for key in ("description", "description_status", "required", "preferred"):
            result[key] = alternate[key]
    for key in ("links", "sources"):
        result[key] = list(dict.fromkeys([*preferred[key], *alternate[key]]))
    return result
