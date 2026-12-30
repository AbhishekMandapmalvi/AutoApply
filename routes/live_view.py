"""Live view of the application form over the authenticated live connection (#252).

`live_watch` {w, h}   the Apply page shows the picture; repeated as a sign of life
`live_leave`          it no longer does
`live_seen` seq       the picture has arrived, the next one may be sent
`live_input` [event]  the owner's mouse and keyboard, see applyflow/live_view.py
-> `live_frame`       {seq, image, width, height, links, file_asked, window}

The connection itself is refused without the token (routes/lifecycle.py).
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict
from typing import Any, cast

from flask import request

from applyflow.live_view import clean_events

logger = logging.getLogger(__name__)

_STEP = 0.02
_RESEND_SECONDS = 2.0       # a picture whose arrival was never reported
_SILENT_SECONDS = 15.0


def register_live_view(socketio: Any, services: Any) -> None:
    viewers: dict[str, dict[str, float]] = {}

    def caller() -> str:
        return cast(str, cast(Any, request).sid)       # added by Flask-SocketIO

    def serve(sid: str, state: dict[str, float]) -> None:
        sent, sent_at = 0, 0.0
        while viewers.get(sid) is state and time.monotonic() - state["alive"] < _SILENT_SECONDS:
            frame = services.browser.live.frame()
            now = time.monotonic()
            free = state["seen"] >= sent or now - sent_at > _RESEND_SECONDS
            if frame is not None and frame.seq != sent and free:
                sent, sent_at = frame.seq, now
                socketio.emit("live_frame", asdict(frame), to=sid)
            socketio.sleep(_STEP)
        if viewers.get(sid) is state:
            del viewers[sid]
        if not viewers:
            services.browser.live.unwatch()

    @socketio.on("live_watch")
    def watch(size=None):
        size = size if isinstance(size, dict) else {}
        try:
            services.browser.live.watch(size.get("w"), size.get("h"))
        except ValueError:
            logger.warning("Live view asked for with an invalid size")
            return
        state = viewers.get(caller())
        if state is not None:
            state["alive"] = time.monotonic()
            return
        state = viewers[caller()] = {"alive": time.monotonic(), "seen": 0}
        socketio.start_background_task(serve, caller(), state)

    @socketio.on("live_leave")
    def leave(*_):
        viewers.pop(caller(), None)

    @socketio.on("disconnect")
    def gone(*_):
        viewers.pop(caller(), None)

    @socketio.on("live_seen")
    def seen(seq=None):
        state = viewers.get(caller())
        if state is not None and isinstance(seq, int):
            state["seen"] = seq

    @socketio.on("live_input")
    def take(events=None):
        """Only for a filled form that waits for the owner, never while it is being filled."""
        if caller() not in viewers or not services.queue.awaits_owner():
            return
        try:
            services.browser.live.send(clean_events(events))
        except ValueError as e:
            logger.warning("Invalid input for the form refused: %s", e)
