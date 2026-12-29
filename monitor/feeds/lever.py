"""Scaffold stub (#130); implemented by #139. Contract: SAD-TASK-032."""

from __future__ import annotations

from core.request_guard import RequestGuard
from monitor.models import FeedResult, Platform


class LeverReader:
    platform = Platform.LEVER

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        raise NotImplementedError


def create_reader(guard: RequestGuard) -> LeverReader:
    return LeverReader(guard)
