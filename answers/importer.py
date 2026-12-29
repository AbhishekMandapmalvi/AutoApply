"""Scaffold stub (#130); implemented by #149. Contract: SAD-TASK-032."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from answers.models import ImportReport


class AnswersImporter:
    def __init__(self, store, config_loader: Callable[[], Any]) -> None:
        self.store = store
        self.config_loader = config_loader

    def run(self) -> ImportReport:
        """From config.profile and profile.screening_answers. Never overwrites an
        existing (key, company) or (question_norm, company). Skips any key or question
        containing 'password', 'passwd', 'secret' or 'token' (reason 'secret')."""
        raise NotImplementedError
