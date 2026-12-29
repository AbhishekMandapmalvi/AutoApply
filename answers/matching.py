"""Match a form question to a stored answer (SAD 5.5). Pure: no I/O, no model.

A wrong automatic answer is worse than asking, so every doubtful case ends in
``CONFIRM`` or ``NEEDS_ANSWER``.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections.abc import Iterator, Sequence
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any

from answers.models import (
    FIELD_KEY_MAP,
    Answer,
    Category,
    FieldType,
    MatchResult,
    MatchStatus,
    Option,
    Question,
    normalise_question,
)

logger = logging.getLogger(__name__)

NEAR_THRESHOLD = 0.85     # difflib.SequenceMatcher ratio on normalised text

# Applied to normalised text (casefolded, punctuation replaced by single spaces).
_LEGAL = re.compile(
    r"\b(?:consent\w*|acknowledg\w*|agree|agrees|agreed|agreeing|agreement\w*|certify|certifies"
    r"|certifying|attest\w*|privacy|arbitrat\w*|waiv\w*|gdpr|data protection|polic(?:y|ies)"
    r"|(?<!in )terms|declar(?:e|es|ation)|signature|opt in|by (?:checking|clicking|submitting)"
    r"|i (?:confirm|understand|accept|authori[sz]e|have read)|please read"
    r"|consiento|consentimiento|acepto|privacidad|términos|certifico|declaro|autorizo)\b"
)
_ELIGIBILITY = re.compile(
    r"\b(?:authori[sz]\w*|eligib\w*|sponsor\w*|visas?|work(?:ing)? permits?|permit to work"
    r"|right to work|immigration|legally|lawfully|clearance|ts sci|citizen\w*|nationality"
    r"|permanent residen\w*|green card|h ?1 ?b|export (?:control\w*|regulation\w*|licen\w*)"
    r"|sanction\w*|itar|(?:u s|us) persons?|asylum|refugee|age|aged|date of birth|birth ?date"
    r"|(?:at least|over|under|older than) (?:1[68]|21)|(?:1[68]|21) (?:years|or older|or over)"
    r"|able to work|permitted to work|entitled to work|without restrictions?"
    r"|criminal|felony|convict\w*|background check|drug (?:test|screen)\w*"
    r"|autorizad[oa]|autorización|patrocinio|visado|permiso de trabajo|ciudadan\w*"
    r"|mayor de edad)\b"
)
# Symbols that normalise_question drops but that change what is being asked.
_SYMBOLS = frozenset("+#<>≤≥%$€£¥₹")
_PROTECTED = (Category.ELIGIBILITY, Category.LEGAL)
_TEXT_TYPES = (FieldType.TEXT, FieldType.LONG_TEXT)
_SELECT_TYPES = (FieldType.SINGLE_SELECT, FieldType.MULTI_SELECT)


def classify_category(label: str, description: str, declared: Category) -> Category:
    """Return `declared` unless it is GENERAL and the text reads as eligibility
    (work authorization, sponsorship, visa, clearance, age, citizenship, export
    control) or legal (consent, acknowledge, agree, certify, privacy, terms)."""
    if declared != Category.GENERAL:
        return declared
    # The label decides first: a description often carries boilerplate.
    for text in (label, description):
        normalised = normalise_question(text)
        if _LEGAL.search(normalised):
            return Category.LEGAL
        if _ELIGIBILITY.search(normalised):
            return Category.ELIGIBILITY
    return Category.GENERAL


def _symbols(text: str) -> list[str]:
    return sorted(c for c in unicodedata.normalize("NFKC", text) if c in _SYMBOLS)


def _text_of(value: Any) -> str | None:
    """A scalar stored value as text; None when there is nothing usable."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip() or None
    return None


def _option_value(value: Any, options: tuple[Option, ...]) -> str | None:
    """The value of the single option that equals `value`, else None."""
    text = _text_of(value)
    if text is None or not normalise_question(text):
        return None
    wanted = (normalise_question(text), _symbols(text))
    # A bare number is never compared with option values: those are internal ids.
    by_value = isinstance(value, str) and not text.isdigit()
    hits = {
        o.value for o in options
        if (normalise_question(o.label), _symbols(o.label)) == wanted
        or (by_value and (normalise_question(o.value), _symbols(o.value)) == wanted)
    }
    return hits.pop() if len(hits) == 1 else None


def _fit_number(text: str) -> int | float | None:
    try:
        number = float(text)
    except ValueError:
        logger.debug("A stored value is not a number")
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def _fit_date(text: str) -> str | None:
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        logger.debug("A stored value is not an ISO date")
        return None


