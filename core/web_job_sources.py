"""Read an individual public posting only from a known job-board API."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

from core.job_discovery import normalize_job, now

GREENHOUSE_HOSTS = {"boards.greenhouse.io", "job-boards.greenhouse.io"}
LEVER_HOST = "jobs.lever.co"
MISSING_DESCRIPTION = "Descrição completa indisponível. Abra a fonte da vaga e cole a descrição."
_PUBLIC_FIELDS = {
    "title", "company", "location", "work_mode", "seniority", "published_at", "language",
    "employment_type", "salary", "salary_ranges", "country", "country_code", "required",
    "preferred", "attendance_country", "attendance_location", "remote_countries",
    "remote_excluded_countries", "remote_worldwide", "remote_restrictions", "timezone_restriction",
    "hiring_restriction", "visa_sponsorship", "sponsorship_available", "required_languages", "start_date",
}


def source_reference(url: str) -> tuple[str, str, str] | None:
    """Return the ATS, board, and posting ID from a specific hosted job URL."""
    if not isinstance(url, str) or any(char.isspace() or char == "\\" for char in url):
        return None
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or parsed.port not in (None, 443) or parsed.username is not None
            or parsed.password is not None
        ):
            return None
    except ValueError:
        return None

    path = parsed.path.rstrip("/")
    if parsed.hostname in GREENHOUSE_HOSTS:
        source = "greenhouse"
        match = re.fullmatch(r"/([a-zA-Z0-9_-]{1,80})/jobs/([0-9]{1,20})", path)
    elif parsed.hostname == LEVER_HOST:
        source = "lever"
        match = re.fullmatch(r"/([a-zA-Z0-9_-]{1,80})/([a-zA-Z0-9-]{1,80})(?:/apply)?", path)
    else:
        return None
    if not match:
        return None
    board, posting_id = match.groups()
    return source, board, posting_id


def is_supported_source(url: str) -> bool:
    return source_reference(url) is not None


def _unverified(*, checked_at: str | None = None) -> dict:
    result = {
        "description": "",
        "description_status": "missing",
        "availability": "unknown",
        "url_status": "unverified",
        "url_message": "Não foi possível confirmar se a vaga está aberta. " + MISSING_DESCRIPTION,
    }
    if checked_at is not None:
        result["checked_at"] = checked_at
    return result


def _expired(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        deadline = datetime.fromisoformat(value)
    except ValueError:
        return False
    return deadline.tzinfo is not None and deadline <= datetime.now(timezone.utc)


def resolve_web_source(candidate: dict) -> dict:
    """Verify public ATS identity and take the description directly from the posting."""
    original_url = candidate.get("original_url") or candidate.get("apply_url") or ""
    reference = source_reference(original_url)
    if reference is None:
        return _unverified()
    source, board, posting_id = reference
    if source == "greenhouse":
        endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{posting_id}"
    else:
        endpoint = f"https://api.lever.co/v0/postings/{board}/{posting_id}"

    checked_at = now()
    missing = _unverified(checked_at=checked_at)
    try:
        response = requests.get(
            endpoint,
            timeout=(5, 12),
            allow_redirects=False,
            headers={"Accept": "application/json", "User-Agent": "AutoApply-Assisted/1.0"},
        )
        if response.status_code == 410:
            return {
                **missing,
                "availability": "closed",
                "url_status": "closed",
                "url_message": "A API oficial informa que a vaga deixou de estar disponível.",
            }
        if response.status_code != 200:
            return missing
        item = response.json()
        if not isinstance(item, dict) or str(item.get("id")) != posting_id:
            return missing

        # The request already identifies the exact posting. Normalize the published text and
        # public metadata while keeping the search result's original link in the saved job.
        if source == "greenhouse":
            item = {**item, "absolute_url": original_url}
        else:
            item = {**item, "hostedUrl": original_url, "applyUrl": original_url}
        published = normalize_job(source, board, item)
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return missing

    closed = source == "greenhouse" and _expired(item.get("application_deadline"))
    if source == "greenhouse":
        url_message = "Vaga confirmada na API oficial do Greenhouse."
    else:
        url_message = "Vaga confirmada na API oficial do Lever."
    if closed:
        url_message = "O prazo de candidatura informado na API oficial já terminou."
    return {
        **{key: published[key] for key in _PUBLIC_FIELDS if key in published},
        "description": published["description"],
        "description_status": "full",
        "availability": "closed" if closed else "listed",
        "url_status": "closed" if closed else "verified",
        "url_message": url_message,
        "checked_at": checked_at,
        "provider_source": source,
        "provider_board": board,
        "provider_source_id": posting_id,
    }
