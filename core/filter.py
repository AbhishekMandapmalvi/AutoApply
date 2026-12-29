"""Job filter and scoring engine.

Implements: FR-044 (job scoring), FR-045 (ATS detection), FR-032-030 and
FR-032-031 (scoring of feed postings).

``score_posting`` scores a posting from a company feed, 0-100 (formula also in
``docs/guides/scoring.md``)::

    score = round(100 * earned / possible)

    criterion  weight  counted in ``possible`` when        earned
    title      35      job_titles set                      35 phrase, 20 partial
    location   20      locations or remote_only set, and   20 on a match
                       the posting says where it is
    salary     20      salary_min set and the posting's    20 if lower bound
                       salary can be read                  >= salary_min
    keywords   25      keywords_include set, and the       25 * hits / n, where
                       posting has a description           n = min(5, keywords)

``possible == 0`` scores 0. A posting matches when the score is at least
``bot.min_match_score``. An excluded keyword (title or description) or a
blacklisted company scores 0. All text is compared by whole words. Earlier
applications are not checked here; the caller and the stores handle duplicates.

``score_job`` is the legacy scorer for search results: the same four weights,
without renormalising.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from monitor.models import ScoreResult

if TYPE_CHECKING:
    from bot.search.base import RawJob
    from config.settings import AppConfig
    from db.database import Database
    from monitor.models import PostingRecord


@dataclass
class ScoredJob:
    """A job after scoring — includes match score and pass/fail verdict."""

    id: str  # UUID for filename generation
    raw: "RawJob"
    score: int
    pass_filter: bool
    skip_reason: str | None


# ATS fingerprints for URL-based detection
ATS_FINGERPRINTS = {
    "greenhouse.io": "greenhouse",
    "lever.co": "lever",
    "myworkdayjobs.com": "workday",
    "ashbyhq.com": "ashby",
    "taleo.net": "taleo",
    "icims.com": "icims",
    "linkedin.com/jobs": "linkedin",
    "linkedin.com": "linkedin",
    "indeed.com": "indeed",
}


def detect_ats(url: str) -> str | None:
    """Detect ATS platform from a job URL.

    Args:
        url: The apply URL to check.

    Returns:
        ATS name string or None if unrecognized.
    """
    url_lower = url.lower()
    for domain, ats in ATS_FINGERPRINTS.items():
        if domain in url_lower:
            return ats
    return None


def score_job(
    raw_job: "RawJob",
    config: "AppConfig",
    db: "Database | None" = None,
) -> ScoredJob:
    """Score a job against user criteria and return a ScoredJob.

    Scoring breakdown (0-100):
      - Title match: 0-35 points
      - Salary match: 0-20 points
      - Location match: 0-20 points
      - Keyword match: 0-25 points

    Hard disqualifiers (score=0):
      - Exclude keyword found in title or description
      - Company in blacklist

    Args:
        raw_job: The unscored job listing.
        config: Application configuration with search criteria.
        db: Unused. Kept for existing callers; duplicates are not checked here.

    Returns:
        ScoredJob with score, pass/fail, and skip reason.
    """
    job_id = str(uuid.uuid4())
    criteria = config.search_criteria

    title_lower = raw_job.title.lower()
    desc_lower = raw_job.description.lower()
    combined_lower = f"{title_lower} {desc_lower}"

    # --- Hard disqualifiers ---

    # Blacklisted company
    company_lower = raw_job.company.lower()
    for blacklisted in config.company_blacklist:
        if blacklisted.lower() in company_lower:
            return ScoredJob(
                id=job_id, raw=raw_job, score=0,
                pass_filter=False,
                skip_reason=f"Blacklisted company: {blacklisted}",
            )

    # Exclude keywords
    for kw in criteria.keywords_exclude:
        if kw.lower() in combined_lower:
            return ScoredJob(
                id=job_id, raw=raw_job, score=0,
                pass_filter=False,
                skip_reason=f"Excluded keyword: {kw}",
            )

    # --- Scoring ---

    score = 0

    # Title match (0-35)
    for target_title in criteria.job_titles:
        target_lower = target_title.lower()
        if target_lower in title_lower:
            score += 35
            break
        # Partial overlap: check if any word from target is in title
        target_words = set(target_lower.split())
        title_words = set(title_lower.split())
        overlap = target_words & title_words
        if len(overlap) >= len(target_words) * 0.5:
            score += 20
            break

    # Salary match (0-20)
    if criteria.salary_min is None:
        score += 20  # No salary requirement — full points
    elif raw_job.salary is None:
        score += 10  # Unknown salary — partial credit
    else:
        salary_num = _extract_salary_number(raw_job.salary)
        if salary_num is not None and salary_num >= criteria.salary_min:
            score += 20
        elif salary_num is None:
            score += 10  # Couldn't parse — give benefit of doubt

    # Location match (0-20)
    job_location_lower = raw_job.location.lower()
    if criteria.remote_only and "remote" in job_location_lower:
        score += 20
    elif not criteria.remote_only:
        for loc in criteria.locations:
            if loc.lower() in job_location_lower:
                score += 20
                break
        else:
            # Check for same country (rough heuristic)
            if any(
                loc.lower().split(",")[-1].strip() in job_location_lower
                for loc in criteria.locations
                if "," in loc
            ):
                score += 10

    # Keyword match (0-25, +5 per keyword, max 25)
    kw_score = 0
    for kw in criteria.keywords_include:
        if kw.lower() in combined_lower:
            kw_score += 5
    score += min(kw_score, 25)

    # --- Threshold check ---
    min_score = config.bot.min_match_score
    pass_filter = score >= min_score

    skip_reason = None if pass_filter else f"Score {score} below threshold {min_score}"

    return ScoredJob(
        id=job_id, raw=raw_job, score=score,
        pass_filter=pass_filter, skip_reason=skip_reason,
    )


# --- Posting scoring ---------------------------------------------------------

_TITLE_WEIGHT, _TITLE_PARTIAL = 35, 20
_LOCATION_WEIGHT = 20
_SALARY_WEIGHT = 20
_KEYWORD_WEIGHT, _KEYWORD_TARGET = 25, 5

_WORD = re.compile(r"(?:(?<![^\W_])\.)?[^\W_]+[+#]*")
_WORD_ALIASES = {"sr": "senior", "jr": "junior"}
_MINOR_WORDS = frozenset({"a", "an", "and", "at", "for", "in", "of", "on", "the", "to"})

_US_STATES = dict(
    pair.split(":") for pair in (
        "al:alabama,ak:alaska,az:arizona,ar:arkansas,ca:california,co:colorado,"
        "ct:connecticut,de:delaware,dc:district of columbia,fl:florida,ga:georgia,"
        "hi:hawaii,id:idaho,il:illinois,in:indiana,ia:iowa,ks:kansas,ky:kentucky,"
        "la:louisiana,me:maine,md:maryland,ma:massachusetts,mi:michigan,mn:minnesota,"
        "ms:mississippi,mo:missouri,mt:montana,ne:nebraska,nv:nevada,nh:new hampshire,"
        "nj:new jersey,nm:new mexico,ny:new york,nc:north carolina,nd:north dakota,"
        "oh:ohio,ok:oklahoma,or:oregon,pa:pennsylvania,ri:rhode island,"
        "sc:south carolina,sd:south dakota,tn:tennessee,tx:texas,ut:utah,vt:vermont,"
        "va:virginia,wa:washington,wv:west virginia,wi:wisconsin,wy:wyoming"
    ).split(",")
)
_STATE_NAMES = frozenset(_US_STATES.values())
_PLACE_ALIASES = {
    "us": "united states", "usa": "united states",
    "united states of america": "united states",
    "uk": "united kingdom",
    "nyc": "new york", "new york city": "new york",
    "sf": "san francisco",
}
_COUNTRIES = frozenset({
    "australia", "austria", "belgium", "brazil", "canada", "china", "denmark",
    "finland", "france", "germany", "india", "ireland", "israel", "italy", "japan",
    "mexico", "netherlands", "new zealand", "norway", "poland", "portugal",
    "singapore", "south korea", "spain", "sweden", "switzerland",
    "united arab emirates", "united kingdom", "united states",
})
_SEGMENTS = re.compile(r"[;|\u2022\u00b7/\n]|\s+or\s+", re.IGNORECASE)
_PARTS = re.compile(r"[,()\[\]:]|\s+-\s+|[\u2013\u2014]")
_TRAILING_STATE = re.compile(
    r"(?<=[a-z])\s+(?=(?:" + "|".join(c.upper() for c in _US_STATES) + r")\b)"
)
_WORKPLACE = re.compile(r"\b(?:fully\s+)?(?:remote|hybrid|on[- ]?site)\b", re.IGNORECASE)
_LEAD_FILLER = re.compile(r"^(?:(?:in|within|from|the|anywhere|only)\b\s*)+")
_PLACE_FILLER = re.compile(
    r"^greater\s+|\s+(?:metro(?:politan)?\s+area|bay\s+area|area|office|hq|headquarters)$"
)


def _fold(text: str) -> str:
    """Lower-case and strip accents."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _words(text: str) -> list[str]:
    return [_WORD_ALIASES.get(w, w) for w in _WORD.findall(_fold(text))]