def _fit(question: Question, value: Any) -> Any:
    """`value` in the shape the field takes, or None if it does not fit."""
    kind = question.field_type
    if kind == FieldType.SINGLE_SELECT:
        if isinstance(value, (list, tuple)):
            value = value[0] if len(value) == 1 else None
        return _option_value(value, question.options)
    if kind == FieldType.MULTI_SELECT:
        items = value if isinstance(value, (list, tuple)) else [value]
        chosen = [_option_value(item, question.options) for item in items]
        if not chosen or any(c is None for c in chosen):
            return None
        return list(dict.fromkeys(chosen))
    text = _text_of(value)
    if text is None:
        return None
    if kind in _TEXT_TYPES:
        return text
    if kind == FieldType.BOOLEAN:
        ticked = {"yes": True, "true": True, "no": False, "false": False}.get(text.casefold())
        # A required box cannot be submitted unticked: ask instead.
        return None if ticked is False and question.required else ticked
    if kind == FieldType.NUMBER:
        return None if isinstance(value, bool) else _fit_number(text)
    if kind == FieldType.DATE:
        return _fit_date(text)
    return None


def _scope_order(answer: Answer) -> tuple[bool, int]:
    return (answer.company is None, answer.id)


def _sure(question: Question, usable: Sequence[Answer]) -> Iterator[tuple[str, Answer]]:
    """Candidates that may fill without asking, best first."""
    key = FIELD_KEY_MAP.get(question.field_name)
    # The label alone decides: a privacy note under 'email' does not change the field.
    if key and classify_category(question.label, "", question.category) == Category.GENERAL:
        for answer in usable:
            if answer.key == key:
                yield "field_map", answer
    asked = normalise_question(question.label)
    if not asked:
        return
    for answer in usable:
        if asked in answer.rejected:
            continue
        if (normalise_question(answer.question) == asked
                and _symbols(answer.question) == _symbols(question.label)):
            yield "exact", answer
        elif asked in answer.aliases:
            yield "alias", answer


@lru_cache(maxsize=20_000)
def _similarity(asked: str, known: str) -> float:
    """The exact ratio if it reaches NEAR_THRESHOLD, else 0; the quick ratios are upper
    bounds of it."""
    pair = SequenceMatcher(None, asked, known, autojunk=False)
    if pair.real_quick_ratio() < NEAR_THRESHOLD or pair.quick_ratio() < NEAR_THRESHOLD:
        return 0.0
    return pair.ratio()


def _near(question: Question, usable: Sequence[Answer], category: Category) -> MatchResult:
    """A similar stored question: offered for confirmation, never filled."""
    asked = normalise_question(question.label)
    scored: list[tuple[float, Answer]] = []
    for answer in usable:
        if not asked or asked in answer.rejected:
            continue
        ratio = max(
            _similarity(asked, known)
            for known in (normalise_question(answer.question), *answer.aliases)
        )
        if ratio >= NEAR_THRESHOLD:
            scored.append((ratio, answer))
    if not scored:
        return MatchResult(MatchStatus.NEEDS_ANSWER, "none")
    scored.sort(key=lambda s: (-s[0], _scope_order(s[1])))

    # A stored eligibility or legal answer is protected too, however the new
    # question was classified.
    offered = [
        (ratio, a) for ratio, a in scored
        if category not in _PROTECTED
        and classify_category(a.question, "", a.category) not in _PROTECTED
    ]
    if not offered:
        return MatchResult(MatchStatus.NEEDS_ANSWER, "protected")
    for ratio, answer in offered:
        value = _fit(question, answer.value)
        if value is not None:
            return MatchResult(
                MatchStatus.CONFIRM, "near", min(ratio, 0.99), value, answer.id)
    return MatchResult(MatchStatus.NEEDS_ANSWER, "no_option")


class Matcher:
    def match(self, question: Question, answers: Sequence[Answer], *,
              company: str) -> MatchResult:
        """Pure and deterministic. Order: FIELD_KEY_MAP, then normalised question or
        accepted alias (company-specific first, then lowest id), then near (never for
        eligibility or legal -> NEEDS_ANSWER/'protected'; never a rejected pair).
        Selects: the value must equal exactly one option label or value after
        normalisation (bool -> yes/no), else NEEDS_ANSWER/'no_option'; try the next
        candidate answer first."""
        if question.field_type in (FieldType.FILE, FieldType.UNSUPPORTED):
            return MatchResult(MatchStatus.NEEDS_ANSWER, "none")

        here = normalise_question(company)
        usable = sorted(
            (a for a in answers
             if a.company is None or (here and normalise_question(a.company) == here)),
            key=_scope_order,
        )
        category = classify_category(
            question.label,
            " ".join([question.description, *(o.label for o in question.options)]),
            question.category,
        )
        # A single attestation is filled only through legal approvals.
        if category == Category.LEGAL and (
            question.field_type == FieldType.BOOLEAN
            or (question.field_type in _SELECT_TYPES and len(question.options) == 1)
        ):
            return MatchResult(MatchStatus.NEEDS_ANSWER, "protected")

        unfit = False
        for reason, answer in _sure(question, usable):
            value = _fit(question, answer.value)
            if value is not None:
                return MatchResult(MatchStatus.FILLED, reason, 1.0, value, answer.id)
            unfit = True
        if unfit:
            return MatchResult(MatchStatus.NEEDS_ANSWER, "no_option")
        return _near(question, usable, category)
