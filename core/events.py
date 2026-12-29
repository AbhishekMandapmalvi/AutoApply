"""In-process event bus and background workers (SAD 1.1 and 5.1).

The server is gevent without monkey patching: background threads publish here and
one gevent task (``EventBus.pump``) emits to the socket.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

Payload = dict[str, Any]

# Screens also poll, so dropping the oldest event when nothing drains is harmless.
_QUEUE_LIMIT = 1000
_PUMP_INTERVAL = 0.5


class EventBus:
    """Thread safe. Topic names are the socket event names (section 7)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handlers: dict[str, list[Callable[[Payload], None]]] = {}
        self._queue: deque[tuple[str, Payload]] = deque(maxlen=_QUEUE_LIMIT)

    def subscribe(self, topic: str, handler: Callable[[Payload], None]) -> None:
        """Handlers run on the publisher's thread and must return at once."""
        with self._lock:
            self._handlers.setdefault(topic, []).append(handler)

    def publish(self, topic: str, payload: Payload) -> None:
        with self._lock:
            self._queue.append((topic, payload))
            handlers = list(self._handlers.get(topic, ()))
        for handler in handlers:
            try:
                handler(payload)
            except Exception:
                logger.exception("Handler for %s failed", topic)

    def drain(self) -> list[tuple[str, Payload]]:
        """Take everything queued for the socket. Tests use this."""
        with self._lock:
            items = list(self._queue)
            self._queue.clear()
        return items

    def pump(self, emit: Callable[[str, Payload], None], sleep: Callable[[float], None],
             stop: threading.Event) -> None:
        """Loop: drain, emit, sleep(0.5). Run as a socketio background task."""
        while not stop.is_set():
            for topic, payload in self.drain():
                try:
                    emit(topic, payload)
                except Exception:
                    logger.exception("Could not emit %s", topic)
            sleep(_PUMP_INTERVAL)


class Worker:
    """A named daemon thread that runs `fn` when poked (pokes coalesce) and, if
    `interval` is set, at least that often. Exceptions are logged, not raised."""

    def __init__(self, name: str, fn: Callable[[], object],
                 interval: float | None = None) -> None:
        self.name = name
        self.fn = fn
        self.interval = interval
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None or self._stop.is_set():
            return
        self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
        self._thread.start()

    def poke(self) -> None:
        self._wake.set()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                logger.warning("Worker %s did not stop within %ss", self.name, timeout)

    def _loop(self) -> None:
        while True:
            self._wake.wait(self.interval)
            if self._stop.is_set():
                return
            # Cleared before the run, so a poke during it causes one more run.
            self._wake.clear()
            try:
                self.fn()
            except NotImplementedError:
                logger.debug("Worker %s: not built yet", self.name)
            except Exception:
                logger.exception("Worker %s failed", self.name)
