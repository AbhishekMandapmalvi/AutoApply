"""Scaffold stub (#130); implemented by #150. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Sequence

from answers.models import Answer, Category, MatchResult, Question

NEAR_THRESHOLD = 0.85     # difflib.SequenceMatcher ratio on normalised text


def classify_category(label: str, description: str, declared: Category) -> Category:
    """Return `declared` unless it is GENERAL and the text reads as eligibility
    (work authorization, sponsorship, visa, clearance, age, citizenship, export
    control) or legal (consent, acknowledge, agree, certify, privacy, terms)."""
    raise NotImplementedError


class Matcher:
    def match(self, question: Question, answers: Sequence[Answer], *,
              company: str) -> MatchResult:
        """Pure and deterministic. Order: FIELD_KEY_MAP, then normalised question or
        accepted alias (company-specific first, then lowest id), then near (never for
        eligibility or legal -> NEEDS_ANSWER/'protected'; never a rejected pair).
        Selects: the value must equal exactly one option label or value after
        normalisation (bool -> yes/no), else NEEDS_ANSWER/'no_option'; try the next
        candidate answer first."""
        raise NotImplementedError
