"""State table (SAD section 3): every pair, allowed and refused."""

from __future__ import annotations

from itertools import product

import pytest

from applyflow import states
from applyflow.models import ACTIVE_STATES, ItemState

# Written out again on purpose: the test must not derive its answer from the code.
ALLOWED = {
    "prepared": "preparing needs_signin dismissed",
    "preparing": "ready failed needs_signin prepared",
    "ready": "submitted prepared failed unknown dismissed",
    "submitted": "applied failed unknown",
    "unknown": "applied failed prepared dismissed",
    "failed": "applied prepared dismissed",
    "needs_signin": "prepared dismissed",
    "dismissed": "prepared",
    "applied": "",
}
PAIRS = list(product(ItemState, ItemState))


@pytest.mark.parametrize(("current", "new"), PAIRS)
def test_every_pair(current, new):
    allowed = new.value in ALLOWED[current.value].split()
    assert states.can_transition(current, new) is allowed
    if allowed:
        states.check_transition(current, new)
    else:
        with pytest.raises(states.InvalidTransition):
            states.check_transition(current, new)


def test_table_covers_every_state():
    assert set(states.TRANSITIONS) == set(ItemState)
    assert set(ALLOWED) == {s.value for s in ItemState}


def test_submit_is_reachable_only_from_ready():
    assert [s for s in ItemState
            if states.can_transition(s, ItemState.SUBMITTED)] == [ItemState.READY]
    assert ItemState.APPLIED not in ACTIVE_STATES


def test_error_codes():
    assert states.InvalidTransition.code == "invalid_transition"
    assert states.EvidenceRequired.code == "evidence_required"
