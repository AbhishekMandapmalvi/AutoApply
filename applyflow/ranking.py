"""Ranks the waiting applications by how well the job fits the owner (#256).

Reads only the local database and the resume. Nothing is stored: a new resume, a changed
answer or another day counts at once. The resume's text is never logged.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from answers.coverage import known_answers
from answers.resume_file import ResumeError, ResumeFile, read_text
from applyflow.limits import when
from core.resume_fit import Fit, Owner, fit, read_skills, read_wanted
from db.connection import connect

logger = logging.getLogger(__name__)

_LEAST_SKILLS = 3                # fewer: the file is a scan or not a resume
_YEARS = {"total": "standing.years_experience", "software": "shared.years_software",
          "leading": "shared.years_leading"}


class JobRanking:
    def __init__(self, db_path: Path, resume: ResumeFile, answers,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.db_path = db_path
        self.resume = resume
        self.answers = answers
        self.now = now
        self._read: tuple[tuple, frozenset[str]] | None = None      # of the last resume

    def _skills(self) -> frozenset[str]:
        """Empty if there is no resume or its text cannot be read."""
        try:
            path = self.resume.path()
            stat = path.stat()
        except (ResumeError, OSError) as e:
            logger.debug("Jobs are not ranked: %s", type(e).__name__)
            return frozenset()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if self._read is None or self._read[0] != key:
            self._read = (key, read_skills(read_text(path)))
            logger.info("The resume names %d known skills", len(self._read[1]))
        return self._read[1]

    def owner(self) -> Owner | None:
        """None if there is no resume to compare with."""
        skills = self._skills()
        if len(skills) < _LEAST_SKILLS:
            return None
        known = known_answers(self.answers.list_all(), "")
        years = {}
        for what, key in _YEARS.items():
            try:
                if key in known:
                    years[what] = float(known[key].value)
            except (TypeError, ValueError):
                logger.debug("Years under %s are not a number", key)
        needs = (known.get("shared.requires_sponsorship.US")
                 or known.get("standing.requires_sponsorship"))
        return Owner(skills, years, None if needs is None else needs.value in (True, "Yes"))

    def fits(self) -> dict[int, Fit]:
        """{queue item id: Fit} of the prepared items. Empty without a readable resume."""
        owner = self.owner()
        if owner is None:
            return {}
        now = self.now()
        found = {}
        with connect(self.db_path) as conn:
            for row in conn.execute(
                    "SELECT q.id, p.title, p.description_text, p.published_at, p.first_seen_at"
                    " FROM application_queue q JOIN postings p ON p.id = q.posting_id"
                    " WHERE q.state = 'prepared'"):
                since = when(row["published_at"]) or when(row["first_seen_at"])
                age = max(0, (now - since).days) if since else None
                found[row["id"]] = fit(read_wanted(row["title"], row["description_text"]), owner, age)
        return found
