"""Questions that employers word differently but that ask the same thing (#220).

``identify`` names the shared question behind a form's question, or None. It is strict on
purpose: a wrong automatic answer is worse than asking. Combined questions ("authorized to
work without sponsorship") are not shared, and an answer fills a form only if exactly one of
the form's choices means the same. Pure: no I/O, no model.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from answers import derived
from answers.models import (
    Answer,
    Category,
    FieldType,
    Option,
    Question,
    normalise_question,
)
from core.filter import _US_STATES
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
_HISPANIC = {
    "Yes": (r"^yes\b", r"^(?:i am )?(?:hispanic|latin[oax]?)\b"),
    "No": (r"^no\b(?!.*\bwish\b)", r"^(?:i am )?not (?:hispanic|latin[oax]?)\b"),
    DECLINE: (_DECLINES,),
}
_PRONOUNS = {
    "He/him": (r"^he him\b",),
    "She/her": (r"^she her\b",),
    "They/them": (r"^they them\b",),
    DECLINE: (_DECLINES,),
}
_PLAIN_YES_NO = {"Yes": (r"^yes$",), "No": (r"^no$",)}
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
    number: bool = False             # years, put into the form's ranges
    at_least: float | None = None    # "Do you have N+ years ...?"
    employer: str | None = None      # "Have you ever worked for <another company>?"
    employed_now: bool = False       # "Do you work for <another company>?"
    every: bool = False              # "Yes" only if all keys say so
    lives: bool = False              # a list of states or cities
    within: bool = False             # part of the owner's experience, see _within
    degree: str | None = None        # "Do you have a <degree> or higher?"

    def asked(self, form: Question) -> Question | None:
        """The one question for the owner that stands for every wording."""
        if self.question is None:
            return None
        return replace(
            form, label=self.question, description="", category=self.category,
            field_type=(FieldType.NUMBER if self.number else FieldType.SINGLE_SELECT
                        if self.choices else FieldType.TEXT),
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


def _authorised_question(code: str) -> str:
    return f"Are you legally authorized to work in {_in_country(code)}?"


def _sponsor_question(code: str) -> str:
    return ("Will you now or in the future require visa sponsorship to work in "
            f"{_in_country(code)}?")


def _is_yes_no(question: Question) -> bool:
    return (question.field_type == FieldType.SINGLE_SELECT
            and sorted(normalise_question(o.label) for o in question.options) == ["no", "yes"])


_AUTHORISED = re.compile(r"\b(?:authori[sz]ed|authori[sz]ation|right) to work\b|\bwork authori[sz]ation\b")
_NOT_PLAIN = re.compile(
    r"\bsponsor\w*|\bwithout\b|\bunrestricted\b|\brestrictions?\b|\bany employer\b|\bcitizen\w*"
    r"|\breside\b|\bvisa\b|\bonly\b|\bpermanent\w*|\bindefinite\w*")
_SPONSOR = re.compile(r"^(?:will|would|do) you\b.*\b(?:require|need)\b.*\b(?:sponsor\w*|petition)\b")
_NOT_SPONSOR = re.compile(r"\bwithout\b|\bif (?:yes|no|so)\b|\bcurrent location\b|\bkind of\b")
_WORKED = re.compile(
    r"^(?:have|are|were) you\b.*\b(?:work(?:ed)?|employed|engaged|consulted|employee)\b")
_OTHER_EMPLOYER = re.compile(
    r"(have you ever been employed by|have you ever worked (?:for|at)|are you currently employed by"
    r"|do you currently work (?:for|at)) (\w+(?: \w+)?)")
_BEFORE = re.compile(r"\b(?:ever|before|past|previous(?:ly)?|former)\b")
_HEAR = re.compile(r"^(?:how|where) (?:did|have) you (?:first )?(?:hear|heard|learn|learned|find out) about\b")

# Relocating plus another promise is not the stored question.
_RELOCATE_AND_COMMUTE = re.compile(
    r"\bare you willing to relocate and commute to (?:this|the) (?:position s |job s )?(?:designated )?office$")
_NEAR_OR_RELOCATE = re.compile(
    r"\bdo you currently reside in commut\w+ proximity to\b.*\bor are you open to relocating$")
_LIVE_OR_RELOCATE = re.compile(
    r"\bdo you currently live near one of these locations or will you relocate to one$")
_HYBRID_SETTING = re.compile(r"^are you open to work(?:ing)? (?:on|in) a hybrid setting\b")
_LIVES_IN = re.compile(
    r"where (?:do you (?:currently )?(?:live|reside)|are you (?:currently )?located)"
    r"|select the metropolitan area (?:to )?closest to your city of residence")
_MORE_THAN_RELOCATING = re.compile(r"\b(?:commut\w*|expenses?|cost|without|and|days?|office)\b")
_OFFICE = re.compile(
    r"\b(?:willing|open|able) to work(?:ing)?\b.*\b(?:offices?|onsite|on site|headquarters)\b"
    r"|\bwill you come into the\b.*\boffice\b"
    r"|\b(?:hybrid|onsite|on site) role\b.*\boffice\b.*\bable to meet this requirement$")
_NOT_OFFICE = re.compile(r"\b(?:remote\w*|relocat\w*|near|live|reside|currently|you based|weekends?|travel\w*)\b")
_BOUND = re.compile(r"^are you (?:currently )?(?:subject to|bound by) any non (?:compete|solicit\w*)\b")
_TEXT_FACTS = (
    (r"(?:what is your )?(?:current|most recent|current or most recent) (?:job )?title",
     "shared.current_title", "What is your current or most recent job title?"),
    (r"(?:what )?school(?: name)?|what school are you currently attending did you graduate from"
     r"|what school did you (?:attend|graduate from)(?: most recently)?",
     "shared.school", "What school did you attend most recently?"),
    (r"what is your (?:desired|earliest|preferred) start date|(?:desired|earliest) start date",
     "standing.start_date", "What is your earliest start date?"),
    (r"(?:what is your )?(?:desired|expected) salary|salary expectations?"
     r"|what are your (?:salary|compensation) expectations(?: for this role)?"
     r"|what is your (?:salary|compensation) expectation(?: for this role)?", "standing.salary_expectation",
     "What salary do you expect?"),
    (r"notice period|what is your (?:current )?notice period", "shared.notice_period",
     "What is your notice period?"),
    (r"from where do you intend to work|where do you (?:intend|plan) to work from",
     "shared.work_location", "Where do you plan to work from?"),
)
_YEARS = (
    (r"years of experience total(?: amount)?|total years of (?:work |professional )?experience"
     r"|do you have [\d ]+ (?:or (?:more|greater) )?years of experience"
     r"|how many years of work experience do you have in total",
     "standing.years_experience", "How many years of work experience do you have in total?"),
    (r"how many years of professional software engineering experience do you have"
     r"(?: without internships)?"
     r"|how many years of professional experience do you have in software engineering"
     r"|how many years of hands on coding experience do you have in a professional software"
     r" engineering setting"
     r"|do you have [\w ]+ or more years of software engineering experience in a professional work"
     r" environment"
     r"|do you have [\d ]+ (?:or (?:more|greater) )?years of professional software engineering"
     r" experience", "shared.years_software",
     "How many years of professional software engineering experience do you have, without "
     "internships?"),
    (r"how many years of (?:software )?engineering (?:leadership|management) experience do you"
     r" have|how many years have you led software engineers", "shared.years_leading",
     "How many years have you led software engineers?"),
)
_AT_LEAST = re.compile(r"^do you have (?:[a-z]+ \()?(\d+(?:\.\d+)?)\)? ?(?:\+|or (?:more|greater)) ?years", re.I)
# Work of one kind, on the job: no longer than the owner's whole experience. Without "on the
# job" a course or a hobby could count too.
_PART_OF_WORK = re.compile(
    r"^(?:do you have [\d ]+ years of|how many years of)\b.*\bexperience\b")
_ON_THE_JOB = re.compile(
    r"\bprofessional\b|\bin production\b|\bas an? [\w ]*engineer\b|\bin an? [\w ]*(?:role|roles)\b"
    r"|\bengineering focused teams\b")
_SOFTWARE_AT_LEAST = re.compile(
    r"do you have [\d ]+ years of professional work experience"
    r"|how many years of experience do you have in a data engineer or software engineer role")
_DEGREE_OR_HIGHER = re.compile(r"do you have an? (associate|bachelor|master) ?s? degree or higher")
_YES_OR_NO = {"Yes": (r"^yes\b",), "No": (r"^no\b",)}


@dataclass(frozen=True)
class _Fact:
    """A yes-or-no question about the owner."""
    pattern: str                     # searched in the normalised label
    key: str
    question: str | None             # None: a narrower wording of the same key
    category: Category = Category.GENERAL
    only: str | None = None


_FACTS = tuple(replace(fact, key=f"shared.{fact.key}") for fact in (
    _Fact(r"^(?:to the best of your knowledge )?do you have (?:any )?(?:personal or familial"
          r" relationships?|family members|relatives)\b(?!.*\binvestment)", "relatives",
          "Do you have relatives, a partner or close friends who work for a company you apply to "
          "here, or for its suppliers or partners?", only="No"),
    _Fact(r"^do you have any (?:outside business activit|other job side business)"
          r"|^are you currently engaged in any additional employment or business activities",
          "outside_work",
          "Do you have any other job, side business, advisory or board role, or a stake in a "
          "supplier or competitor of a company you apply to here?", only="No"),
    _Fact(r"^are you an? (?:u s|us) (?:person\b|citizen\b.*\brefugee\b.*\basylee\b)", "us_person",
          "Are you a U.S. citizen, national, lawful permanent resident, refugee or asylee?",
          Category.ELIGIBILITY),
    _Fact(r"^are you an? (?:u s|us) citizen or (?:u s |us )?(?:lawful )?permanent resident$",
          "us_person", None, Category.ELIGIBILITY, only="No"),
    _Fact(r"\b(?:citizen\w*|residen\w*|located)\b.*\bcuba\b.*\biran\b.*\bnorth korea\b.*\bsyria\b",
          "sanctioned_country",
          "Are you a citizen or resident of, or located in, Belarus, Cuba, Iran, North Korea, "
          "Russia, Syria or a Russian-occupied region of Ukraine?",
          Category.ELIGIBILITY, only="No"),
    _Fact(r"^are you (?:at least |over (?:the age of )?)?18\b.{0,30}$", "over_18",
          "Are you at least 18 years old?", Category.ELIGIBILITY),
    _Fact(r"\bever worked for a (?:u s|us) government\b", "us_government_work",
          "Do you work, or have you ever worked for a U.S. government body, as an employee or "
          "contractor?"),
    _Fact(r"\bdo you (?:require|need) relocation (?:assistance|support|help)\b", "relocation_help",
          "Do you need relocation help from the employer?"),
    _Fact(r"\bdo you accept the (?:listed |posted )?salary range\b"
          r"|^are you comfortable (?:interviewing for|with) the salary\b", "salary_range",
          "Do you accept the salary range listed in the job posting?", only="Yes"),
    _Fact(r"^may we contact your current employer\b", "contact_employer",
          "May we contact your current employer?"),
    _Fact(r"^are you currently serving (?:a |your )?notice period\b", "serving_notice",
          "Are you currently serving a notice period?"),
    _Fact(r"^have you directly managed a team of (?:software )?engineers\b", "managed_engineers",
          "Have you directly managed a team of software engineers?"),
))
_OTHER_SANCTIONS = re.compile(
    r"\b(?:sudan|venezuela|china|myanmar|burma|lebanon|iraq|libya|yemen|somalia|afghanistan)\b")
_COUNTRY_OF_RESIDENCE = re.compile(
    r"(?:what is your )?(?:current )?country of residence"
    r"|please (?:choose|select) the country (?:in which you are|you are|where you are)"
    r" (?:currently )?(?:located|residing)|what country do you (?:currently )?(?:live|reside) in")
_BASED_IN_US = re.compile(r"^if you are based in the (?:us|united states) ")
_RELOCATE = re.compile(r"\b(?:are|would) you (?:be )?(?:open|willing) (?:to|for) relocat\w*\b")

_PROFILE = (
    (r"(?:what is your )?legal first name", ("profile.first_name",)),
    (r"(?:what is your )?legal last name|preferred last name", ("profile.last_name",)),
    (r"preferred first name|(?:what is your )?preferred name",
     ("profile.preferred_name", "profile.first_name")),
    (r"linkedin(?: profile)?(?: url| link)?|professional profile", ("profile.linkedin_url",)),
    (r"github(?: profile)?(?: url| link)?", ("profile.github_url",)),
    (r"(?:personal |portfolio )?website(?: url)?|portfolio(?: url| link)?",
     ("profile.portfolio_url",)),
    (r"what s the name you d prefer us to use(?: throughout the interview process)?",
     ("profile.preferred_name", "profile.first_name")),
    (r"where are you (?:currently )?located|where do you currently (?:live|reside)"
     r"|what (?:is )?your current location|what is your current location"
     r"|what city and state do you (?:live|reside) in", ("profile.location",)),
    (r"in what city state and zip(?: code)? are you currently residing",
     ("profile.city", "profile.state", "profile.zip_code")),
    (r"where do you currently reside please enter city state province region country",
     ("profile.city", "profile.state", "profile.country")),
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
    (r"\btransgender\b", "demographic.transgender", "Do you identify as transgender?",
     _DISABILITY),
    (r"\blgbtq", "demographic.lgbtq", "Do you identify as LGBTQ+?", _DISABILITY),
    (r"\b(?:hispanic|latin[oax]?)\b", "demographic.hispanic_latino",
     "Are you Hispanic or Latino?", _HISPANIC),
    (r"\bpronouns?\b", "demographic.pronouns", "What are your pronouns?", _PRONOUNS),
    (r"\bgender\b|\byour sex\b", "demographic.gender", "What is your gender?", _GENDER),
)


def identify(question: Question, company: str = "") -> Shared | None:
    """The shared question behind `question`, whose category is already decided."""
    form = question.label.split(LOCATION_QUALIFIER)[0]
    full = normalise_question(form)
    text = normalise_question(_strip(form))
    if question.category == Category.DEMOGRAPHIC:
        full, text = _BASED_IN_US.sub("", full), _BASED_IN_US.sub("", text)
    if question.category == Category.LEGAL:
        return None
    if special := _about_status(question, text):
        return special
    # "If yes, will you require sponsorship?" stands on its own.
    if re.match(r"if yes will you now or in the future require\b", text):
        full, text = full.removeprefix("if yes "), text.removeprefix("if yes ")
    if re.match(r"if\b", text):
        return None

    if question.category == Category.DEMOGRAPHIC:
        if question.field_type in _SELECTS:
            if re.search(r"\bethnicity\b", full) and any(
                    re.match(r"not hispanic\b", normalise_question(o.label)) for o in question.options):
                return Shared(("demographic.hispanic_latino",), "Are you Hispanic or Latino?",
                              _HISPANIC, Category.DEMOGRAPHIC)
            for pattern, key, asked, choices in _DEMOGRAPHIC:
                if re.search(pattern, full):
                    return Shared((key,), asked, choices, Category.DEMOGRAPHIC)
        return None

    if fact := _fact(question, text):
        return fact
    if moving := _about_moving(question, text):
        return moving
    if question.category == Category.ELIGIBILITY:
        if combined := _combined_right(question, text):
            return combined
        if _is_yes_no(question) and re.fullmatch(
                r"are you (?:legally )?authori[sz]ed to work in the country (?:that |where |in which )?"
                r"you (?:currently )?reside(?: in)?", text):
            return Shared(("shared.work_authorization.home",), category=Category.ELIGIBILITY)
        code = _country(question.label) if _is_yes_no(question) and len(text) < 220 else None
        if code is None:
            return None
        yes_no = _PLAIN_YES_NO
        if (_AUTHORISED.search(text) and re.match(r"(?:are|do) you\b", text)
                and not _NOT_PLAIN.search(text)):
            return Shared((f"shared.work_authorization.{code}",),
                          _authorised_question(code),
                          yes_no, Category.ELIGIBILITY)
        if (_SPONSOR.search(full) and re.search(
                r"\b(?:future|ever)\b|\bto continue or extend your work authori[sz]ation\b", full)
                and not _NOT_SPONSOR.search(text)):
            return Shared((f"shared.requires_sponsorship.{code}",),
                          _sponsor_question(code), yes_no, Category.ELIGIBILITY)
        return None

    for pattern, key, wording in _YEARS:
        # The years as a word ("4.5+") are read from the label itself.
        if re.fullmatch(pattern, text) and question.field_type in (
                *_TEXTS, *_SELECTS, FieldType.NUMBER):
            wanted = _AT_LEAST.match(form.strip())
            if text.startswith("do you have") and not (wanted and _is_yes_no(question)):
                return None
            return Shared((key,), wording, number=True,
                          at_least=float(wanted.group(1)) if wanted else None)
    if question.field_type == FieldType.SINGLE_SELECT:
        if _SOFTWARE_AT_LEAST.fullmatch(text):
            return Shared(("shared.years_software", "standing.years_experience"), within=True,
                          at_least=_least(form))
        if _PART_OF_WORK.match(text) and _ON_THE_JOB.search(text):
            return Shared(("standing.years_experience",), within=True, at_least=_least(form))
        if _is_yes_no(question) and (level := _DEGREE_OR_HIGHER.fullmatch(text)):
            return Shared(("shared.education_level",), degree=level.group(1))
        if _LIVES_IN.fullmatch(text) and len(question.options) > 20:
            return Shared(("profile.state", "profile.city", "profile.country"), lives=True)
    if question.field_type in _SELECTS and _COUNTRY_OF_RESIDENCE.fullmatch(text):
        return Shared(("profile.country",))
    if question.field_type in _TEXTS:
        for pattern, keys in _PROFILE:
            if re.fullmatch(pattern, text):
                return Shared(keys, joined="profile.city" in keys)
        for pattern, key, wording in _TEXT_FACTS:
            if re.fullmatch(pattern, text):
                return Shared((key,), wording)
        if text == "legal address":
            return Shared(_ADDRESS, joined=True)
        if re.fullmatch(r"(?:current|most recent) (?:company|employer)"
                        r"|what (?:company are you currently employed at or have worked at most"
                        r" recently|is your current or most recent company)", text):
            return Shared(("shared.current_company",),
                          _COMPANY_QUESTION)
    if _HEAR.match(text) and question.field_type in (*_SELECTS, *_TEXTS):
        return Shared(("shared.heard_from",), _HEARD_QUESTION,
                      _HEARD)
    if question.field_type not in _SELECTS:
        return None
    if re.search(r"\bhighest\b.*\b(?:education|degree)\b", text):
        return Shared(("shared.education_level",), _EDUCATION_QUESTION,
                      _EDUCATION)
    if _RELOCATE.search(text) and not _MORE_THAN_RELOCATING.search(text):
        return Shared(("standing.willing_to_relocate",),
                      choices=_PLAIN_YES_NO)
    if _is_yes_no(question):
        if text == normalise_question(_OFFICE_QUESTION) or (
                _OFFICE.search(text) and not _NOT_OFFICE.search(text)):
            return Shared(("shared.works_from_office",), _OFFICE_QUESTION, _PLAIN_YES_NO,
                          only="Yes")
        if text == normalise_question(_BOUND_QUESTION) or _BOUND.match(text):
            return Shared(("shared.restrictive_agreement",), _BOUND_QUESTION, _PLAIN_YES_NO,
                          only="No")
    if _is_yes_no(question) and not _names(company, text) and (
            other := _OTHER_EMPLOYER.fullmatch(text)):
        return Shared((derived.COMPANIES,), employer=other.group(2),
                      employed_now=other.group(1).startswith("are"))
    if text == normalise_question(_WORKED_QUESTION) or (
            _WORKED.search(text) and _BEFORE.search(text) and _names(company, text)):
        return Shared(("shared.worked_before",), _WORKED_QUESTION,
                      {"Yes": (r"^yes$",), "No": (r"^no\b", r"^i have never\b")}, only="No")
    return None


def _least(form: str) -> float | None:
    wanted = _AT_LEAST.match(form.strip())
    return float(wanted.group(1)) if wanted else None


def _about_moving(question: Question, text: str) -> Shared | None:
    """The office and moving there, in one question."""
    if question.field_type != FieldType.SINGLE_SELECT:
        return None
    moves = "standing.willing_to_relocate"
    if _NEAR_OR_RELOCATE.search(text):
        # "No" leaves open whether the owner lives nearby.
        return Shared((moves,), choices={"Yes": (r"^i am willing to relocate\b",)}, only="Yes")
    if not _is_yes_no(question):
        return None
    if _RELOCATE_AND_COMMUTE.search(text):
        return Shared((moves, "shared.works_from_office"), every=True)
    if _LIVE_OR_RELOCATE.search(text):
        return Shared((moves,), choices=_PLAIN_YES_NO, only="Yes")
    if _HYBRID_SETTING.match(text):
        return Shared(("shared.works_from_office",), choices=_PLAIN_YES_NO, only="Yes")
    return None


_RIGHT = {
    derived.UNRESTRICTED: (r"^yes no restrictions?$", r"^i am authori[sz]ed to work for any employer\b"),
    derived.SPONSOR_LATER: (r"^yes but i will need sponsorship in the future$",
                            r"^i require will require\b.*\bsponsorship\b"),
    derived.SPONSOR_NOW: (r"^no i need sponsorship now$",
                          r"^i require will require\b.*\bsponsorship\b"),
}


def _combined_right(question: Question, text: str) -> Shared | None:
    """Permission to work with the need for sponsorship among the choices."""
    code = _country(question.label)
    if (code and question.field_type == FieldType.SINGLE_SELECT and re.fullmatch(
            r"work authori[sz]ation|are you legally authori[sz]ed to work (?:full time )?in the"
            r" country where this job is based", text)
            and any(re.search(_RIGHT[derived.SPONSOR_LATER][0], normalise_question(o.label))
                    or re.search(_RIGHT[derived.SPONSOR_LATER][1], normalise_question(o.label))
                    for o in question.options)):
        return Shared((f"shared.right_to_work.{code}",), choices=_RIGHT,
                      category=Category.ELIGIBILITY)
    return None


def _fact(question: Question, text: str) -> Shared | None:
    first = sorted(normalise_question(o.label).split(" ")[0] for o in question.options)
    if question.field_type not in _TEXTS and (
            question.field_type != FieldType.SINGLE_SELECT or first != ["no", "yes"]):
        return None
    for fact in _FACTS:
        if not re.search(fact.pattern, text) or (
                fact.key == "shared.sanctioned_country" and _OTHER_SANCTIONS.search(text)):
            continue
        # A text field ("If yes, who?") takes a plain "No", but a "Yes" needs the details.
        only = fact.only or ("No" if question.field_type in _TEXTS else None)
        return Shared((fact.key,), fact.question, _YES_OR_NO, fact.category, only=only)
    return None


_CITIZENSHIP = re.compile(r"(?:what is your )?(?:most recent )?(?:country of )?(?:citizenship|nationality)"
                          r"|what is your (?:most recent )?country of citizenship")
_VISA_KINDS = {
    "H-1B": (r"^h ?1 ?b\b",), "L-1": (r"^l ?1\b",), "O-1": (r"^o ?1\b",), "TN": (r"^tn\b",),
    "E-3": (r"^e ?3\b",),
}


def _about_status(question: Question, text: str) -> Shared | None:
    """Questions that name a citizenship or a kind of visa."""
    if question.field_type not in (FieldType.SINGLE_SELECT, *_TEXTS):
        return None
    if _CITIZENSHIP.fullmatch(text):
        return Shared(("shared.citizenship",), category=Category.ELIGIBILITY)
    if question.field_type == FieldType.SINGLE_SELECT:
        if re.match(r"if no please identify your most recent country of citizenship\b.*"
                    r"\bif yes select n a$", text):
            return Shared(("shared.citizenship_unless_us_person",), category=Category.ELIGIBILITY,
                          choices={"N/A": (r"^(?:n a|not applicable)\b",)})
        if re.fullmatch(r"if yes what (?:kind|type) of (?:visa )?sponsorship will you require", text):
            return Shared(("shared.visa_kind",), choices=_VISA_KINDS,
                          category=Category.ELIGIBILITY)
    return None


_WORKED_QUESTION = "Have you ever worked for any company you apply to here?"
_COMPANY_QUESTION = "What is your current or most recent company?"
_HEARD_QUESTION = "How did you hear about the jobs you apply for?"
_EDUCATION_QUESTION = "What is your highest level of education?"
_OFFICE_QUESTION = "Can you work from a job's office on the days it asks for, wherever it is?"
_BOUND_QUESTION = "Are you subject to a non-compete or non-solicit restriction?"


@dataclass(frozen=True)
class Standard:
    """A question the owner can answer before any form asks it."""
    key: str
    question: str
    category: Category
    value_type: str                  # as in Answer
    options: tuple[str, ...] = ()
    country: str | None = None


def standard_questions(countries: Iterable[str] = ()) -> list[Standard]:
    """Everything identify() can reuse, apart from profile fields; the right to work once
    for each of `countries`."""
    general = Category.GENERAL
    found = []
    for code in countries:
        for name, question in (("work_authorization", _authorised_question(code)),
                               ("requires_sponsorship", _sponsor_question(code))):
            found.append(Standard(f"shared.{name}.{code}", question, Category.ELIGIBILITY,
                                  "choice", _YES_NO, code))
    found += [
        Standard("shared.worked_before", _WORKED_QUESTION, general, "choice", _YES_NO),
        Standard("shared.works_from_office", _OFFICE_QUESTION, general, "choice", _YES_NO),
        Standard("shared.restrictive_agreement", _BOUND_QUESTION, general, "choice", _YES_NO),
        Standard("shared.heard_from", _HEARD_QUESTION, general, "choice", tuple(_HEARD)),
        Standard("shared.education_level", _EDUCATION_QUESTION, general, "choice",
                 tuple(_EDUCATION)),
        Standard("shared.current_company", _COMPANY_QUESTION, general, "text"),
    ]
    found += [Standard(key, question, general, "text")
              for _, key, question in _TEXT_FACTS if key.startswith("shared.")]
    found += [Standard(key, question, general, "number")
              for _, key, question in _YEARS if key.startswith("shared.")]
    found += [Standard(f.key, f.question, f.category, "choice", _YES_NO)
              for f in _FACTS if f.question]
    found += [Standard(key, question, Category.DEMOGRAPHIC, "choice", tuple(choices))
              for _, key, question, choices in _DEMOGRAPHIC]
    return found


def core_questions(us: bool) -> list[Standard]:
    """The facts from which derived.derive works out the other answers, in the order asked."""
    general, legal = Category.GENERAL, Category.ELIGIBILITY
    known = {q.key: q for q in standard_questions()}
    return [
        Standard(derived.CITIZENSHIP, "Countries of citizenship", legal, "multi_choice"),
        *([Standard(derived.US_STATUS, "Status in the United States", legal, "choice",
                    derived.US_STATUSES)] if us else []),
        Standard(derived.COMPANIES, "Every company you have worked for", general, "multi_choice"),
        known["shared.years_software"], known["shared.education_level"], known["shared.school"],
        Standard(derived.AVAILABLE, "How soon can you start?", general, "choice",
                 derived.AVAILABILITY),
        Standard(derived.AGREED, "What is true for you?", general, "multi_choice",
                 derived.AGREED_OPTIONS),
        Standard(derived.EXCEPTIONS, "Do any of these apply to you?", general, "multi_choice",
                 derived.EXCEPTION_OPTIONS),
    ]


_HOME_KEYS = ("work_authorization", "requires_sponsorship")


def home_country(answers: Mapping[str, Answer]) -> str | None:
    """Where the owner lives, by the stored profile."""
    country = answers.get("profile.country")
    return country_in(str(country.value)) if country else None


def with_home(answers: dict[str, Answer]) -> dict[str, Answer]:
    """`answers` by key, with the general answers about the right to work, which name no
    country, standing for the country the owner lives in. One for that country goes first."""
    home = home_country(answers)
    if home:
        for name in _HOME_KEYS:
            if general := answers.get(f"standing.{name}"):
                answers.setdefault(f"shared.{name}.{home}", general)
    return answers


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


def _patterns(choices: Mapping[str, tuple[str, ...]], said: str) -> tuple[str, ...]:
    """Those of the standard answer that `said` is or, in the owner's own words, means."""
    text = normalise_question(said)
    exact = [p for c, p in choices.items() if normalise_question(c) == text]
    meant = exact or [p for p in choices.values() if any(re.search(x, text) for x in p)]
    return meant[0] if len(meant) == 1 else ()


