"""Scaffold stub (#130); implemented by #155. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

ALLOWED_SUFFIXES = (".pdf", ".docx")
MAX_BYTES = 5 * 1024 * 1024


class ResumeError(Exception):
    code = "resume_invalid"


class ResumeNotSet(ResumeError):
    code = "resume_not_set"


class ResumeFile:
    def __init__(self, config_loader: Callable[[], Any]) -> None:
        self.config_loader = config_loader

    def path(self) -> Path:
        """config.profile.fallback_resume_path, validated. ResumeNotSet, ResumeError."""
        raise NotImplementedError

    def available(self) -> bool:
        raise NotImplementedError
