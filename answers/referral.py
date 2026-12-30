"""What a form asks about a referral, answered only for a person who agreed (#256).

Used for the one job the person was asked about; nothing here is ever stored as an answer.
"""

from __future__ import annotations

import re

from answers.models import FieldType, MatchResult, MatchStatus, Question, normalise_question

_TEXTS = (FieldType.TEXT, FieldType.LONG_TEXT)
_SELECTS = (FieldType.SINGLE_SELECT, FieldType.MULTI_SELECT)
_WHO = re.compile(
    r"^who referred you\b|\bname of (?:the |your )?(?:person|employee|referrer|referral)\b.*|"
    r"\b(?:referrer|referral|referring employee) s?\s?(?:full )?name\b|"
    r"\b(?:employee|person) who referred you\b|^referred by$|^if (?:you were )?referred\b.*\b(?:who|name)\b")
_REFERRED = re.compile(r"^(?:were|have|are) you (?:been |being )?referred\b|^did (?:an?|any)\b.*\brefer you\b")
_HEARD = re.compile(r"^(?:how|where) (?:did|have) you (?:first )?(?:hear|heard|learn|learned|find out) about\b")
# Another thing than a name, or another time or kind of referral.
_OTHER = re.compile(r"\b(?:email|e mail|phone|id|number|linkedin|title|department|agency|recruiter|before|"
                    r"previous(?:ly)?|past|government|official|relationship|preferred)\b")
_EMPLOYEE = re.compile(r"^(?:(?:current )?employee |friend |personal )*referral$|\bemployee$|^referred by\b.*\bemployee\b")
_NOT_EMPLOYEE = re.compile(r"\b(?:former|ex|faculty|advisor|not|non)\b")


def asks_who(question: Question) -> bool:
    """The question wants to know who referred the owner: true for one job only."""
    return question.field_type in _TEXTS and bool(_WHO.search(normalise_question(question.label)))


def answer(question: Question, name: str) -> MatchResult | None:
    """None: this question is not about the referral, or it is unsure how to say it."""
    label = normalise_question(question.label)
    value: object = None
    if _OTHER.search(label):
        return None
    if asks_who(question):
        value = name
    elif _HEARD.search(label):
        if question.field_type in _TEXTS:
            value = f"Referred by {name}"
        elif question.field_type in _SELECTS:
            value = _one(question, lambda o: _EMPLOYEE.search(o) and not _NOT_EMPLOYEE.search(o))
    elif _REFERRED.search(label) and question.field_type == FieldType.SINGLE_SELECT:
        value = _one(question, lambda o: o == "yes")
    if value is None:
        return None
    if question.field_type == FieldType.MULTI_SELECT:
        value = [value]
    return MatchResult(MatchStatus.FILLED, "referral", 1.0, value)


def _one(question: Question, wanted) -> str | None:
    """The only option that fits."""
    found = [o.value for o in question.options if wanted(normalise_question(o.label))]
    return found[0] if len(found) == 1 else None
