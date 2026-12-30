"""Scaffold stub (#130); implemented by #191. Contract: SAD-TASK-032."""

from __future__ import annotations

from applyflow.models import GateDecision, GateInput


class Gate:
    """Scaffold and M3 behaviour: never allow. #191 implements the four conditions."""

    def evaluate(self, data: GateInput) -> GateDecision:
        return GateDecision(allowed=False)


def create_gate() -> Gate:
    return Gate()
