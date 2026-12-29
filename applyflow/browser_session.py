"""Scaffold stub (#130); implemented by #157. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from applyflow.models import Page

T = TypeVar("T")


class BrowserError(Exception):
    code = "browser_unavailable"


class BrowserClosed(BrowserError):
    """The owner closed the page or browser while it was needed."""
    code = "page_closed"


class BrowserSession:
    def __init__(self, profile_dir: Path | None = None, *, headless: bool = False) -> None:
        """No side effects. profile_dir None -> get_data_dir()/'browser_profile',
        resolved at first use. Default automation flags; no hiding."""
        self.profile_dir = profile_dir
        self.headless = headless

    def run(self, fn: Callable[[Page], T], *, timeout: float = 120.0,
            reopen: bool = True) -> T:
        """Run fn(page) on the single browser thread and wait. Starts the browser and
        page if needed; with reopen=False a closed page raises BrowserClosed.
        Exceptions from fn propagate; closed-target errors become BrowserClosed."""
        raise NotImplementedError

    def is_open(self) -> bool:
        raise NotImplementedError

    def close(self) -> None:            # idempotent, safe from any thread
        raise NotImplementedError
