"""What a posting says about place, level and visa sponsorship (#210).

Job boards publish free text: "Remote - US", "US-CA-Menlo Park", "New York, NY / Bellevue, WA".
Everything here is read from that text. What a posting does not say stays unstated; it is
never guessed. A bare city name gets its country only from the list of cities below.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from core.filter import _US_STATES, _fold

LEVELS = ("intern", "entry", "senior", "staff", "director", "unstated")
SPONSORSHIP = ("offered", "refused", "unstated")
WORKPLACES = ("remote", "unstated")

_COUNTRY_NAMES = {
    name: code for code, names in (
        entry.split(":") for entry in (
            "AE:united arab emirates|uae;AR:argentina;AT:austria;AU:australia;BE:belgium;"
            "BG:bulgaria;BR:brazil;CA:canada;CH:switzerland;CL:chile;CN:china;CO:colombia;"
            "CR:costa rica;CY:cyprus;CZ:czech republic|czechia;DE:germany|deutschland;DK:denmark;"
            "EE:estonia;EG:egypt;ES:spain;FI:finland;FR:france;"
            "GB:united kingdom|uk|great britain|england|scotland|wales|northern ireland;GR:greece;"
            "HK:hong kong;HR:croatia;HU:hungary;ID:indonesia;IE:ireland;IS:iceland;IL:israel;IN:india;"
            "IT:italy;JP:japan;KE:kenya;KR:south korea|korea|republic of korea;LT:lithuania;"
            "LU:luxembourg;LV:latvia;MX:mexico;MY:malaysia;NG:nigeria;NL:netherlands|the netherlands;"
            "NO:norway;NZ:new zealand;PE:peru;PH:philippines;PK:pakistan;PL:poland;PT:portugal;"
            "QA:qatar;RO:romania;RS:serbia;SA:saudi arabia|ksa;SE:sweden;SG:singapore;SI:slovenia;SK:slovakia;"
            "TH:thailand;TR:turkey|turkiye;TW:taiwan;UA:ukraine;"
            "US:united states|united states of america|usa|us;UY:uruguay;VN:vietnam;ZA:south africa"
        ).split(";")
    ) for name in names.split("|")
}
COUNTRY_CODES = frozenset(_COUNTRY_NAMES.values())

_PROVINCES = {
    "ab": "alberta", "bc": "british columbia", "mb": "manitoba", "nb": "new brunswick",
    "nl": "newfoundland and labrador", "ns": "nova scotia", "on": "ontario",
    "pe": "prince edward island", "qc": "quebec", "sk": "saskatchewan",
}
_REGIONS = {name: "US" for name in _US_STATES.values()} | {
    name: "CA" for name in _PROVINCES.values()}
_REGION_CODES = {code.upper(): name for code, name in (_US_STATES | _PROVINCES).items()}

# Cities that boards also list without a country. City: (country, region).
_CITIES: dict[str, tuple[str, str | None]] = {}
for _entry in (
    "US/california:san francisco bay area|san francisco|los angeles|san diego|san jose|palo alto|menlo park|"
    "mountain view|sunnyvale|redwood city|santa monica|oakland|san mateo;"
    "US/new york:new york|brooklyn;US/massachusetts:boston;US/illinois:chicago;"
    "US/washington:seattle|bellevue;US/texas:austin|dallas|houston|dallas-fort worth;"
    "US/colorado:denver|boulder;US/georgia:atlanta;US/tennessee:nashville;US/florida:miami|"
    "boca raton;US/pennsylvania:philadelphia|pittsburgh;US/arizona:phoenix;US/michigan:detroit;"
    "US/minnesota:minneapolis;US/utah:salt lake city;US/north carolina:raleigh|charlotte;"
    "CA/ontario:toronto|ottawa|waterloo;CA/quebec:montreal;CA/british columbia:vancouver;"
    "CA/alberta:calgary|edmonton;IS:reykjavik;CL:santiago;LU:luxembourg;GB:london|edinburgh|manchester;IE:dublin;FR:paris;"
    "DE:berlin|munich|munchen|hamburg|frankfurt;NL:amsterdam;ES:madrid|barcelona;PT:lisbon|porto;"
    "PL:warsaw|krakow|wroclaw;SE:stockholm;DK:copenhagen;NO:oslo;FI:helsinki;CH:zurich;IT:milan|"
    "rome;BE:brussels;AT:vienna;CZ:prague;RO:bucharest;HU:budapest;IL:tel aviv|herzliya;"
    "IN:bengaluru|bangalore|gurugram|gurgaon|hyderabad|pune|chennai|mumbai|new delhi|noida;"
    "JP:tokyo|osaka;KR:seoul;AU:sydney|melbourne|brisbane|perth|canberra;NZ:auckland|wellington;"
    "CN:beijing|shanghai|shenzhen;TW:taipei;ID:jakarta;TH:bangkok;PH:manila;MY:kuala lumpur;"
    "BR:sao paulo;MX:mexico city|guadalajara;CO:bogota|medellin;AR:buenos aires;AE:dubai|abu dhabi"
).split(";"):
    _where, _names = _entry.split(":")
    _country, _, _region = _where.partition("/")
    _CITIES.update({_name: (_country, _region or None) for _name in _names.split("|")})

_CITY_ALIASES = {
    "nyc": "new york", "new york city": "new york", "sf": "san francisco",
    "bangalore": "bengaluru", "gurgaon": "gurugram", "munchen": "munich",
    "san francisco bay": "san francisco bay area", "bay": "san francisco bay area",
    "sf bay": "san francisco bay area", "tel aviv-yafo": "tel aviv", "taipei city": "taipei",
    "washington city": "washington", "ft worth": "fort worth", "st louis": "saint louis",
}
_DC = re.compile(r"\bwashington,?\s+(?:d\.?\s?c\b\.?|district of columbia\b)", re.IGNORECASE)
_NOT_A_PLACE = frozenset(
    "ww mso hq office offices in-office distributed anywhere worldwide global emea apac amer "
    "americas latam europe asia flex flexible various multiple dnu home virtual onsite on-site "
    "hybrid remote-first tbd".split()
) | {"north america", "south america", "multiple locations", "various locations", "in office", "east coast",
     "west coast", "all locations"}
_REMOTE = re.compile(r"\bremote\b|\bdistributed\b|\banywhere\b|\bwork from home\b", re.IGNORECASE)
_WORKPLACE = re.compile(
    r"\b(?:fully\s+)?(?:remote(?:-first)?|hybrid|on[- ]?site|flex)\b", re.IGNORECASE)
_SEGMENTS = re.compile(r"[;|\u2022\u00b7/\n]|\s+or\s+", re.IGNORECASE)
_PARTS = re.compile(r"[,()\[\]:]|\s+-\s+|\s+-|-\s+|[\u2013\u2014]|(?<=[a-z])(?<!\bSt)\.\s+")
_CODED = re.compile(r"([A-Z]{2})-(.+)")
_TAIL_CODE = re.compile(r"(?<=[A-Za-z])\s+([A-Z]{2})$")
_OFFICE_CODE = re.compile(r"[A-Z]{2,4}\d+$|(?<=[a-z])\s+\d+$")     # "London - UK2", "Tel Aviv 1"
_FILLER = re.compile(r"^greater\s+|^the\s+(?!netherlands)|\s+(?:metro(?:politan)?(?:\s+area)?|area|"
                     r"office|hq|headquarters)$")


@dataclass(frozen=True)
class Place:
    country: str | None = None       # ISO 3166 code
    region: str | None = None        # state or province
    city: str | None = None


@dataclass(frozen=True)
class Facets:
    places: tuple[Place, ...]
    remote: bool
    level: str
    sponsorship: str


def _title(name: str) -> str:
    small = {"and", "of"}
    text = " ".join(w if w in small else "-".join(p[:1].upper() + p[1:] for p in w.split("-"))
                    for w in name.split())
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), text)


def _city(name: str) -> str:
    return _CITY_ALIASES.get(name, name)


def _make(country: str | None, region: str | None, city: str | None) -> Place:
    if city and (country is None or region is None):
        known = _CITIES.get(city)
        if known and country in (None, known[0]) and region in (None, known[1]):
            country, region = known
    return Place(country, _title(region) if region else None, _title(city) if city else None)


def _coded(code: str, rest: str) -> Place | None:
    """'US-CA-Menlo Park', 'GB-London', 'CA-Quebec-Remote', 'DE-Berlin-Das Center'."""
    if code not in COUNTRY_CODES:
        return None
    parts = [p.strip() for p in rest.split("-") if p.strip()]
    region = None
    if parts and code in ("US", "CA"):
        first = _FILLER.sub("", _fold(parts[0]))
        found = _REGION_CODES.get(first.upper(), first)
        if _REGIONS.get(found) != code:
            return None if code == "CA" else _make(code, None, _clean_city(first))
        region = found
        parts = parts[1:]
    city = _clean_city(_fold(parts[0])) if parts else None
    return _make(code, region, city)


def _clean_city(name: str) -> str | None:
    name = _city(_FILLER.sub("", " ".join(name.replace(".", "").split())).strip(" -"))
    if not name or name in _NOT_A_PLACE or name == "remote" or name in _COUNTRY_NAMES:
        return None
    return name


def _segment_places(segment: str) -> list[Place]:
    text = segment.strip()
    coded = _CODED.fullmatch(text)
    if coded and (place := _coded(*coded.groups())):
        return [place]
    text = _WORKPLACE.sub(" , ", text)
    tokens = [_OFFICE_CODE.sub("", t.strip(" -")) for t in _PARTS.split(text)]
    places: list[Place] = []
    cities: list[str] = []           # names read but not yet placed

    def flush(country: str | None = None, region: str | None = None) -> None:
        """Place the names read so far; the last one belongs to `region`/`country`."""
        nonlocal cities
        if country and not region and len(cities) == 2 and cities[1] not in _CITIES:
            cities, region = cities[:1], cities[1]       # "Munich, Bayern, Germany"
        elif country and len(cities) == 2 and cities[0] == cities[1]:
            cities = cities[:1]                          # "Sao Paulo, Sao Paulo, Brazil"
        for name in cities[:-1]:
            places.append(_make(None, None, name))
        if cities or country or region:
            places.append(_make(country, region, cities[-1] if cities else None))
        cities = []

    for raw in tokens:
        tail = _TAIL_CODE.search(raw)
        pieces = [raw[:tail.start()], tail.group(1)] if (
            tail and tail.group(1) in _REGION_CODES) else [raw]
        for piece in pieces:
            name = _FILLER.sub("", " ".join(_fold(piece).replace(".", "").split())).strip(" -")
            for word in ("in ", "within ", "from ", "anywhere in "):
                name = name.removeprefix(word)
            if not name or name in _NOT_A_PLACE:
                continue
            upper = piece.replace(".", "").replace(" Metro", "").strip()
            country = _COUNTRY_NAMES.get(name)
            region = _REGION_CODES.get(upper) or (name if name in _REGIONS else None)
            open_place = bool(places) and not cities
            if name == "singapore" and cities == ["singapore"]:
                country = "SG"
            if country:
                last = places[-1] if open_place else None
                if last and last.country in (None, country) and (last.city or last.region):
                    # "Austin, Texas, United States": the place is already there.
                    places[-1] = Place(country, last.region, last.city)
                else:
                    flush(country)
            elif upper in COUNTRY_CODES and cities and (
                    known := _CITIES.get(_city(cities[-1]))) and known[0] == upper:
                flush(upper)                             # "Munich, DE" is not in Delaware
            elif region and (cities or name != "new york"):
                if open_place and places[-1] == Place(_REGIONS[region]):
                    places.pop()                         # "US NY": one place, not two
                flush(_REGIONS[region], region)
            else:
                cities.append(_city(name))
    flush()
    return places


@lru_cache(maxsize=20_000)
def read_places(location: str) -> tuple[Place, ...]:
    """Every place a location names, without repeats. Empty if it names none."""
    text = _DC.sub("Washington City, DC", location)       # not the state
    found = [place for part in _SEGMENTS.split(text) for place in _segment_places(part)]
    unique = dict.fromkeys(p for p in found if p != Place())
    return tuple(unique)


_LEVEL_PATTERNS = tuple((level, re.compile(pattern)) for level, pattern in (
    ("intern", r"\b(?:intern|interns|internship|co-?op|apprentice(?:ship)?|working student)\b"),
    ("director", r"\b(?:director|vp|svp|evp|avp|vice president|chief|head of|head|president)\b"),
    ("staff", r"\b(?:staff|principal|distinguished|fellow)\b"),
    ("senior", r"\b(?:senior|sr|lead)\b"),
    ("entry", r"\b(?:junior|jr|associate|entry[- ]level|early career|new grad(?:uate)?|graduate|"
              r"university grad)\b"),
))
_NOT_LEVEL = re.compile(r"\bchief of staff\b|\blead gen(?:eration)?\b|\binternal\b")


@lru_cache(maxsize=20_000)
def read_level(title: str) -> str:
    """The level a title names. 'Program Manager' names none, so it is 'unstated'."""
    text = _NOT_LEVEL.sub(" ", _fold(title).replace(".", " "))
    for level, pattern in _LEVEL_PATTERNS:
        if pattern.search(text):
            return level
    return "unstated"


_SENTENCES = re.compile(r"(?<=[.!?])\s*(?=[A-Z])|\n")
_ABOUT_WORK = re.compile(
    r"\bvisas?\b|immigration|work permit|work authori[sz]ation|authori[sz](?:ed|ation) to work|"
    r"employment authori[sz]ation|\bapplicants?\b|\bcandidates?\b|(?:employer|company) sponsorship")
_CARD_OR_BANK = re.compile(r"sponsor(?:ing)? (?:banks?|agency)|mastercard|clearance|sponsored by")
_REFUSES = re.compile(
    r"\b(?:not|unable|cannot|can't|won't|no|never)\b[^.]{0,80}\bsponsor|"
    r"\bwithout\b[^.]{0,60}\bsponsor|"
    r"sponsorship[^.]{0,40}\b(?:not|unavailable)\b")
_OFFERS = re.compile(
    r"\b(?:we|will|can|do|may|able to|happy to|willing to)\b[^.]{0,30}\bsponsor\b|"
    r"\b(?:offers?|provides?|providing|offering)\b[^.]{0,40}\bsponsorship\b|"
    r"\bsponsorship\b[^.]{0,30}\b(?:is |are )?(?:available|offered|provided)\b")


def read_sponsorship(description: str) -> str:
    """'refused' or 'offered' only if a sentence says so. If both occur, 'refused'."""
    if "sponsor" not in (lowered := description.lower()):
        return "unstated"
    result = "unstated"
    # Only the text around the word is read, so a long description costs little.
    for match in re.finditer("sponsor", lowered):
        start = max(0, match.start() - 300)
        window = description[start:match.end() + 200]
        position = match.start() - start
        for sentence, begin in _sentences(window):
            if not begin <= position < begin + len(sentence):
                continue
            text = " ".join(sentence.lower().replace("\u2019", "'").split())
            if not _ABOUT_WORK.search(text) or _CARD_OR_BANK.search(text):
                continue
            if _REFUSES.search(text):
                return "refused"
            if _OFFERS.search(text):
                result = "offered"
    return result


def _sentences(text: str) -> Iterable[tuple[str, int]]:
    start = 0
    for cut in _SENTENCES.finditer(text):
        yield text[start:cut.start()], start
        start = cut.end()
    yield text[start:], start


def read_facets(title: str, location: str, remote: bool | None, description: str) -> Facets:
    return Facets(
        places=read_places(location or ""),
        remote=bool(remote) or bool(_REMOTE.search(location or "")),
        level=read_level(title),
        sponsorship=read_sponsorship(description or ""),
    )
