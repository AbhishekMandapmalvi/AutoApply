"""Score stored postings again after the matching settings changed (#204).

Runs on its own thread and reads only the database: no feed is fetched.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from core import filter as job_filter
from core.events import EventBus, Worker

logger = logging.getLogger(__name__)


class Rescorer:
    def __init__(self, postings: Any, config_loader: Callable[[], Any], bus: EventBus) -> None:
        self.postings = postings
        self.config_loader = config_loader
        self.bus = bus
        self.worker = Worker("rescore", self.run)
        self._lock = threading.Lock()
        self._pending: set[int | None] = set()     # company ids; None is every company

    def request(self, company_id: int | None = None) -> None:
        """Returns at once. Requests made while a pass runs cause one more pass."""
        with self._lock:
            self._pending.add(company_id)
        self.worker.poke()

    def run(self) -> int:
        """Do what was requested. Returns how many postings got another result."""
        with self._lock:
            pending, self._pending = self._pending, set()
        config = self.config_loader()
        if config is None or not pending:
            return 0

        def score(record, company_name):
            return job_filter.score_posting(record, company_name, config)

        ids = [None] if None in pending else sorted(i for i in pending if i is not None)
        changed = sum(self.postings.rescore(score, company_id) for company_id in ids)
        if changed:
            logger.info("Scored again: %d postings changed", changed)
            self.bus.publish("postings_updated", {
                "company_id": None, "new": 0, "updated": changed, "closed": 0,
            })
        return changed