_NUMBER = r"(\d+(?:\.\d+)?)"
_RANGES: tuple[tuple[str, Callable[..., bool]], ...] = (   # first pattern that fits; sure or no
    (rf"(?:more than|over) {_NUMBER}.*\bless than {_NUMBER}", lambda y, a, b: a < y < b),
    (rf"^(?:less than|under|<) ?{_NUMBER}", lambda y, a: y < a),
    (rf"^(?:more than|over|above|>) ?{_NUMBER}(\+?)", lambda y, a: y > a),
    (rf"^{_NUMBER} ?(?:-|to) ?{_NUMBER}\b", lambda y, a, b: a <= y <= b),
    (rf"^{_NUMBER} ?(?:\+|or more)", lambda y, a: y >= a),
)


def _in_range(label: str, years: float) -> bool:
    text = re.sub(r"[\u2010-\u2015]", "-", label).casefold().strip()
    for pattern, fits in _RANGES:
        if match := re.search(pattern, text):
            return fits(years, *(float(g) for g in match.groups() if g not in ("", "+")))
    return False


def _years(shared: Shared, question: Question, said: str) -> Any:
    """The answer in years as this form wants it. None unless exactly one choice fits."""
    try:
        years = float(said)
    except ValueError:
        return None
    if question.field_type not in _SELECTS:
        return said
    if shared.at_least is not None:
        return _choose(question, (r"^yes$" if years >= shared.at_least else r"^no$",))
    hits = [o.value for o in question.options if _in_range(o.label, years)]
    if len(hits) != 1:
        return None
    return hits if question.field_type == FieldType.MULTI_SELECT else hits[0]