def _has_phrase(words: list[str], phrase: list[str], plural: bool = False) -> bool:
    """True if `phrase` occurs in `words` as consecutive whole words.

    With `plural`, the last word may also carry a trailing "s".
    """
    size = len(phrase)
    if not size:
        return False
    last = {phrase[-1], phrase[-1] + "s"} if plural else {phrase[-1]}
    return any(
        words[i:i + size - 1] == phrase[:-1] and words[i + size - 1] in last
        for i in range(len(words) - size + 1)
    )


def _title_points(title: str, targets: list[str]) -> int:
    title_words = _words(title)
    best = 0
    for target in targets:
        wanted = _words(target)
        if _has_phrase(title_words, wanted):
            return _TITLE_WEIGHT
        major = set(wanted) - _MINOR_WORDS
        if major and len(major & set(title_words)) * 2 >= len(major):
            best = _TITLE_PARTIAL
    return best


def _place(part: str, after_remote: bool) -> str:
    """Canonical name of one comma-separated part of a location."""
    name = " ".join(_fold(part).replace(".", "").split()).strip(" -")
    if after_remote:
        name = _LEAD_FILLER.sub("", name)
    name = _PLACE_FILLER.sub("", name)
    return _PLACE_ALIASES.get(name, _US_STATES.get(name, name))


