"""Scaffold stub (#130); implemented by #156. Contract: SAD-TASK-032."""

from __future__ import annotations

from applyflow.models import ItemState

TRANSITIONS: dict[ItemState, frozenset[ItemState]] = {}   # fill from section 3


class InvalidTransition(Exception):
    code = "invalid_transition"


class EvidenceRequired(Exception):
    code = "evidence_required"


def can_transition(current: ItemState, new: ItemState) -> bool:
    raise NotImplementedError
def check_transition(current: ItemState, new: ItemState) -> None:
    raise NotImplementedError
