"""Official OpenWeb Ninja JSearch connector."""

from core.sources.aggregator_support import (
    PageCache,
    ProviderError,
    description_fields,
    get_json,
    public_link,
    query_text,
    string,
)

HOST = "api.openwebninja.com"
_EMPLOYMENT = {
    "full-time": "FULLTIME", "fulltime": "FULLTIME", "tempo integral": "FULLTIME",
    "part-time": "PARTTIME", "parttime": "PARTTIME", "meio período": "PARTTIME",
    "freelance": "CONTRACTOR", "estágio": "INTERN", "intern": "INTERN",
}


def _job(row):
    primary = public_link(row.get("job_apply_link"))
    options = [
        (link, option.get("is_direct") is True)
        for option in row.get("apply_options") or []
        if isinstance(option, dict) and (link := public_link(option.get("apply_link")))
    ]
    direct = primary if row.get("job_apply_is_direct") is True else ""
    direct = direct or next((link for link, official in options if official), "")
    url = direct or primary or next((link for link, _ in options), "")
    title = string(row.get("job_title"), 250)
    if not (url and title):
        return None
    city = string(row.get("job_city"))
    region = string(row.get("job_state"))
    country = string(row.get("job_country"))
    location = string(row.get("job_location")) or ", ".join(filter(None, (city, region, country)))
    return {
        "url": url,
        "links": list(dict.fromkeys(filter(None, (url, primary, *(link for link, _ in options))))),
        "title": title,
        "company": string(row.get("employer_name")),
        "location": location,
        "city": city,
        "region": region,
        "country": country,
        **description_fields(row.get("job_description")),
        "work_mode": "remote" if row.get("job_is_remote") is True else "",
        "published_at": string(row.get("job_posted_at_datetime_utc"), 48) or None,
        "published_label": string(row.get("job_posted_at"), 60),
        "employment_type": string(row.get("job_employment_type")),
        "publisher": string(row.get("job_publisher")),
        "is_direct": bool(direct),
        "external_id": string(row.get("job_id"), 1600),
    }


def _load_page(params, cursor, credential):
    params = {**params, **({"cursor": cursor} if cursor else {})}
    body = get_json(HOST, "/jsearch/search-v2", params, headers={"x-api-key": credential})
    data = body.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ProviderError("O JSearch devolveu resultados em formato inesperado.")
    jobs, rejected = [], []
    for item in data["jobs"]:
        if isinstance(item, dict) and (job := _job(item)):
            jobs.append(job)
        else:
            rejected.append({
                "title": string(item.get("job_title"), 160) if isinstance(item, dict) else "",
                "reason": "O anúncio recebido não tinha título ou link HTTPS válido.",
            })
    return jobs, string(data.get("cursor"), 4096) or None, rejected


def _load_quota(credential):
    body = get_json(
        HOST, "/usage", {"api_id": "jsearch"}, headers={"x-api-key": credential}, timeout=4
    )
    data = body.get("data")
    if not isinstance(data, dict):
        return None
    for quota in data.get("quotas") or []:
        if isinstance(quota, dict):
            value = quota.get("remaining")
            if type(value) is int:
                return max(0, value)
    return None


_cache = PageCache(_load_page, _load_quota)
quota_remaining = _cache.quota_remaining


def search(query, *, credential):
    params = {"query": query_text(query, location=True), "country": query.get("country") or "br"}
    if query.get("radius_km"):
        params["radius"] = query["radius_km"]
    if set(query.get("work_modes") or []) == {"remote"}:
        params["work_from_home"] = "true"
    employment = [_EMPLOYMENT.get(term.casefold()) for term in query.get("contracts") or []]
    if employment and all(employment):
        params["employment_types"] = ",".join(dict.fromkeys(employment))
    return _cache.search(
        params, credential=credential, page=query.get("page") or 1,
        limit=query.get("limit") or 10, cursor=query.get("cursor"),
    )
