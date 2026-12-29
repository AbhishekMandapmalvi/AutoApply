"""Answers that follow from a few facts about the owner (#229).

The owner states the facts once (``CORE``). ``derive`` adds the answers that follow from them for
sure; everything else is still asked. The owner's own answer always goes before a derived one.
Pure: no I/O, no model.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from answers.countries import COUNTRIES
from answers.models import Answer, Category, normalise_question
from core.job_facets import country_in

# Answer.source of what is not stored. PER_COMPANY: true for the company asked about, whatever
# the answer, so also a "Yes" may be used.
DERIVED = "derived"
PER_COMPANY = "derived_for_company"

CITIZENSHIP = "core.citizenship"
US_STATUS = "core.us_status"
COMPANIES = "core.companies"
AVAILABLE = "core.available"
AGREED = "core.agreed"
EXCEPTIONS = "core.exceptions"
# Permission and sponsorship together, for forms that ask both in one question.
UNRESTRICTED, SPONSOR_LATER, SPONSOR_NOW = "unrestricted", "sponsor later", "sponsor now"
WORKED_BEFORE = "shared.worked_before"
NONE_OF_THESE = "None of these"

_PERMANENT = ("U.S. citizen", "Permanent resident (green card)", "Refugee or asylee")
_SPONSORED = ("H-1B", "F-1 OPT", "F-1 STEM OPT", "F-1 CPT", "L-1", "O-1", "TN", "E-3")
_OPEN_PERMIT = "Other work permit (EAD)"          # sponsorship depends on the kind
_NO_PERMIT = "No permission to work in the U.S."
US_STATUSES = (*_PERMANENT, *_SPONSORED, _OPEN_PERMIT, _NO_PERMIT)
# Statuses whose holder needs that same kind again; an F-1 holder moves to another one.
_SAME_KIND = ("H-1B", "L-1", "O-1", "TN", "E-3")

AVAILABILITY = ("Immediately", "2 weeks", "1 month", "2 months", "3 months")

# What a tick means: (key, value if ticked, value if not). None: still asked.
_AGREED: dict[str, tuple[str, Any, Any]] = {
    "I am at least 18 years old": ("shared.over_18", "Yes", None),
    "I can work from a job's office on the days it asks for, wherever it is":
        ("shared.works_from_office", "Yes", "No"),
    "I am willing to relocate": ("standing.willing_to_relocate", True, False),
    "I accept the salary range listed in the job posting": ("shared.salary_range", "Yes", "No"),
    "Employers may contact my current employer": ("shared.contact_employer", "Yes", "No"),
}
_EXCEPTIONS: dict[str, tuple[str, Any, Any]] = {
    "I have relatives, a partner or close friends at a company I apply to, or at its suppliers "
    "or partners": ("shared.relatives", "Yes", "No"),
    "I have another job, a side business, an advisory or board role, or a stake in a supplier or "
    "competitor": ("shared.outside_work", "Yes", "No"),
    "I am subject to a non-compete or non-solicit restriction":
        ("shared.restrictive_agreement", "Yes", "No"),
    "I work or have worked for a U.S. government body, as employee or contractor":
        ("shared.us_government_work", "Yes", "No"),
    "I have led or managed software engineers": ("shared.managed_engineers", None, "No"),
    "I need relocation help from the employer": ("shared.relocation_help", "Yes", "No"),
    "I am serving a notice period now": ("shared.serving_notice", "Yes", "No"),
}
AGREED_OPTIONS = (*_AGREED, NONE_OF_THESE)
EXCEPTION_OPTIONS = (*_EXCEPTIONS, NONE_OF_THESE)

_SANCTIONED = {"Belarus", "Cuba", "Iran", "North Korea", "Russia", "Syria"}
_UNCLEAR = {"Ukraine"}                            # only some regions are meant
_LEGAL_FORM = re.compile(r"\b(?:inc|incorporated|llc|llp|ltd|limited|corp|corporation|co|company|plc"
                         r"|gmbh|pvt|private|the)\b")
_ALIASES = {"pricewaterhousecoopers": "pwc", "ernst young": "ey", "ernst and young": "ey",
            "amazon web services": "amazon", "aws": "amazon", "facebook": "meta"}


def _name(company: str) -> str:
    name = " ".join(_LEGAL_FORM.sub(" ", normalise_question(company)).split())
    return _ALIASES.get(name, name)


def worked_at(companies: Iterable[str], company: str) -> bool | None:
    """Whether `company` is on the owner's list; None if a similar name makes it unsure."""
    asked = _name(company)
    if not asked:
        return None
    names = [n for n in map(_name, companies) if n and n != "none"]
    if asked in names:
        return True
    if any(f" {asked} " in f" {n} " or f" {n} " in f" {asked} " for n in names):
        return None
    return False


def _combined_right(status: str) -> str | None:
    if status in _PERMANENT:
        return UNRESTRICTED
    if status.startswith("F-1"):
        return SPONSOR_LATER
    return SPONSOR_NOW if status in _SAME_KIND or status == _NO_PERMIT else None


