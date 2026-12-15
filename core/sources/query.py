"""Project short search terms and coarse preferences, independently of resume prompts."""

import re
from urllib.parse import quote, urlencode

from core.geo_names import COUNTRIES, country, fold
from core.location_rules import PRIORITIES
from core.pasted_assessment import professional_text_filter

_TERM = re.compile(r"[\w .,'’&/#()+-]+")
_MODES = {"remote": "remoto", "hybrid": "híbrido", "on-site": "presencial"}
_STATES = dict(zip(
    "AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO".split(),
    ("Acre", "Alagoas", "Amapá", "Amazonas", "Bahia", "Ceará", "Distrito Federal", "Espírito Santo",
     "Goiás", "Maranhão", "Mato Grosso", "Mato Grosso do Sul", "Minas Gerais", "Pará", "Paraíba",
     "Paraná", "Pernambuco", "Piauí", "Rio de Janeiro", "Rio Grande do Norte", "Rio Grande do Sul",
     "Rondônia", "Roraima", "Santa Catarina", "São Paulo", "Sergipe", "Tocantins"),
    strict=True,
))


def _short(value, clean, *, geography=False):
    text = value.strip()
    if (
        not text or len(text) > 80 or len(text.split()) > 8 or clean(text) != text
        or not _TERM.fullmatch(text) or not any(char.isalpha() for char in text)
        or "://" in text or (geography and any(char.isdigit() for char in text))
    ):
        return ""
    return text


def search_query(config):
    """Return the outbound query, explicit titles/variants, and local rejection notices."""
    profile, criteria = config.profile, config.search_criteria
    clean = professional_text_filter(profile)
    facts = [entry for entry in profile.career_entries if entry.confirmed]
    discarded = []

    def terms(values, label, limit, *, geography=False):
        result = {}
        for index, value in enumerate(values, 1):
            short = _short(value, clean, geography=geography)
            if not short or (len(result) >= limit and fold(short) not in result):
                discarded.append({
                    "source": "criteria", "title": f"{label} · item {index}",
                    "reason": (
                        "Use um termo curto, sem dados pessoais ou confidenciais."
                        if not short else f"Use até {limit} termos nesta consulta."
                    ),
                })
            else:
                result.setdefault(fold(short), short)
        return list(result.values())

    titles = terms(criteria.job_titles, "Cargos desejados", 8)
    if not titles:
        titles = terms([e.title for e in facts if e.category == "experience" and e.title], "Cargos do perfil", 8)
    variants = terms(criteria.search_variants, "Variações", 10)
    keywords = terms([
        *criteria.keywords_include,
        *(e.title for e in facts if e.category == "skill" and e.title),
        *(tech for entry in facts for tech in entry.technologies if tech),
    ], "Palavras-chave", 10)
    locations = terms(criteria.mobility.direct_locations, "Localidades aceitas", 6, geography=True)
    if not profile.location_is_reference:
        residence = terms([s for s in [", ".join(filter(None, (profile.city, profile.state)))] if s],
                          "Cidade e estado do perfil", 1, geography=True)
        locations = list(dict.fromkeys([*residence, *locations]))
    default_country = country(profile.country) if not profile.location_is_reference else ""
    mobility = criteria.mobility
    destinations = terms([
        destination.country
        for destination in sorted(mobility.destinations, key=lambda item: PRIORITIES[item.priority], reverse=True)
        if (
            mobility.domestic_relocation if country(destination.country) == default_country
            else mobility.international_relocation
        ) is not False
    ], "Destinos de realocação", 8, geography=True)
    parts = (locations[0] if locations else "").split(",", 2)
    city, region, named_country = ([part.strip() for part in parts] + ["", ""])[:3]
    place_country = country(named_country) if named_country else default_country
    code = COUNTRIES.get(place_country, ("BR",))[0].lower()
    if region in _STATES and code == "br":
        region = _STATES[region]
    modes = [mode for mode in criteria.work_modes if mode in _MODES]
    if criteria.remote_only:
        modes = ["remote"]
    elif not criteria.mobility.remote_enabled:
        modes = [mode for mode in modes if mode != "remote"] or ["on-site", "hybrid"]
    query = {
        "title": "", "keywords": keywords, "city": city, "region": region,
        "country": code, "locations": locations, "work_modes": modes,
        "relocation_destinations": destinations,
        "levels": terms(criteria.experience_levels, "Senioridade", 5),
        "contracts": terms(criteria.contract_types, "Tipos de contrato", 5),
        "radius_km": criteria.radius_km, "salary_min": criteria.salary_min,
        "page": 1, "limit": criteria.max_results,
    }
    return query, list(dict.fromkeys([*titles, *variants])) or keywords[:2], discarded


def relocation_queries(query, *, require_country_code):
    """Country-wide alternatives to the search centered on the current city."""
    local_filters = any(query[key] for key in ("city", "region", "radius_km"))
    for name in query.get("relocation_destinations", []):
        canonical = country(name)
        if aliases := COUNTRIES.get(canonical):
            code, market_name = aliases[0].lower(), aliases[1]
        else:
            code = canonical if re.fullmatch(r"[a-z]{2}", canonical) else ""
            market_name = name
        if require_country_code and not code:
            continue
        if code and code == query["country"] and not local_filters:
            continue
        yield {
            **query, "country": code, "country_name": market_name, "city": "", "region": "",
            "radius_km": None, "locations": [name],
        }


def manual_links(query, titles):
    title = titles[0] if titles else ""
    city, region = query["city"], query["region"]
    location = ", ".join(filter(None, (city, region))) or "Brasil"
    modes = query["work_modes"]
    linkedin = {"keywords": title, "location": location}
    if modes:
        linkedin["f_WT"] = ",".join({"on-site": "1", "remote": "2", "hybrid": "3"}[mode] for mode in modes)
    gupy = urlencode([
        ("term", title), ("state", region), ("city", city),
        *(("workplaceTypes[]", "on-site" if mode == "on-site" else mode) for mode in modes),
    ])
    indeed_title = " ".join(filter(None, (title, _MODES[modes[0]] if len(modes) == 1 else "")))
    # Vagas.com accepts a combined search phrase as a hyphenated path.
    vagas_term = " ".join(filter(None, (title, f"em {city}" if city else "", _MODES[modes[0]] if len(modes) == 1 else "")))
    vagas_slug = re.sub(r"[^a-z0-9]+", "-", fold(vagas_term)).strip("-")
    shortcuts = [
        {"label": "LinkedIn", "url": "https://www.linkedin.com/jobs/search/?" + urlencode(linkedin)},
        {"label": "Gupy", "url": "https://portal.gupy.io/job-search/" + gupy},
        {"label": "Indeed", "url": "https://br.indeed.com/jobs?" + urlencode({"q": indeed_title, "l": location})},
        {"label": "Vagas.com", "url": "https://www.vagas.com.br/" + ("vagas-de-" + quote(vagas_slug) if vagas_slug else "vagas")},
    ]
    shortcuts.extend(
        {"label": f"LinkedIn · {destination}", "url": "https://www.linkedin.com/jobs/search/?" + urlencode({
            **linkedin, "location": destination,
        })}
        for destination in query.get("relocation_destinations", [])
        if country(destination) != country(location)
    )
    return shortcuts
