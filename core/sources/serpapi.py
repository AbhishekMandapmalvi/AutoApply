"""Official SerpApi Google Jobs connector."""

from urllib.parse import urlsplit

from core.sources.aggregator_support import (
    PageCache,
    ProviderError,
    description_fields,
    get_json,
    public_link,
    query_location,
    query_text,
    string,
)

HOST = "serpapi.com"
_ATS_DOMAINS = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com",
    "gupy.io", "myworkdayjobs.com", "jobvite.com", "solides.jobs",
)


def _official(link):
    host = urlsplit(link).hostname or ""
    return any(host == domain or host.endswith("." + domain) for domain in _ATS_DOMAINS)


def _job(row):
    options = [
        (link, string(option.get("title")))
        for option in row.get("apply_options") or []
        if isinstance(option, dict) and (link := public_link(option.get("link")))
    ]
    original = public_link(row.get("source_link"))
    links = list(dict.fromkeys(filter(None, (original, *(link for link, _ in options)))))
    official = next((link for link in links if _official(link)), "")
    url = official or next(iter(links), "")
    title = string(row.get("title"), 250)
    if not (url and title):
        return None
    details = row.get("detected_extensions")
    details = details if isinstance(details, dict) else {}
    return {
        "url": url,
        "links": links,
        "title": title,
        "company": string(row.get("company_name")),
        "location": string(row.get("location")),
        **description_fields(row.get("description")),
        "work_mode": "remote" if details.get("work_from_home") is True else "",
        "published_at": None,
        "published_label": string(details.get("posted_at"), 60),
        "employment_type": string(details.get("schedule_type")),
        "publisher": next((name for link, name in options if link == url), string(row.get("via"))),
        "is_direct": bool(official),
        "external_id": string(row.get("job_id"), 1600),
    }


def _load_page(params, cursor, credential):
    params = {**params, "api_key": credential}
    if cursor:
        params["next_page_token"] = cursor
    body = get_json(HOST, "/search.json", params)
    results = body.get("jobs_results")
    if not isinstance(results, list):
        message = string(body.get("error")).casefold()
        if "hasn't returned any results" in message or "no results" in message:
            return [], None, []
        raise ProviderError("O SerpApi devolveu resultados em formato inesperado.")
    jobs, rejected = [], []
    for item in results:
        if isinstance(item, dict) and (job := _job(item)):
            jobs.append(job)
        else:
            rejected.append({
                "title": string(item.get("title"), 160) if isinstance(item, dict) else "",
                "reason": "O anúncio recebido não tinha título ou link HTTPS válido.",
            })
    pagination = body.get("serpapi_pagination")
    cursor = pagination.get("next_page_token") if isinstance(pagination, dict) else None
    return jobs, string(cursor, 4096) or None, rejected


def _load_quota(credential):
    body = get_json(HOST, "/account.json", {"api_key": credential}, timeout=4)
    value = body.get("total_searches_left", body.get("plan_searches_left"))
    return max(0, value) if type(value) is int else None


_cache = PageCache(_load_page, _load_quota)
quota_remaining = _cache.quota_remaining


def search(query, *, credential):
    country = query.get("country", "br")
    params = {
        "engine": "google_jobs", "q": query_text(query),
        "hl": "pt" if country in ("br", "pt") else "en",
    }
    if country:
        params["gl"] = "uk" if country == "gb" else country
    if location := query_location(query):
        params["location"] = location
    if query.get("radius_km"):
        params["lrad"] = query["radius_km"]
    return _cache.search(
        params, credential=credential, page=query.get("page") or 1,
        limit=query.get("limit") or 10, cursor=query.get("cursor"),
    )
