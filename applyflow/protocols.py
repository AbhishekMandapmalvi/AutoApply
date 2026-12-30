"""Interfaces for form preparers and the submit gate (SAD 5.6)."""

from __future__ import annotations

from typing import Protocol

from applyflow.models import (
    GateDecision,
    GateInput,
    Page,
    PrepareRequest,
    PrepareResult,
    QueueItem,
)


class FormPreparer(Protocol):
    platform: str

    def form_urls(self, item: QueueItem) -> list[str]:
        """Candidates, best first. The queue uses the first one the guard allows."""
        ...

    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult:
        """goto(request.url), fill, stop. Runs on the browser thread. Never clicks
        Submit, never signs in, never touches a human check. No network besides
        what the page itself does."""
        ...


class SubmitGate(Protocol):
    def evaluate(self, data: GateInput) -> GateDecision: ...