def _within(shared: Shared, question: Question, answers: Mapping[str, Answer]) -> tuple[Any, int] | None:
    """Work of one kind, which lasted no longer than all of the owner's work and, if a
    first key is given, no shorter than that. Fills only what both ends agree on."""
    whole = answers.get(shared.keys[-1])
    part = answers.get(shared.keys[0]) if len(shared.keys) > 1 else None
    if whole is None or (len(shared.keys) > 1 and part is None):
        return None
    try:
        most = float(_said(whole.value) or "")
        least = float(_said(part.value) or "") if part else 0.0
    except ValueError:
        return None
    if least > most:
        return None
    ends = [_years(shared, question, str(years)) for years in (least, most)]
    return (ends[0], whole.id) if ends[0] is not None and ends[0] == ends[1] else None


def _has_degree(shared: Shared, question: Question, highest: Answer | None) -> tuple[Any, int] | None:
    said = _patterns(_EDUCATION, str(highest.value)) if highest else ()
    if highest is None or not said:
        return None
    levels: list[tuple[str, ...]] = list(_EDUCATION.values())
    wanted = next(i for i, p in enumerate(levels) if re.search(p[0], shared.degree or ""))
    enough = levels.index(said) >= wanted
    return _choose(question, (r"^yes$" if enough else r"^no$",)), highest.id


