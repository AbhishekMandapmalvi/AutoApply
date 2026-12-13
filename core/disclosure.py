"""Apply named profile confidentiality restrictions before publishing content."""

from __future__ import annotations

import hashlib
import re
import unicodedata

from config.settings import UserProfile
from core.profile_schema import normalized

PRIVATE_MARKER = "[dado omitido]"
_REVISION = "named-disclosure-v1"
_RESTRICTION = re.compile(
    r"\b(?:(?:n[aã]o\s+(?:divulgar|mencionar|revelar|expor|publicar|incluir|citar|identificar|"
    r"exibir|mostrar)|omitir|ocultar)|(?:do\s+not|don['’]t|never)\s+"
    r"(?:disclose|mention|reveal|include|publish|name|expose))\s+"
    r"(?P<target>[^\n;]+)",
    re.I,
)
_NAME_PREFIX = re.compile(
    r"^(?:(?:o|os|a|as|the)\s+)?(?:nome(?:s)?|name(?:s)?)\s+"
    r"(?:(?:intern[oa]s?|confidencia(?:l|is)|complet[oa]s?|internal|confidential)\s+)?"
    r"(?:(?:do|da|dos|das|de|of)\s+)?",
    re.I,
)
_CONTEXT_SUFFIX = re.compile(
    r"\s+(?:(?:no|na|nos|nas|em)\s+(?:curr[ií]culos?|cv|candidaturas?|linkedin|documentos?)"
    r"|(?:on|in)\s+(?:(?:the|my|a)\s+)?(?:resum[eé]s?|cv|applications?)"
    r"|publicamente|publicly)\b.*$",
    re.I,
)
_NAME_WORD = r"(?:[A-ZÀ-ÖØ-Þ]|[a-z][A-Z])[\w.'’&+/-]*"
_NAMED_ENTITY = re.compile(
    rf"(?<!\w){_NAME_WORD}(?:\s+(?:(?:da|de|do|das|dos|of)\s+)?{_NAME_WORD})*"
)
_GENERIC_NAMES = {"cliente", "clientes", "empresa", "empresas", "projeto", "projetos"}
_QUOTES = re.compile(r'"([^"\n]+)"|“([^”\n]+)”|«([^»\n]+)»|(?<!\w)‘([^’\n]+)’')
_SPLIT_TARGET = re.compile(r",|(?i:\bn[eé]m\b|\b(?:ou|or)\b)|\s+(?i:and|e)\s+(?=[A-ZÀ-ÖØ-Þ])")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý])")
_BOUNDARY = r"(?<!\w)(?:{})(?!\w)"


def _disclosure_rules(profile: UserProfile) -> tuple[tuple[str, ...], bool]:
    terms = set()
    unresolved = False
    for rule in profile.generation_constraints:
        text = rule.get("text")
        if not isinstance(text, str):
            continue
        for match in _RESTRICTION.finditer(text):
            target = _CONTEXT_SUFFIX.sub("", _SENTENCE_END.split(match["target"], maxsplit=1)[0])
            # Quotes work for lowercase codenames and single-word names.
            names = {
                normalized(next(value for value in quote.groups() if value is not None)).strip(
                    ".,:!? "
                )
                for quote in _QUOTES.finditer(target)
            }
            for portion in _SPLIT_TARGET.split(_QUOTES.sub("", target)):
                value = _NAME_PREFIX.sub("", portion.strip(" 	—:"))
                names.update(
                    normalized(entity.group()).strip(".,:!? ")
                    for entity in _NAMED_ENTITY.finditer(value)
                )
            names = {name for name in names if len(name) >= 2 and name not in _GENERIC_NAMES}
            unresolved |= bool(_NAME_PREFIX.match(target.strip()) and not names)
            terms.update(names)
    return tuple(sorted(terms, key=lambda value: (-len(value), value))), unresolved


def disclosure_revision(profile: UserProfile) -> str:
    """Identify active named restrictions without storing their targets in an artifact."""
    terms, unresolved = _disclosure_rules(profile)
    if not terms and not unresolved:
        return ""
    return hashlib.sha256("\n".join((_REVISION, str(unresolved), *terms)).encode()).hexdigest()


def _folded_spans(value: str):
    folded, offsets = [], []
    for index, char in enumerate(value):
        for part in unicodedata.normalize("NFKD", char).casefold():
            if not unicodedata.combining(part):
                folded.append(part)
                offsets.append(index)
    return "".join(folded), offsets


def disclosure_filter(profile: UserProfile):
    """Return a case- and accent-insensitive redactor for explicitly named material."""
    terms, unresolved = _disclosure_rules(profile)
    if unresolved:
        raise ValueError(
            "Uma restrição de confidencialidade precisa do nome exato a omitir. "
            "Em Meu perfil, escreva esse nome entre aspas na restrição."
        )
    if not terms:
        return str

    variants = [
        r"[\s\-–—_*]+".join(re.escape(part) for part in re.split(r"[\s\-–—_*]+", term))
        for term in terms
    ]
    pattern = re.compile(_BOUNDARY.format("|".join(variants)))

    def redact(value: str) -> str:
        # Preserve the unaffected wording and replace only the spans actually matched.
        folded, offsets = _folded_spans(value)
        parts, cursor = [], 0
        for hit in pattern.finditer(folded):
            begin = offsets[hit.start()]
            end = offsets[hit.end() - 1] + 1
            while end < len(value) and unicodedata.combining(value[end]):
                end += 1
            parts.extend((value[cursor:begin], PRIVATE_MARKER))
            cursor = end
        if not parts:
            return value
        parts.append(value[cursor:])
        return "".join(parts)

    return redact


def profile_for_resume(profile: UserProfile) -> UserProfile:
    """Retain the public parts of the profile for prompts, exports and provenance."""
    redact = disclosure_filter(profile)
    if redact is str:
        return profile
    source = profile.model_dump()

    def public(value):
        if isinstance(value, str):
            return value if redact(value) == value else ""
        if isinstance(value, list):
            return [item for entry in value if (item := public(entry)) != ""]
        if isinstance(value, dict):
            return {key: public(item) for key, item in value.items()}
        return value

    data = public(source)
    data.update(generation_constraints=[], contact_notes=[], screening_answers={})
    if not public(profile.full_name):
        data.update(first_name="", last_name="")
    if not public(profile.location):
        data.update(city="", state="", country="")
    if not public(profile.phone_full):
        data.update(phone="", phone_country_code="")
    entries = []
    for raw, entry in zip(source["career_entries"], data["career_entries"], strict=True):
        if not entry.get("id") or (raw["text"] and not entry.get("text")):
            continue
        entry["activities"] = [
            activity
            for activity in entry["activities"]
            if activity.get("title") and activity.get("text")
        ]
        entries.append(entry)
    data["career_entries"] = entries
    return UserProfile.model_validate(data)
