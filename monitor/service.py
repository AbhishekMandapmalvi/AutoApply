"""Scaffold stub (#130); implemented by #146. Contract: SAD-TASK-032."""

from __future__ import annotations

from pathlib import Path

from core.events import EventBus
from monitor.models import MonitorStatus
from monitor.poller import Poller


class MonitorService:
    def __init__(self, db_path: Path, poller: Poller, watchlist, bus: EventBus,
                 config_loader) -> None:
        self.db_path = db_path
        self.poller = poller
        self.watchlist = watchlist
        self.bus = bus
        self.config_loader = config_loader

    def start(self) -> None:            # idempotent; starts the poller thread
        raise NotImplementedError

    def stop(self, timeout: float = 10.0) -> None:
        raise NotImplementedError

    def pause(self) -> None:            # persisted as app_kv 'monitor.paused'
        raise NotImplementedError

    def resume(self) -> None:
        raise NotImplementedError

    def wake(self) -> None:             # poll whatever is due, now
        raise NotImplementedError

    def run_now(self) -> None:          # poll every company; returns at once
        raise NotImplementedError

    def status(self) -> MonitorStatus:
        raise NotImplementedError
