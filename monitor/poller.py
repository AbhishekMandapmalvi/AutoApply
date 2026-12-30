"""Poll watched companies on a schedule (SAD 5.3, FR-032-020).

Requests are made by the feed readers through the request guard, which paces each host.
This module only decides when to poll and what to record.
"""

from __future__ import annotations

import logging
import random
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from config.settings import MonitorConfig
from core.clock import Clock
from core.events import EventBus
from core.request_guard import DisallowedByRules, GuardError
from monitor.models import Company, FeedError, PollCounts, PollResult
from monitor.protocols import FeedReader, Scorer

logger = logging.getLogger(__name__)

# Waits are cut into short slices and re-checked against the wall clock: the monotonic
# clock behind Event.wait may not advance while the computer sleeps, and a stop request
# must be seen even if nobody sets `wake`.
_SLICE_SECONDS = 1.0
# Longest wait between looks at the watchlist, so that a missed wake is not fatal.
_MAX_WAIT_SECONDS = 300.0
# Shortest wait between rounds, so that a company that stays due cannot spin the thread.
_MIN_WAIT_SECONDS = 1.0
# A last poll further in the future than this means the wall clock was set back.
_CLOCK_SKEW = timedelta(seconds=60)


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
        self.rng = rng or random.Random()
        self._lock = threading.Lock()
        # company id -> (last poll, jitter in -1..1): one draw per poll, so that a
        # company's due time does not move each time it is asked for.
        self._jitter: dict[int, tuple[datetime, float]] = {}
        # Polls the store failed to record, so they are not repeated at once.
        self._unrecorded: dict[int, datetime] = {}
        self._stop: threading.Event | None = None
        self._paused: threading.Event | None = None

    def next_poll_at(self, company: Company) -> datetime:
        """last_polled_at + 24h/polls_per_day +/- jitter; now if never polled."""
        now = self.clock.now()
        last = self._last_poll(company)
        if last is None or last - now > _CLOCK_SKEW:
            return now
        config = self._config()
        interval = 86400.0 / config.polls_per_day
        spread = min(config.jitter_minutes * 60.0, interval / 2)
        with self._lock:
            drawn = self._jitter.get(company.id)
            if drawn is None or drawn[0] != last:
                drawn = (last, self.rng.uniform(-1.0, 1.0))
                self._jitter[company.id] = drawn
        return last + timedelta(seconds=interval + drawn[1] * spread)

    def poll_company(self, company: Company) -> PollResult:
        """Fetch, score, apply, record. Never raises. DisallowedByRules sets the
        company to not_monitored_rules. Publishes postings_updated on change."""
        at = self.clock.now()
        stamp = at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        counts = PollCounts()
        error_code: str | None = None
        etag: str | None = None
        last_modified: str | None = None
        disallowed = False
        try:
            reader = self.readers.get(str(company.platform))
            if reader is None or not company.board_id:
                raise FeedError(f"no feed reader for platform {company.platform}")
            result = reader.fetch(company.board_id, etag=company.etag,
                                  last_modified=company.last_modified)
            scores = {r.posting_id: self.scorer(r, company.name) for r in result.postings}
            counts = self.postings.apply_poll(company.id, result, scores, stamp)
            etag, last_modified = result.etag, result.last_modified
            if result.not_modified:
                # A 304 may omit the validators; keep the ones that produced it.
                etag = etag or company.etag
                last_modified = last_modified or company.last_modified
        except (GuardError, FeedError) as e:
            error_code = e.code
            disallowed = isinstance(e, DisallowedByRules)
            logger.warning("Poll of company %d failed: %s", company.id, e)
        except Exception:
            error_code = "internal_error"
            logger.exception("Poll of company %d failed", company.id)

        ok = error_code is None
        try:
            self.watchlist.record_poll(company.id, ok=ok, at=stamp, error_code=error_code,
                                       etag=etag, last_modified=last_modified)
            self._unrecorded.pop(company.id, None)
        except Exception:
            self._unrecorded[company.id] = at
            logger.exception("Could not record the poll of company %d", company.id)

        if disallowed:
            self._stop_monitoring(company, error_code)
        if counts.new or counts.updated or counts.closed:
            self.bus.publish("postings_updated", {
                "company_id": company.id, "new": counts.new,
                "updated": counts.updated, "closed": counts.closed,
            })
        logger.info(
            "Poll company_id=%d company=%r result=%s new=%d updated=%d closed=%d seen=%d",
            company.id, company.name, error_code or "ok",
            counts.new, counts.updated, counts.closed, counts.seen,
        )
        return PollResult(company_id=company.id, ok=ok, counts=counts,
                          error_code=error_code)

    def run_once(self, *, force: bool = False) -> list[PollResult]:
        """Poll every enabled, supported company that is due (all if force)."""
        results: list[PollResult] = []
        for company in self._watched():
            if self._interrupted():
                break
            if force or self.next_poll_at(company) <= self.clock.now():
                results.append(self.poll_company(company))
        return results

    def run_forever(self, stop: threading.Event, paused: threading.Event,
                    wake: threading.Event, force: threading.Event) -> None:
        """Until stop: unless paused, run_once(force=force was set); then wait on
        wake until the next company is due."""
        self._stop, self._paused = stop, paused
        try:
            while not stop.is_set():
                # Cleared before the round, so a wake during it causes one more round.
                wake.clear()
                delay = _MAX_WAIT_SECONDS
                if not paused.is_set():
                    forced = force.is_set()
                    force.clear()
                    try:
                        self.run_once(force=forced)
                        delay = self._seconds_until_due()
                    except Exception:
                        logger.exception("Poll round failed")
                self._wait(delay, stop, paused, wake, force)
        finally:
            self._stop = self._paused = None

    def _wait(self, seconds: float, stop: threading.Event, paused: threading.Event,
              wake: threading.Event, force: threading.Event) -> None:
        """Return after `seconds` by either clock, or earlier on wake, stop, a forced
        run, or a change of the paused flag."""
        was_paused = paused.is_set()
        started = self.clock.monotonic()
        deadline = self.clock.now() + timedelta(seconds=seconds)
        while not stop.is_set() and paused.is_set() == was_paused:
            if force.is_set() and not was_paused:
                return
            left = min((deadline - self.clock.now()).total_seconds(),
                       seconds - (self.clock.monotonic() - started))
            if left <= 0 or wake.wait(min(left, _SLICE_SECONDS)):
                return

    def _seconds_until_due(self) -> float:
        now = self.clock.now()
        waits = [(self.next_poll_at(c) - now).total_seconds() for c in self._watched()]
        return max(_MIN_WAIT_SECONDS, min([_MAX_WAIT_SECONDS, *waits]))

    def _watched(self) -> list[Company]:
        return [c for c in self.watchlist.list_all()
                if c.enabled and c.status == "supported"]

    def _interrupted(self) -> bool:
        return any(e is not None and e.is_set() for e in (self._stop, self._paused))

    def _stop_monitoring(self, company: Company, reason_code: str | None) -> None:
        status = "not_monitored_rules"
        try:
            self.watchlist.set_status(company.id, status, reason_code)
        except Exception:
            logger.exception("Could not set the status of company %d", company.id)
            return
        self.bus.publish("watchlist_updated", {"company_id": company.id, "status": status})

    def _last_poll(self, company: Company) -> datetime | None:
        times = []
        if company.last_polled_at:
            try:
                parsed = datetime.fromisoformat(company.last_polled_at)
                times.append(parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC))
            except ValueError:
                logger.warning("Company %d has an unreadable last poll time", company.id)
        if company.id in self._unrecorded:
            times.append(self._unrecorded[company.id])
        return max(times, default=None)

    def _config(self) -> MonitorConfig:
        try:
            config = self.config_loader()
        except Exception:
            logger.exception("Could not load the configuration; using monitor defaults")
            config = None
        return config.monitor if config is not None else MonitorConfig()
