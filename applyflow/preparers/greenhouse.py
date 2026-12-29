"""Scaffold stub (#130); implemented by #158. Contract: SAD-TASK-032."""

from __future__ import annotations

from applyflow.models import Page, PrepareRequest, PrepareResult, QueueItem


class GreenhousePreparer:
    platform = "greenhouse"

    def form_urls(self, item: QueueItem) -> list[str]:
        """https://job-boards.greenhouse.io/{board_id}/jobs/{external_id}, then
        item.apply_url. Never an /embed/ URL: all Greenhouse hosts disallow it."""
        raise NotImplementedError

    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult:
        raise NotImplementedError


def create_preparer() -> GreenhousePreparer:
    return GreenhousePreparer()
