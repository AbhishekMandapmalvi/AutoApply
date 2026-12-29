"""One-time, repeatable import of the saved profile and screening answers (SAD 5.5).

The importer only ever adds. An answer that already exists (same key, or same
question or accepted alias, for every company) is left as the owner last wrote it.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from typing import Any

from answers import matching
from answers.models import CANONICAL_KEYS, Category, ImportReport, NewAnswer, normalise_question
from db.errors import Duplicate

logger = logging.getLogger(__name__)

MAX_QUESTION = 200
MAX_ANSWER = 10_000
_SECRET_WORDS = ("password", "passwd", "passcode", "pwd", "secret", "token")

# profile attribute (also the canonical key suffix) -> question as forms ask it
_PROFILE_FIELDS = {
    "first_name": "First Name",
    "last_name": "Last Name",
    "email": "Email",
    "phone": "Phone",
    "phone_country_code": "Phone Country Code",
    "address_line1": "Address Line 1",
    "address_line2": "Address Line 2",
    "city": "City",
    "state": "State",
    "zip_code": "Zip Code",
    "country": "Country",
    "location": "Location",
    "linkedin_url": "LinkedIn Profile",
    "portfolio_url": "Portfolio URL",
}

# screening_answers name (as the settings screen saves it) -> (canonical key, question)
_SCREENING_FIELDS = {
    "work_authorization": ("standing.work_authorization", "Work Authorization"),
    "visa_sponsorship": ("standing.requires_sponsorship", "Visa Sponsorship Needed?"),
    "years_experience": ("standing.years_experience", "Years of Experience"),
    "desired_salary": ("standing.salary_expectation", "Desired Salary"),
    "willing_to_relocate": ("standing.willing_to_relocate", "Willing to Relocate?"),
    "start_date": ("standing.start_date", "Earliest Start Date"),
    "gender": ("demographic.gender", "Gender"),
    "ethnicity": ("demographic.race_ethnicity", "Ethnicity"),
    "veteran_status": ("demographic.veteran_status", "Veteran Status"),
    "disability_status": ("demographic.disability_status", "Disability Status"),
}


def _is_secret(*texts: str) -> bool:
    """True if any text names a password or other credential."""
    squeezed = (re.sub(r"[\W_]+", "", text.casefold()) for text in texts)
    return any(word in text for text in squeezed for word in _SECRET_WORDS)


def _is_empty(value: Any) -> bool:
    if isinstance(value, str):
        return not value.strip()
    return value is None or value == [] or value == {}


def _infer_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, list):
        return "multi_choice"
    return "text"


def _convert(value: Any, value_type: str) -> Any:
    """The saved value in the stored type. ValueError if it cannot be read as one."""
    if isinstance(value, str):
        value = value.strip()
        if len(value) > MAX_ANSWER:
            raise ValueError("too long")
    if value_type == "boolean":
        word = str(value).casefold()
        if word in ("yes", "true"):
            return True
        if word in ("no", "false"):
            return False
        raise ValueError("not yes or no")
    if value_type == "number":
        if isinstance(value, bool):
            raise ValueError("not a number")
        try:
            number = float(value)
        except TypeError as exc:
            raise ValueError("not a number") from exc
        if not math.isfinite(number):
            raise ValueError("not a number")
        return int(number) if number.is_integer() else number
    if value_type == "multi_choice":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError("not a list of choices")
        if sum(len(v) for v in value) > MAX_ANSWER:
            raise ValueError("too long")
        return value
    if isinstance(value, bool | dict | list):
        raise ValueError("not text")
    return str(value)


class AnswersImporter:
    def __init__(self, store, config_loader: Callable[[], Any]) -> None:
        self.store = store
        self.config_loader = config_loader

    def run(self) -> ImportReport:
        """From config.profile and profile.screening_answers. Never overwrites an
        existing (key, company) or (question_norm, company). Skips any key or question
        containing 'password', 'passwd', 'secret' or 'token' (reason 'secret').

        Other skip reasons: 'exists', 'empty', 'invalid'.
        """
        config = self.config_loader()
        if config is None:
            logger.info("Answer import: no saved configuration")
            return ImportReport(imported=(), skipped=())

        keys: set[str] = set()
        questions: set[str] = set()
        for answer in self.store.list_all():
            if answer.company is None:
                if answer.key:
                    keys.add(answer.key)
                questions.add(normalise_question(answer.question))
                questions.update(answer.aliases)

        imported: list[str] = []
        skipped: list[tuple[str, str]] = []
        for name, key, question, value in self._candidates(config.profile):
            reason = self._add(name, key, question, value, keys, questions)
            if reason is None:
                imported.append(question)
            else:
                skipped.append((question, reason))

        logger.info("Answer import: %d imported, %d skipped", len(imported), len(skipped))
        return ImportReport(imported=tuple(imported), skipped=tuple(skipped))

    @staticmethod
    def _candidates(profile: Any) -> list[tuple[str, str | None, str, Any]]:
        """(source name, canonical key, question, raw value); keyed entries first so
        that a free-form duplicate never takes the place of a canonical answer."""
        found: list[tuple[str, str | None, str, Any]] = [
            (name, f"profile.{name}", question, getattr(profile, name))
            for name, question in _PROFILE_FIELDS.items()
        ]
        custom: list[tuple[str, str | None, str, Any]] = []
        for raw_name, value in profile.screening_answers.items():
            name = str(raw_name)
            known = _SCREENING_FIELDS.get(normalise_question(name).replace(" ", "_"))
            if known:
                found.append((name, known[0], known[1], value))
            else:
                question = " ".join(name.replace("_", " ").split())
                custom.append((name, None, question[:MAX_QUESTION], value))
        return found + custom

    def _add(self, name: str, key: str | None, question: str, value: Any,
             keys: set[str], questions: set[str]) -> str | None:
        """Add one answer. Returns None when added, else the skip reason."""
        if _is_secret(name, question):
            return "secret"
        if _is_empty(value):
            return "empty"
        norm = normalise_question(question)
        if not norm:
            return "invalid"
        if key in keys or norm in questions:
            return "exists"
        try:
            if key:
                kind, value_type, category_name = CANONICAL_KEYS[key]
                category = Category(category_name)
            else:
                kind, value_type = "standing", _infer_type(value)
                category = matching.classify_category(question, "", Category.GENERAL)
            self.store.add(NewAnswer(
                kind=kind, question=question, value=_convert(value, value_type),
                value_type=value_type, category=category, key=key, source="import",
            ))
        except Duplicate:
            logger.debug("Answer import: an entry appeared while importing")
            return "exists"
        except ValueError:
            # The message may quote the value, so only the fact is logged.
            logger.warning("Answer import: one saved answer has an unusable value")
            return "invalid"
        if key:
            keys.add(key)
        questions.add(norm)
        return None