def _items(answer: Answer | None) -> list[str]:
    if answer is None:
        return []
    values = answer.value if isinstance(answer.value, (list, tuple)) else [answer.value]
    return [str(v).strip() for v in values if str(v).strip()]


def derive(found: Mapping[str, Answer], company: str = "") -> dict[str, Answer]:
    """Only what follows from the core facts in `found`; `company` is the one applied to."""
    new: dict[str, Answer] = {}

    def add(key: str, value: Any, fact: Answer, category: Category = Category.GENERAL,
            source: str = DERIVED) -> None:
        if value is not None:
            kind = "boolean" if isinstance(value, bool) else "choice"
            new.setdefault(key, replace(
                fact, key=key, question=key, value=value, value_type=kind, category=category,
                source=source, company=None, aliases=(), rejected=()))

    status = found.get(US_STATUS)
    citizen = found.get(CITIZENSHIP)
    legal = Category.ELIGIBILITY
    if status and status.value in US_STATUSES:
        held = status.value
        permanent = held in _PERMANENT
        add("shared.us_person", "Yes" if permanent else "No", status, legal)
        add("shared.work_authorization.US", "No" if held == _NO_PERMIT else "Yes", status, legal)
        if held != _OPEN_PERMIT:
            add("shared.requires_sponsorship.US", "No" if permanent else "Yes", status, legal)
        if held in _SAME_KIND:
            add("shared.visa_kind", held, status, legal)
    if citizen:
        nations = _items(citizen)
        for code, name in COUNTRIES.items():
            if name in nations:
                add(f"shared.work_authorization.{code}", "Yes", citizen, legal)
                add(f"shared.requires_sponsorship.{code}", "No", citizen, legal)
        if "United States" in nations:
            add("shared.us_person", "Yes", citizen, legal)
        home = found.get("profile.country")
        lives = country_in(str(home.value)) if home else None
        if nations and lives and not (set(nations) | {COUNTRIES.get(lives, "")}) & (
                _SANCTIONED | _UNCLEAR):
            add("shared.sanctioned_country", "No", citizen, legal)
        elif set(nations) & _SANCTIONED:
            add("shared.sanctioned_country", "Yes", citizen, legal)
        person = found.get("shared.us_person") or new.get("shared.us_person")
        if len(nations) == 1:
            add("shared.citizenship", nations[0], citizen, legal)
            if person and str(person.value) == "No":
                add("shared.citizenship_unless_us_person", nations[0], citizen, legal)
        if person and str(person.value) == "Yes":
            add("shared.citizenship_unless_us_person", "N/A", citizen, legal)

    # The owner's own answers go first here too: add nothing that disagrees with them.
    def add_right(code: str, right: str | None, fact: Answer) -> None:
        for name, expected in (("work_authorization", None),
                               ("requires_sponsorship", right != UNRESTRICTED)):
            own = found.get(f"shared.{name}.{code}")
            said = own.value in (True, "Yes") if own else None
            if said is not None and expected is not None and said != expected:
                return
            if said is False and expected is None:
                return
        add(f"shared.right_to_work.{code}", right, fact, legal)

    if status and status.value in US_STATUSES:
        add_right("US", _combined_right(status.value), status)
    if citizen:
        for code, name in COUNTRIES.items():
            if name in _items(citizen):
                add_right(code, UNRESTRICTED, citizen)
    home_answer = found.get("profile.country")
    if home_answer and (lives_in := country_in(str(home_answer.value))):
        key = f"shared.work_authorization.{lives_in}"
        if permitted := found.get(key) or new.get(key):
            add("shared.work_authorization.home", permitted.value, permitted, legal)

    companies = found.get(COMPANIES)
    if companies:
        listed = _items(companies)
        if listed and _name(listed[0]) != "none":
            add("shared.current_company", listed[0], companies)
        here = worked_at(listed, company) if company else None
        if here is not None:
            add(WORKED_BEFORE, "Yes" if here else "No", companies, source=PER_COMPANY)

    if (when := found.get(AVAILABLE)) and when.value in AVAILABILITY:
        now = when.value == AVAILABILITY[0]
        add("shared.notice_period", "None" if now else when.value, when)
        add("standing.start_date", when.value if now else f"{when.value} after an offer", when)

    for fact_key, meanings in ((AGREED, _AGREED), (EXCEPTIONS, _EXCEPTIONS)):
        if ticked := _items(fact := found.get(fact_key)):
            assert fact is not None
            for text, (key, yes, no) in meanings.items():
                add(key, yes if text in ticked else no, fact,
                    legal if key == "shared.over_18" else Category.GENERAL)
    if exceptions := found.get(EXCEPTIONS):
        if "I have led or managed software engineers" not in _items(exceptions):
            add("shared.years_leading", 0, exceptions)

    if place := found.get("profile.location"):
        add("shared.work_location", place.value, place)
    return new
