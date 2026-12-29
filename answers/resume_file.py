"""The single resume file the core flow attaches to every application (SAD-TASK-032).

It is the default resume the owner uploaded (``POST /api/config/default-resume``).
No model calls; the resume builder is not involved.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.i18n import t

logger = logging.getLogger(__name__)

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
        config = self.config_loader()
        configured = config.profile.fallback_resume_path if config else None
        if not configured:
            raise ResumeNotSet(t(f"common.errors.{ResumeNotSet.code}"))

        path = Path(configured)
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            raise self._invalid("type not allowed")
        try:
            if not path.is_file():
                raise self._invalid("file missing")
            size = path.stat().st_size
        except OSError as e:
            raise self._invalid(f"file unreadable ({type(e).__name__})") from e
        if size == 0:
            raise self._invalid("file empty")
        if size > MAX_BYTES:
            raise self._invalid("file too large")
        return path

    def available(self) -> bool:
        """True when path() would succeed."""
        try:
            self.path()
        except ResumeError as e:
            logger.debug("No usable resume: %s", e.code)
            return False
        return True

    @staticmethod
    def _invalid(reason: str) -> ResumeError:
        logger.warning("Default resume cannot be used: %s", reason)
        return ResumeError(t(f"common.errors.{ResumeError.code}"))
