"""Scaffold stub (#130); implemented by #138. Contract: SAD-TASK-032."""

from __future__ import annotations

from core.request_guard import RequestGuard
from monitor.models import FeedResult, Platform


class AshbyReader:
    platform = Platform.ASHBY

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        raise NotImplementedError


def create_reader(guard: RequestGuard) -> AshbyReader:
    return AshbyReader(guard)