def _lives(question: Question, answers: Mapping[str, Answer]) -> tuple[Any, int] | None:
    """The owner's state or city in a list of US states, their metro areas or cities."""
    state, city = answers.get("profile.state"), answers.get("profile.city")
    if state is None or city is None or home_country(answers) != "US":
        return None
    region = normalise_question(str(state.value))
    region = _US_STATES.get(region, region)
    if region not in _US_STATES.values():
        return None
    town = normalise_question(str(city.value))
    labels = {normalise_question(o.label): o.value for o in question.options}
    for exact in (f"{town} {region}", f"{town} city {region}"):
        if exact in labels:
            return labels[exact], city.id
    parts = [label for label in labels if label.startswith(f"{region} ")]
    if not parts:
        return (labels[region], state.id) if region in labels else None
    # "Arizona" next to "Arizona - Phoenix Metro": sure only for the city that is named.
    here = [p for p in parts if town and f" {town} " in f" {p.removeprefix(region)} "]
    return (labels[here[0]], city.id) if len(here) == 1 else None


def _employed(shared: Shared, question: Question, companies: Answer | None) -> tuple[Any, int] | None:
    if companies is None or not isinstance(companies.value, (list, tuple)):
        return None
    there = derived.worked_at([str(c) for c in companies.value], shared.employer or "")
    if there is None or (there and shared.employed_now):
        return None                      # the list does not say which jobs have ended
    return _choose(question, (r"^yes$" if there else r"^no$",)), companies.id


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
    if shared.within:
        return _within(shared, question, answers)
    if shared.lives:
        return _lives(question, answers)
    if shared.every:
        all_said = [answers.get(key) for key in shared.keys]
        sure = [a for a in all_said if a is not None and _said(a.value) == "Yes"]
        return (_choose(question, (r"^yes$",)), sure[0].id) if len(sure) == len(all_said) else None
    if shared.degree:
        return _has_degree(shared, question, answers.get(shared.keys[0]))
    if shared.employer:
        return _employed(shared, question, answers.get(derived.COMPANIES))
    for key in shared.keys:
        answer = answers.get(key)
        said = _said(answer.value) if answer else None
        if answer is None or said is None:
            continue
        if shared.only and said != shared.only and answer.source != derived.PER_COMPANY:
            return None                          # true for one company: ask for each
        if shared.number:
            value = _years(shared, question, said)
            return None if value is None else (value, answer.id)
        if question.field_type in _TEXTS:
            return said, answer.id
        if key == "profile.country" or (
                key.startswith("shared.citizenship") and said != NOT_APPLICABLE):
            named = [o.value for o in question.options
                     if normalise_question(o.label) == normalise_question(said)]
            if len(named) == 1:
                return named[0], answer.id
            home = country_in(said)
            same = [o.value for o in question.options if home and country_in(o.label) == home]
            return (same[0], answer.id) if len(same) == 1 else None
        value = _choose(question, (rf"^{re.escape(normalise_question(said))}$",))
        if value is None:
            value = _choose(question, _patterns(shared.choices or {}, said))
        return None if value is None else (value, answer.id)
    return None


_PER_JOB = re.compile(r"\b(?:job|position|posting|req|requisition) (?:code|id|number)\b")


def differs_per_job(question: Question) -> bool:
    """True if the answer belongs to one posting, so that no stored one may be used."""
    return question.field_type in (*_TEXTS, FieldType.NUMBER) and bool(
        _PER_JOB.search(normalise_question(question.label)))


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
