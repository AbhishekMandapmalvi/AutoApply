"""Canonical public vacancy URLs and stable IDs used to compare sources."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

_DOMAIN = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})"
)
_PRIVATE_SUFFIXES = (".localhost", ".local", ".test", ".example", ".invalid", ".internal", ".onion")
_TRACKING = {
    "ref", "refid", "referrer", "source", "trackingid", "lever-source", "fbclid",
    "gclid", "jobboardsource", "gh_src", "oga", "from", "lipi", "midtoken", "midsig",
}
_SESSION = {"access_token", "auth", "session", "sessionid", "signature", "password", "sig", "token"}
_JOB_IDS = {"gh_jid", "jobid", "job_id", "postingid", "posting_id", "vacancyid", "vacancy_id"}
_JOB_PATHS = {
    "apply", "career", "careers", "carreira", "carreiras", "detail", "emploi", "job",
    "job-detail", "jobdetails", "jobs", "open-position", "openings", "oportunidade",
    "oportunidades", "position", "positions", "posting", "postings", "recrutement",
    "role", "roles", "talent", "vacancies", "vacancy", "vaga", "vagas",
}
_GENERIC_PATHS = _JOB_PATHS | {
    "all", "home", "index", "index.html", "job-search", "list", "search", "view-all",
    "entrar", "cadastro", "signup", "sign-in", "sign-up", "login", "register",
}

GREENHOUSE = {
    "boards.greenhouse.io", "job-boards.greenhouse.io",
    "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io",
}
LEVER = {"jobs.lever.co", "jobs.eu.lever.co"}


def on_domain(host: str, *domains: str) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def normalize_link(value: object) -> str:
    """Return safe HTTPS syntax and remove known tracking parameters."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value or len(value) > 4096 or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 or char == "\\" for char in value
    ):
        return ""
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").rstrip(".").encode("idna").decode("ascii")
        if (
            parts.scheme != "https" or parts.port not in (None, 443)
            or parts.username is not None or parts.password is not None
            or not _DOMAIN.fullmatch(host) or host.endswith(_PRIVATE_SUFFIXES)
        ):
            return ""
        query = []
        for name, value in parse_qsl(parts.query, max_num_fields=48, keep_blank_values=True):
            key = name.casefold()
            greenhouse_job_token = host in GREENHOUSE and parts.path == "/embed/job_app" and key == "token"
            if (
                key in _TRACKING or key.startswith(("utm_", "trk", "mc_", "x-amz-"))
                or (key in _SESSION and not greenhouse_job_token)
            ):
                continue
            query.append((name, value))
        path = quote(parts.path.rstrip("/") or "/", safe="/%:@!$&'()*+,;=-._~")
        return urlunsplit(("https", host, path, urlencode(sorted(query)), ""))
    except (UnicodeError, ValueError):
        return ""


def reference(url: str) -> str | None:
    canonical = normalize_link(url)
    if not canonical:
        return None
    parsed = urlsplit(canonical)
    host = parsed.hostname or ""
    path = unquote(parsed.path)
    query = {name.casefold(): value for name, value in parse_qsl(parsed.query)}
    if host in GREENHOUSE:
        if match := re.fullmatch(r"/([-\w]+)/jobs/(\d+)", path, flags=re.ASCII):
            return f"greenhouse:{match[1].casefold()}:{match[2]}"
        if path == "/embed/job_app" and re.fullmatch(r"[-\w]+", query.get("for", ""), flags=re.ASCII):
            if token := re.fullmatch(r"\d+", query.get("token", "")):
                return f"greenhouse:{query['for'].casefold()}:{token[0]}"
    elif host in LEVER:
        if match := re.fullmatch(r"/([-\w]+)/([0-9a-zA-Z-]+)(?:/apply)?", path, flags=re.ASCII):
            return f"lever:{match[1].casefold()}:{match[2].casefold()}"
    elif host == "jobs.ashbyhq.com":
        if match := re.fullmatch(r"/([-\w.]+)/([a-fA-F0-9-]{36})(?:/application)?", path, flags=re.ASCII):
            return f"ashby:{match[1].casefold()}:{match[2].casefold()}"
    elif host in {"jobs.smartrecruiters.com", "careers.smartrecruiters.com", "www.smartrecruiters.com"}:
        if match := re.fullmatch(r"/([-\w]+)/(\d+)(?:-[^/]+)?(?:/apply)?", path, flags=re.ASCII):
            return f"smartrecruiters:{match[1].casefold()}:{match[2]}"
    elif host == "apply.workable.com":
        if match := re.fullmatch(r"/(?:[-\w.]+/)?j/([0-9a-zA-Z]+)(?:/apply)?", path, flags=re.ASCII):
            return f"workable:{match[1].casefold()}"
    elif on_domain(host, "linkedin.com"):
        if match := re.fullmatch(r"/jobs/view/(?:[^/]+-)?(\d+)", path):
            return f"linkedin:{match[1]}"
        if path.startswith("/jobs/") and query.get("currentjobid", "").isdigit():
            return f"linkedin:{query['currentjobid']}"
    elif on_domain(host, "indeed.com", "indeed.com.br", "indeed.co.uk"):
        token = query.get("jk") or query.get("vjk") or ""
        if re.fullmatch(r"[0-9a-zA-Z]{6,64}", token):
            return f"indeed:{token.casefold()}"
    elif on_domain(host, "glassdoor.com", "glassdoor.com.br", "glassdoor.co.uk"):
        token = query.get("jl") or query.get("joblistingid") or ""
        if token.isdigit():
            return f"glassdoor:{token}"
    elif on_domain(host, "gupy.io"):
        if match := re.fullmatch(r"/jobs/(\d+)", path):
            return f"gupy:{host}:{match[1]}"
    elif on_domain(host, "pandape.infojobs.com.br", "pandape.com.br", "pandape.computrabajo.com"):
        if match := re.fullmatch(r"/detail/(\d+)", path, flags=re.I):
            return f"pandape:{host}:{match[1]}"
    elif on_domain(host, "infojobs.com.br"):
        if match := re.fullmatch(r"/vaga-de-[^/]+__(\d+)\.aspx", path, flags=re.I):
            return f"infojobs:{match[1]}"
    elif on_domain(host, "vagas.com.br"):
        if match := re.fullmatch(r"/vagas/v(\d+)(?:/[^/]+)?", path, flags=re.I):
            return f"vagas.com.br:{match[1]}"
    return None


def is_posting_link(url: str) -> bool:
    cleaned = normalize_link(url)
    if not cleaned:
        return False
    if reference(cleaned):
        return True
    parsed = urlsplit(cleaned)
    parts = [part.casefold() for part in unquote(parsed.path).split("/") if part]
    return any(
        name.casefold() in _JOB_IDS and re.fullmatch(r"[-\w]{1,128}", value, flags=re.ASCII)
        for name, value in parse_qsl(parsed.query)
    ) or (
        len(parts) >= 2 and parts[-1] not in _GENERIC_PATHS
        and any(part in _JOB_PATHS for part in parts[:-1])
    )