def _parse_location(text: str) -> list[tuple[bool, list[str]]]:
    """Split a location into (is_remote, parts) for each office or region listed."""
    places = []
    for segment in _SEGMENTS.split(text):
        cleaned, found = _WORKPLACE.subn(" , ", segment)
        remote = "remote" in _fold(segment)
        cleaned = _TRAILING_STATE.sub(", ", cleaned)
        parts = [p for p in (_place(x, bool(found)) for x in _PARTS.split(cleaned)) if p]
        if any(p in _STATE_NAMES for p in parts) and "united states" not in parts:
            parts.append("united states")
        if parts or remote:
            places.append((remote, parts))
    return places


def _place_matches(wanted: list[str], parts: list[str]) -> bool:
    """The first wanted part must be present. A later one (state, country) may be
    missing only if the posting names no other state or country."""
    city, *qualifiers = wanted
    if city not in parts:
        return False
    regions = {p for p in parts if p != city and (p in _STATE_NAMES or p in _COUNTRIES)}
    return all(q in parts or q == city or not regions for q in qualifiers)


def _location_matches(record: "PostingRecord", locations: list[str], remote_only: bool) -> bool:
    places = _parse_location(record.location)
    remote = bool(record.remote) or any(flag for flag, _ in places)
    if remote_only:
        return remote
    for location in locations:
        for wants_remote, wanted in _parse_location(location):
            if wants_remote:
                named = [parts for _, parts in places if parts]
                if remote and (
                    not wanted or not named
                    or any(_place_matches(wanted, parts) for parts in named)
                ):
                    return True
            elif any(_place_matches(wanted, parts) for _, parts in places):
                return True
    return False


