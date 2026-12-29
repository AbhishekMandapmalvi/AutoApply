"""Questions that employers word differently but that ask the same thing (#220).

``identify`` names the shared question behind a form's question, or None. It is strict on
purpose: a wrong automatic answer is worse than asking. Combined questions ("authorized to
work without sponsorship") are not shared, and an answer fills a form only if exactly one of
the form's choices means the same. Pure: no I/O, no model.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from answers.models import (
    Answer,
    Category,
    FieldType,
    Option,
    Question,
    normalise_question,
)
from core.job_facets import country_in, country_name

# Added to the label of a question about "the country of this job" (answers/coverage.py).
LOCATION_QUALIFIER = " (job location: "
NOT_APPLICABLE = "N/A"

_SELECTS = (FieldType.SINGLE_SELECT, FieldType.MULTI_SELECT)
_TEXTS = (FieldType.TEXT, FieldType.LONG_TEXT)
_YES_NO = ("Yes", "No")
DECLINE = "I don't wish to answer"
_DECLINES = r"\b(?:don t wish|do not wish|decline|prefer not|choose not)\b"

# Answer offered to the owner -> what a form's choice may say, best first. Matched against
# normalised labels.
_EDUCATION = {
    "High school": (r"^high school",),
    "Associate degree": (r"^associate",),
    "Bachelor's degree": (r"^bachelor",),
    "Master's degree": (r"^master",),
    "Doctorate": (r"^(?:doctora|ph ?d)",),
}
_HEARD = {
    "Company website": (r"^(?!.*\buniversity\b).*\b(?:career|careers|company)\b.*\b(?:web ?site|site|page)\b"
                        r"|\bweb ?site\b(?!.*\bsearch\b)",),
    "LinkedIn": (r"^linkedin$", r"\blinkedin\b"),
    "Indeed": (r"\bindeed\b",),
    "Glassdoor": (r"\bglassdoor\b",),
    "Someone I know": (r"\b(?:friend|word of mouth)\b",),        # not "referral": that is a claim
}
_GENDER = {
    "Male": (r"^(?:male|man)$",),
    "Female": (r"^(?:female|woman)$",),
    "Non-binary": (r"^non ?binary\b",),
    DECLINE: (_DECLINES,),
}
_ASIAN = r"^asian\b"
_RACE = {
    "American Indian or Alaska Native": (r"\b(?:native american|american indian|alaskan? native)\b",),
    "Asian": (_ASIAN,),
    "East Asian": (r"^east asian\b", _ASIAN),
    "South Asian": (r"^south asian\b", _ASIAN),
    "Southeast Asian": (r"^southeast asian\b", _ASIAN),
    "Black or African American": (r"^black\b",),
    "Hispanic or Latino": (r"^(?:hispanic|latin[oax]?)\b",),
    "Middle Eastern or North African": (r"^middle eastern\b",),
    "Native Hawaiian or Pacific Islander": (r"\b(?:hawaiian|pacific islander)\b",),
    "White": (r"^white\b",),
    "Two or more races": (r"^two or more\b",),
    DECLINE: (_DECLINES,),
}
_VETERAN = {
    "I am not a veteran": (
        r"^(?:no )?i am not a veteran\b", r"^i have never served\b",
        r"^i am not a protected veteran\b"),
    "I am a protected veteran": (
        r"^i am a protected veteran\b", r"^i identify as (?:a protected veteran|one or more)\b"),
    "I am a veteran, but not a protected one": (
        r"^i identify as a (?:veteran but not a protected|non protected) veteran\b",
        r"^i am not a protected veteran\b"),
    DECLINE: (_DECLINES,),
}
_DISABILITY = {
    "Yes": (r"^yes\b",),
    "No": (r"^no\b(?!.*\bwish\b)",),
    DECLINE: (_DECLINES,),
}
_ORIENTATION = {
    "Heterosexual": (r"^(?:heterosexual|straight)\b",),
    "Gay or lesbian": (r"^(?:homosexual|gay (?:and |or |and or )?lesbian)\b",),
    "Bisexual": (r"^bi ?sexual\b",),
    DECLINE: (_DECLINES,),
}


@dataclass(frozen=True)
class Shared:
    keys: tuple[str, ...]            # stored answers that may fill it, best first
    question: str | None = None      # what the owner is asked; None: the form's own question
    choices: Mapping[str, tuple[str, ...]] | None = None
    category: Category = Category.GENERAL
    joined: bool = False             # all keys together make the answer
    only: str | None = None          # the one answer that holds for every company

    def asked(self, form: Question) -> Question | None:
        """The one question for the owner that stands for every wording."""
        if self.question is None:
            return None
        return replace(
            form, label=self.question, description="", category=self.category,
            field_type=FieldType.SINGLE_SELECT if self.choices else FieldType.TEXT,
            options=tuple(Option(c, c) for c in self.choices or ()))


def _strip(label: str) -> str:
    """Without the notes in parentheses, which name examples and exceptions."""
    return re.sub(r"\([^()]*\)", " ", label)


def _country(label: str) -> str | None:
    """ISO code of the one country a question is about."""
    form, _, place = label.partition(LOCATION_QUALIFIER)
    if not place:
        return country_in(_strip(form))
    code = country_in(place)
    return code if code and place == f"{country_name(code)})" else None    # not a city


def _in_country(code: str) -> str:
    the = "the " if code in ("US", "GB", "AE", "NL", "PH", "CZ") else ""
    return f"{the}{country_name(code)}"


def _is_yes_no(question: Question) -> bool:
    return (question.field_type == FieldType.SINGLE_SELECT
            and sorted(normalise_question(o.label) for o in question.options) == ["no", "yes"])


_AUTHORISED = re.compile(r"\b(?:authori[sz]ed|authori[sz]ation|right) to work\b|\bwork authori[sz]ation\b")
_NOT_PLAIN = re.compile(
    r"\bsponsor\w*|\bwithout\b|\bunrestricted\b|\brestrictions?\b|\bany employer\b|\bcitizen\w*"
    r"|\breside\b|\bvisa\b|\bonly\b|\bpermanent\w*|\bindefinite\w*")
_SPONSOR = re.compile(r"^(?:will|would|do) you\b.*\b(?:require|need)\b.*\bsponsor\w*")
_NOT_SPONSOR = re.compile(r"\bwithout\b|\bif (?:yes|no|so)\b|\bcurrent location\b|\bkind of\b")
_WORKED = re.compile(
    r"^(?:have|are|were) you\b.*\b(?:work(?:ed)?|employed|engaged|consulted|employee)\b")
_BEFORE = re.compile(r"\b(?:ever|before|past|previous(?:ly)?|former)\b")
_HEAR = re.compile(r"^(?:how|where) (?:did|have) you (?:first )?(?:hear|heard|learn|learned|find out) about\b")

# Relocating plus another promise is not the stored question.
_MORE_THAN_RELOCATING = re.compile(r"\b(?:commut\w*|expenses?|cost|without|and|days?|office)\b")
_BASED_IN_US = re.compile(r"^if you are based in the (?:us|united states) ")
_RELOCATE = re.compile(r"\b(?:are|would) you (?:be )?(?:open|willing) (?:to|for) relocat\w*\b")

_PROFILE = (
    (r"(?:what is your )?legal first name", ("profile.first_name",)),
    (r"(?:what is your )?legal last name|preferred last name", ("profile.last_name",)),
    (r"preferred first name|(?:what is your )?preferred name",
     ("profile.preferred_name", "profile.first_name")),
    (r"where are you (?:currently )?located|where do you currently (?:live|reside)"
     r"|what (?:is )?your current location|what is your current location"
     r"|what city and state do you (?:live|reside) in", ("profile.location",)),
    (r"(?:what (?:is|s) your )?(?:zip(?: code)?|postal code|zip postal code)"
     r"|what is the zip code of your primary residence", ("profile.zip_code",)),
)
_ADDRESS = ("profile.address_line1", "profile.address_line2", "profile.city", "profile.state",
            "profile.zip_code")
_OPTIONAL_PART = "profile.address_line2"
_DEMOGRAPHIC = (
    (r"\bdisabilit", "demographic.disability_status", "What is your disability status?",
     _DISABILITY),
    (r"\b(?:veteran|military)", "demographic.veteran_status", "What is your veteran status?",
     _VETERAN),
    (r"\bsexual orientation\b", "demographic.sexual_orientation",
     "What is your sexual orientation?", _ORIENTATION),
    (r"\b(?:race|racial|ethnicity)\b", "demographic.race_ethnicity",
     "What is your race or ethnicity?", _RACE),
    (r"\bgender\b|\byour sex\b", "demographic.gender", "What is your gender?", _GENDER),
)


def identify(question: Question, company: str = "") -> Shared | None:
    """The shared question behind `question`, whose category is already decided."""
    form = question.label.split(LOCATION_QUALIFIER)[0]
    full = normalise_question(form)
    text = normalise_question(_strip(form))
    if question.category == Category.DEMOGRAPHIC:
        full, text = _BASED_IN_US.sub("", full), _BASED_IN_US.sub("", text)
    if question.category == Category.LEGAL or re.match(r"if\b", text):
        return None

    if question.category == Category.DEMOGRAPHIC:
        if question.field_type in _SELECTS and "transgender" not in text:
            for pattern, key, asked, choices in _DEMOGRAPHIC:
                if re.search(pattern, full):
                    return Shared((key,), asked, choices, Category.DEMOGRAPHIC)
        return None

    if question.category == Category.ELIGIBILITY:
        code = _country(question.label) if _is_yes_no(question) and len(text) < 220 else None
        if code is None:
            return None
        yes_no = {"Yes": (r"^yes$",), "No": (r"^no$",)}
        if (_AUTHORISED.search(text) and re.match(r"(?:are|do) you\b", text)
                and not _NOT_PLAIN.search(text)):
            return Shared((f"shared.work_authorization.{code}",),
                          f"Are you legally authorized to work in {_in_country(code)}?",
                          yes_no, Category.ELIGIBILITY)
        if (_SPONSOR.search(full) and re.search(r"\b(?:future|ever)\b", full)
                and not _NOT_SPONSOR.search(text)):
            return Shared((f"shared.requires_sponsorship.{code}",),
                          "Will you now or in the future require visa sponsorship to work in "
                          f"{_in_country(code)}?", yes_no, Category.ELIGIBILITY)
        return None

    if question.field_type in _TEXTS:
        for pattern, keys in _PROFILE:
            if re.fullmatch(pattern, text):
                return Shared(keys)
        if text == "legal address":
            return Shared(_ADDRESS, joined=True)
        if re.fullmatch(r"(?:current|most recent) (?:company|employer)"
                        r"|what (?:company are you currently employed at or have worked at most"
                        r" recently|is your current or most recent company)", text):
            return Shared(("shared.current_company",),
                          "What is your current or most recent company?")
    if _HEAR.match(text) and question.field_type in (*_SELECTS, *_TEXTS):
        return Shared(("shared.heard_from",), "How did you hear about the jobs you apply for?",
                      _HEARD)
    if question.field_type not in _SELECTS:
        return None
    if re.search(r"\bhighest\b.*\b(?:education|degree)\b", text):
        return Shared(("shared.education_level",), "What is your highest level of education?",
                      _EDUCATION)
    if _RELOCATE.search(text) and not _MORE_THAN_RELOCATING.search(text):
        return Shared(("standing.willing_to_relocate",),
                      choices={"Yes": (r"^yes$",), "No": (r"^no$",)})
    if text == normalise_question(_WORKED_QUESTION) or (
            _WORKED.search(text) and _BEFORE.search(text) and _names(company, text)):
        return Shared(("shared.worked_before",), _WORKED_QUESTION,
                      {"Yes": (r"^yes$",), "No": (r"^no\b", r"^i have never\b")}, only="No")
    return None


_WORKED_QUESTION = "Have you ever worked for any company you apply to here?"


def _names(company: str, text: str) -> bool:
    name = normalise_question(company)
    return bool(name) and f" {name} " in f" {text} "


def _said(value: Any) -> str | None:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return _said(value[0]) if len(value) == 1 else None
    return str(value).strip() or None if isinstance(value, (str, int, float)) else None


def _choose(question: Question, patterns: tuple[str, ...]) -> Any:
    """The value of the one option that fits the first pattern any option fits."""
    for pattern in patterns:
        hits = [o.value for o in question.options
                if re.search(pattern, normalise_question(o.label))]
        if hits:
            if len(hits) > 1:
                return None
            return hits if question.field_type == FieldType.MULTI_SELECT else hits[0]
    return None


def fill(shared: Shared, question: Question, answers: Mapping[str, Answer]) -> tuple[Any, int] | None:
    """(value for the form, id of the answer), or None if nothing stored fits for sure."""
    if shared.joined:
        parts = [answers.get(key) for key in shared.keys]
        missing = [k for k, a in zip(shared.keys, parts, strict=True)
                   if a is None and k != _OPTIONAL_PART]
        if missing:
            return None
        found = [a for a in parts if a is not None]
        return ", ".join(str(a.value) for a in found), found[0].id
    for key in shared.keys:
        answer = answers.get(key)
        said = _said(answer.value) if answer else None
        if answer is None or said is None:
            continue
        if shared.only and said != shared.only:
            return None                          # true for one company: ask for each
        if question.field_type in _TEXTS:
            return said, answer.id
        known = {normalise_question(c): p for c, p in (shared.choices or {}).items()}
        value = _choose(question, known.get(normalise_question(said), ()))
        return None if value is None else (value, answer.id)
    return None


_FOLLOW_UP = re.compile(r"if (?:you (?:answered|selected|said) )?(yes|no)\b")


def follows(question: Question) -> str | None:
    """'yes' or 'no': the answer to the question before it that makes this one apply."""
    match = _FOLLOW_UP.match(normalise_question(question.label))
    return match.group(1) if match else None


def not_applicable(question: Question) -> Any:
    """How to say on the form that a follow-up does not apply; None if it has no way."""
    if question.field_type in _TEXTS:
        return NOT_APPLICABLE
    if question.field_type in _SELECTS:
        return _choose(question, (r"^(?:n a|not applicable)\b",))
    return None


def polarity(question: Question, value: Any) -> str | None:
    """'yes' or 'no' if the value chosen for `question` says so."""
    if question.field_type != FieldType.SINGLE_SELECT:
        return None
    label = next((normalise_question(o.label) for o in question.options if o.value == value), "")
    match = re.match(r"(yes|no|i have never)\b", label)
    return None if match is None else "yes" if match.group(1) == "yes" else "no"
