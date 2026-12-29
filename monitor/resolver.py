"""Scaffold stub (#130); implemented by #136. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Collection

from core.request_guard import RequestGuard
from monitor.models import Resolution


class InvalidTarget(ValueError):
    code = "invalid_url"


class Resolver:
    def __init__(self, guard: RequestGuard, supported: Collection[str]) -> None:
        """`supported` = platform names that have a feed reader. A detected platform
        not in it is 'not_yet_supported' (Workday: needs_sign_in=True,
        reason 'workday_from_m6'). Unknown sites: reason 'unknown_platform'."""
        self.guard = guard
        self.supported = supported

    @staticmethod
    def validate(name_or_url: str) -> str:
        """Pure, no network: trimmed input, or InvalidTarget for a non-http(s) URL,
        a private/loopback literal, or an empty or over-long value."""
        raise NotImplementedError

    def resolve(self, name_or_url: str) -> Resolution:
        """Network; never raises. A URL is parsed first; a bare name is tried as a board slug on
        Greenhouse, Ashby, Lever in that order. GuardError: status
        'not_yet_supported', reason = the error's code."""
        raise NotImplementedError
