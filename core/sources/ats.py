"""Discovery on documented, read-only employer job boards."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from functools import lru_cache

import requests

from core.job_discovery import plain_text
from core.sources.links import normalize_link

_BOARD = re.compile(r"[A-Za-z0-9_.-]{1,80}")
_ATS = {"ashby", "smartrecruiters", "workable"}
_SMART = "https://api.smartrecruiters.com/v1/companies"
_MODE = {"remote": "remote", "hybrid": "hybrid", "onsite": "on-site", "on_site": "on-site"}
_MAX_BYTES = 4 * 1024 * 1024


def _text(value, limit=200):
    return value.strip()[:limit] if isinstance(value, str) else ""


def _object(value):
    return value if isinstance(value, dict) else {}


def _mode(value):
    return _MODE.get(_text(value).lower().replace("-", ""), "")


def _json(url, params=None):
    deadline = time.monotonic() + 10
    with requests.Session() as session:
        session.trust_env = False
        with session.get(
            url, params=params, timeout=(4, 5), allow_redirects=False, stream=True,
            headers={"Accept": "application/json", "User-Agent": "AutoApply/2.4 (public job discovery)"},
        ) as response:
            if response.status_code != 200:
                raise ValueError("O painel público não respondeu com uma lista de vagas.")
            body = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                body.extend(chunk)
                if len(body) > _MAX_BYTES or time.monotonic() > deadline:
                    raise ValueError("O painel público excedeu os limites da consulta.")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("O painel retornou uma resposta inválida.")
    return data


def _candidate(board, *, url, title, company, location, description, mode,
               date, identifier, employment="", level="", apply=""):
    link = normalize_link(url)
    if not link or not _text(title):
        return None
    description = _text(description, 100_000)
    apply = normalize_link(apply)
    return {
        "url": link,
        "title": _text(title),
        "company": _text(company),
        "location": _text(location),
        "description": description,
        "description_status": "full" if description else "missing",
        "work_mode": mode,
        "published_at": _text(date, 50),
        "is_direct": True,
        "external_id": _text(identifier),
        "employment_type": _text(employment),
        "seniority": _text(level),
        "board": board,
        "links": [apply] if apply and apply != link else [],
        "availability": "listed",
    }


def _ashby(row, board, company):
    if row.get("isListed") is False:
        return None
    return _candidate(
        board, url=row.get("jobUrl"), apply=row.get("applyUrl"), title=row.get("title"),
        company=company, location=row.get("location"),
        description=_text(row.get("descriptionPlain"), 100_000)
        or plain_text(_text(row.get("descriptionHtml"), 140_000)),
        mode=_mode(row.get("workplaceType")), date=row.get("publishedAt"), identifier=row.get("id"),
        employment=row.get("employmentType"),
    )


def _workable(row, board, company):
    location = row.get("location")
    if not isinstance(location, str):
        location = ", ".join(dict.fromkeys(filter(None, (
            _text(row.get("city")), _text(row.get("state")), _text(row.get("country")),
        ))))
    return _candidate(
        board, url=row.get("url") or row.get("shortlink"), apply=row.get("application_url"),
        title=row.get("title"), company=company, location=location,
        description=plain_text(_text(row.get("description"), 140_000)),
        mode=_mode(row.get("workplace_type")) or ("remote" if row.get("telecommuting") is True else ""),
        date=row.get("published_on"), identifier=row.get("shortcode"),
        employment=row.get("employment_type"), level=row.get("experience"),
    )


def _smart_row(row, board):
    identifier = str(row.get("id") or "")
    if not re.fullmatch(r"\d{1,30}", identifier):
        return None
    detail = _json(f"{_SMART}/{board}/postings/{identifier}")
    if str(detail.get("id") or "") != identifier or detail.get("active") is False:
        return None
    place = _object(detail.get("location")) or _object(row.get("location"))
    location = ", ".join(dict.fromkeys(filter(None, (
        _text(place.get("city")), _text(place.get("region")), _text(place.get("country")).upper(),
    ))))
    sections = _object(_object(detail.get("jobAd")).get("sections"))
    description = "\n\n".join(
        "\n".join(filter(None, (_text(section.get("title")), plain_text(_text(section.get("text"), 120_000)))))
        for section in sections.values() if isinstance(section, dict) and _text(section.get("text"), 120_000)
    )
    if place.get("hybrid") is True:
        mode = "hybrid"
    elif place.get("remote") is True:
        mode = "remote"
    else:
        mode = ""
    return _candidate(
        board, url=detail.get("postingUrl") or detail.get("applyUrl"), apply=detail.get("applyUrl"),
        title=detail.get("name"), company=_object(detail.get("company")).get("name"),
        location=location, description=description, mode=mode, date=detail.get("releasedDate"),
        identifier=identifier, employment=_object(detail.get("typeOfEmployment")).get("label"),
        level=_object(detail.get("experienceLevel")).get("label"),
    )


@lru_cache(maxsize=16)
def _public_board(provider, board, minute):
    if provider == "ashby":
        data = _json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
        normalize = _ashby
    else:
        # The Workable Help Center's public www endpoint redirects to this fixed host.
        data = _json(f"https://apply.workable.com/api/v1/widget/accounts/{board}", {"details": "true"})
        normalize = _workable
    rows = data.get("jobs")
    if not isinstance(rows, list):
        raise ValueError("O painel não informou as vagas publicadas.")
    return [
        job for row in rows if isinstance(row, dict)
        and (job := normalize(row, board, data.get("name")))
    ]


def _search_terms(value):
    plain = unicodedata.normalize("NFKD", value).encode("ascii", errors="ignore").decode().casefold()
    return set(re.findall(r"[a-z0-9+#-]{3,}", plain))


def _search_board(provider, board, query, limit, offset):
    if provider == "smartrecruiters":
        params = {"limit": limit, "offset": offset}
        for key, parameter in (("title", "q"), ("country", "country"), ("city", "city"), ("region", "region")):
            if value := _text(query.get(key)):
                params[parameter] = value
        data = _json(f"{_SMART}/{board}/postings", params)
        rows = data.get("content")
        if not isinstance(rows, list):
            raise ValueError("O painel não informou as vagas publicadas.")

        def load(row):
            try:
                return _smart_row(row, board), False
            except (requests.RequestException, ValueError, TypeError, RecursionError):
                return None, True

        with ThreadPoolExecutor(max_workers=4) as pool:
            details = list(pool.map(load, (row for row in rows[:limit] if isinstance(row, dict))))
        total = data.get("totalFound")
        return (
            [job for job, _ in details if job],
            offset + len(rows) < total if isinstance(total, int) else len(rows) == limit,
            sum(failed for _, failed in details),
        )

    rows = _public_board(provider, board, int(time.monotonic() // 180))
    terms = _search_terms(" ".join([_text(query.get("title")), *map(_text, query.get("keywords") or [])]))
    destination_names = query.get("relocation_destinations") or []
    location = _search_terms(" ".join([_text(query.get("city")), *map(_text, destination_names)]))
    modes = set(query.get("work_modes") or [])
    if modes:
        rows = [job for job in rows if not job["work_mode"] or job["work_mode"] in modes]
    prioritized = sorted(rows, key=lambda job: (
        len(_search_terms(job["title"]) & terms),
        len(_search_terms(job["location"]) & location),
    ), reverse=True)
    if terms:
        prioritized = [job for job in prioritized
                       if _search_terms(job["title"] + " " + job["description"]) & terms]
    return deepcopy(prioritized[offset:offset + limit]), len(prioritized) > offset + limit, 0


def search(query: dict, *, provider: str, boards: list[str]) -> tuple[list[dict], dict]:
    """Return a page of postings per configured board and report partial failures."""
    if provider not in _ATS:
        raise ValueError("Fonte ATS desconhecida.")
    if not boards:
        return [], {"state": "skipped", "message": "Cadastre uma página de carreiras.", "has_more": False}
    limit = max(1, min(int(query.get("limit", 10)), 12))
    offset = (max(1, min(int(query.get("page", 1)), 20)) - 1) * limit

    def run(board):
        if not isinstance(board, str) or not _BOARD.fullmatch(board) or board in {".", ".."}:
            return None, "Identificador de painel inválido."
        try:
            return _search_board(provider, board, query, limit, offset), ""
        except (requests.RequestException, ValueError, TypeError, RecursionError, UnicodeError):
            return None, f"Painel {board} indisponível."

    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(run, dict.fromkeys(boards)))
    results = [result for result, _ in responses if result is not None]
    errors = [error for _, error in responses if error]
    missing = sum(failed for _, _, failed in results)
    if missing:
        errors.append(f"{missing} detalhes de vagas indisponíveis.")
    return [job for page, _, _ in results for job in page], {
        "state": "ok" if results else "error",
        "message": " ".join(errors),
        "errors": errors,
        "has_more": any(more for _, more, _ in results),
    }
