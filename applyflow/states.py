"""Application state machine (SAD section 3). The table here is authoritative."""

from __future__ import annotations

from applyflow.models import ItemState as S

TRANSITIONS: dict[S, frozenset[S]] = {
    S.PREPARED: frozenset({S.PREPARING, S.NEEDS_SIGNIN, S.DISMISSED}),
    S.PREPARING: frozenset({S.READY, S.FAILED, S.NEEDS_SIGNIN, S.PREPARED}),
    S.READY: frozenset({S.SUBMITTED, S.PREPARED, S.FAILED, S.UNKNOWN, S.DISMISSED}),
    S.SUBMITTED: frozenset({S.APPLIED, S.FAILED, S.UNKNOWN}),
    S.UNKNOWN: frozenset({S.APPLIED, S.FAILED, S.PREPARED, S.DISMISSED}),
    S.FAILED: frozenset({S.APPLIED, S.PREPARED, S.DISMISSED}),
    S.NEEDS_SIGNIN: frozenset({S.PREPARED, S.DISMISSED}),
    S.DISMISSED: frozenset({S.PREPARED}),
    S.APPLIED: frozenset(),
}


class InvalidTransition(Exception):
    code = "invalid_transition"


class EvidenceRequired(Exception):
    code = "evidence_required"


def can_transition(current: S, new: S) -> bool:
    return new in TRANSITIONS.get(current, frozenset())


def check_transition(current: S, new: S) -> None:
    """Raise InvalidTransition if the table does not allow current -> new."""
    if not can_transition(current, new):
        raise InvalidTransition(f"{current} -> {new} is not allowed")
