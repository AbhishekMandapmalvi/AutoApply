"""Scaffold stub (#130); implemented by #141. Contract: SAD-TASK-032."""

from __future__ import annotations

import random
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from core.clock import Clock
from core.events import EventBus
from monitor.models import Company, PollResult
from monitor.protocols import FeedReader, Scorer


class Poller:
    def __init__(
        self,
        watchlist: Any,                       # db.watchlist_store.WatchlistStore
        postings: Any,                        # db.postings_store.PostingsStore
        readers: Mapping[str, FeedReader],
        scorer: Scorer,
        bus: EventBus,
        clock: Clock,
        config_loader: Callable[[], Any],     # config.settings.load_config; may give None
        rng: random.Random | None = None,
    ) -> None:
        self.watchlist = watchlist
        self.postings = postings
        self.readers = readers
        self.scorer = scorer
        self.bus = bus
        self.clock = clock
        self.config_loader = config_loader
        self.rng = rng

    def next_poll_at(self, company: Company) -> datetime:
        """last_polled_at + 24h/polls_per_day +/- jitter; now if never polled."""
        raise NotImplementedError

    def poll_company(self, company: Company) -> PollResult:
        """Fetch, score, apply, record. Never raises. DisallowedByRules sets the
        company to not_monitored_rules. Publishes postings_updated on change."""
        raise NotImplementedError

    def run_once(self, *, force: bool = False) -> list[PollResult]:
        """Poll every enabled, supported company that is due (all if force)."""
        raise NotImplementedError

    def run_forever(self, stop: threading.Event, paused: threading.Event,
                    wake: threading.Event, force: threading.Event) -> None:
        """Until stop: unless paused, run_once(force=force was set); then wait on
        wake until the next company is due."""
        raise NotImplementedError