def score_posting(
    record: "PostingRecord", company_name: str, config: "AppConfig | None",
) -> ScoreResult:
    """Score a feed posting against the user's criteria (formula in the module docstring).

    ``skip_reason`` is a ``common.reason.*`` code, or None when the posting matches.
    """
    if config is None:
        return ScoreResult(score=0, matches=False, skip_reason="not_configured")

    criteria = config.search_criteria
    company = _words(company_name)
    if any(_has_phrase(company, _words(name)) for name in config.company_blacklist):
        return ScoreResult(score=0, matches=False, skip_reason="blacklisted")

    title, description = _words(record.title), _words(record.description_text)

    def mentions(keyword: str) -> bool:
        phrase = _words(keyword)
        return any(_has_phrase(text, phrase, plural=True) for text in (title, description))

    if any(mentions(kw) for kw in criteria.keywords_exclude):
        return ScoreResult(score=0, matches=False, skip_reason="excluded_keyword")

    earned = 0.0
    possible = 0

    titles = [x for x in criteria.job_titles if x.strip()]
    if titles:
        possible += _TITLE_WEIGHT
        earned += _title_points(record.title, titles)

    locations = [x for x in criteria.locations if x.strip()]
    if (locations or criteria.remote_only) and (
        record.location.strip() or record.remote is not None
    ):
        possible += _LOCATION_WEIGHT
        if _location_matches(record, locations, criteria.remote_only):
            earned += _LOCATION_WEIGHT

    if criteria.salary_min is not None and record.salary_text:
        salary = _extract_salary_number(record.salary_text)
        if salary is not None:
            possible += _SALARY_WEIGHT
            if salary >= criteria.salary_min:
                earned += _SALARY_WEIGHT

    keywords = [x for x in criteria.keywords_include if x.strip()]
    if keywords and description:      # a title alone cannot show a keyword is missing
        possible += _KEYWORD_WEIGHT
        target = min(len(keywords), _KEYWORD_TARGET)
        hits = min(sum(mentions(kw) for kw in keywords), target)
        earned += _KEYWORD_WEIGHT * hits / target

    score = round(100 * earned / possible) if possible else 0
    matches = score >= config.bot.min_match_score
    return ScoreResult(
        score=score, matches=matches,
        skip_reason=None if matches else "below_threshold",
    )


def _extract_salary_number(salary_str: str) -> int | None:
    """Extract an annual salary number from a salary string.

    Handles formats like "$120,000", "$120K", "$60/hr", "$10,500/month",
    "120-150k". Returns the lower bound as an annual integer, or None if
    unparsable.
    """
    cleaned = salary_str.replace(",", "").replace("$", "").strip().lower()

    # Try to find numbers
    numbers = re.findall(r"\d+(?:\.\d+)?", cleaned)
    if not numbers:
        return None

    value = float(numbers[0])

    # K suffix, also when written once at the end of a range
    if value < 1000 and re.search(r"\d\s*k\b", cleaned):
        value *= 1000

    # Hourly (2080 hours/year) or monthly -> annual
    if re.search(r"/\s*h(?:ou)?r\b|per hour|an hour|hourly", cleaned):
        value *= 2080
    elif re.search(r"/\s*mo(?:nth)?\b|per month|a month|monthly", cleaned):
        value *= 12

    return int(value)
