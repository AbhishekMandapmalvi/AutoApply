"""Lifecycle and control of the poller thread (SAD 5.3, #146).

The poller runs on a native thread; this class only sets flags on it. The paused
flag lives in the database, so it survives a restart.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from core.events import EventBus
from db.connection import connect
from monitor.models import Company, MonitorStatus
from monitor.poller import Poller

logger = logging.getLogger(__name__)

PAUSED_KEY = "monitor.paused"
_DEFAULT_POLLS_PER_DAY = 4


class _WakeEvent(threading.Event):
    """The poller has no end-of-round signal, but it clears this before each round
    and waits on it afterwards: the first wait after a clear calls `after_round`.
    It waits in short slices, so later waits of the same pause call nothing."""

    def __init__(self, after_round: Callable[[], None]) -> None:
        super().__init__()
        self._after_round = after_round
        self._round_open = True

    def clear(self) -> None:
        self._round_open = True
        super().clear()

    def wait(self, timeout: float | None = None) -> bool:
        if self._round_open:
            self._round_open = False
            self._after_round()
        return super().wait(timeout)


class MonitorService:
    def __init__(self, db_path: Path, poller: Poller, watchlist, bus: EventBus,
                 config_loader) -> None:
        self.db_path = db_path
        self.poller = poller
        self.watchlist = watchlist
        self.bus = bus
        self.config_loader = config_loader
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._force = threading.Event()
        self._wake = _WakeEvent(self._announce_round)
        self._last_polls: tuple = ()

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop.is_set()

    def start(self) -> None:
        """Start the poller thread. Does nothing while one is still alive."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            # Fresh events, so a restart cannot revive flags of an earlier thread.
            self._stop = threading.Event()
            self._paused = threading.Event()
            self._force = threading.Event()
            self._wake = _WakeEvent(self._announce_round)
            if self._stored_paused():
                self._paused.set()
            self._last_polls = self._poll_times()
            self._thread = threading.Thread(
                target=self._run, args=(self._stop, self._paused, self._wake, self._force),
                name="monitor", daemon=True,
            )
            self._thread.start()
            logger.info("Monitor started (paused: %s)", self._paused.is_set())
        self._publish()

    def stop(self, timeout: float = 10.0) -> None:
        """Ask the poller to end and wait up to `timeout` seconds. Idempotent."""
        with self._lock:
            thread = self._thread
            if thread is None or self._stop.is_set():
                return
            self._stop.set()
            self._wake.set()
        thread.join(timeout)
        if thread.is_alive():
            logger.warning("Monitor did not stop within %ss", timeout)
        else:
            logger.info("Monitor stopped")
        self._publish()

    def pause(self) -> None:
        self._set_paused(True)

    def resume(self) -> None:
        self._set_paused(False)

    def wake(self) -> None:
        """Poll whatever is due, now."""
        self._wake.set()

    def run_now(self) -> None:
        """Poll every company; returns at once. Ignored while paused."""
        with self._lock:
            if self._stored_paused():
                logger.info("Run now ignored: monitoring is paused")
                return
            self._force.set()
            self._wake.set()

    def status(self) -> MonitorStatus:
        companies = self.watchlist.list_all()
        paused = self._stored_paused()
        return MonitorStatus(
            running=self.running,
            paused=paused,
            polls_per_day=self._polls_per_day(),
            companies=tuple(
                {
                    "company_id": company.id,
                    "name": company.name,
                    "last_polled_at": company.last_polled_at,
                    "last_poll_ok": company.last_poll_ok,
                    "last_error_code": company.last_error_code,
                    "next_poll_at": None if paused else self._next_poll(company),
                }
                for company in companies
                if company.status == "supported"
            ),
        )

    # -- internals ---------------------------------------------------------

    def _run(self, stop: threading.Event, paused: threading.Event,
             wake: threading.Event, force: threading.Event) -> None:
        try:
            self.poller.run_forever(stop, paused, wake, force)
        except NotImplementedError:
            logger.debug("Poller not built yet")
        except Exception:
            logger.exception("Poller stopped unexpectedly")
            self.bus.publish("monitor_status", {"running": False, "paused": paused.is_set()})

    def _set_paused(self, paused: bool) -> None:
        with self._lock:
            with connect(self.db_path) as conn:
                conn.execute(
                    "INSERT INTO app_kv (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (PAUSED_KEY, "1" if paused else "0"),
                )
            if paused:
                self._paused.set()
            else:
                self._paused.clear()
            self._wake.set()
        logger.info("Monitoring %s", "paused" if paused else "resumed")
        self._publish()

    def _stored_paused(self) -> bool:
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT value FROM app_kv WHERE key = ?", (PAUSED_KEY,)
            ).fetchone()
        return row is not None and row["value"] == "1"

    def _publish(self) -> None:
        self.bus.publish(
            "monitor_status", {"running": self.running, "paused": self._stored_paused()}
        )

    def _poll_times(self) -> tuple:
        try:
            return tuple((c.id, c.last_polled_at) for c in self.watchlist.list_all())
        except Exception as e:
            logger.debug("Could not read poll times: %s", e)
            return ()

    def _announce_round(self) -> None:
        """Publish if any company was polled since the last announcement."""
        polls = self._poll_times()
        if polls == self._last_polls:
            return
        self._last_polls = polls
        try:
            self._publish()
        except Exception as e:  # must never end the poller thread
            logger.warning("Could not announce a poll round: %s", e)

    def _polls_per_day(self) -> int:
        try:
            config = self.config_loader()
        except Exception as e:
            logger.warning("Could not read the configuration: %s", e)
            return _DEFAULT_POLLS_PER_DAY
        return config.monitor.polls_per_day if config else _DEFAULT_POLLS_PER_DAY

    def _next_poll(self, company: Company) -> str | None:
        if not company.enabled:
            return None
        try:
            due = self.poller.next_poll_at(company)
        except Exception as e:
            logger.warning("Could not work out the next poll of company %s: %s", company.id, e)
            return None
        return due.strftime("%Y-%m-%dT%H:%M:%SZ")
