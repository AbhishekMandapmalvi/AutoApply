"""Shared application state — singleton accessed by all blueprints.

Implements: FR-081 (shared state module).

This module holds the mutable globals that were previously in app.py:
db, socketio, locks, tokens, etc.
Initialized once by create_app() in app.py, then imported by route modules.
"""

from __future__ import annotations

import re
import subprocess
import threading
from typing import TYPE_CHECKING

from flask_socketio import SocketIO

from db.database import Database

if TYPE_CHECKING:
    from app_services import Services

# Populated by create_app() —————————————————————————————————————————————
socketio: SocketIO | None = None
db: Database | None = None
api_token: str = ""
services: Services | None = None  # career-site monitoring (TASK-032)

# Login browser management —————————————————————————————————————————————
login_proc: subprocess.Popen[bytes] | None = None
login_lock = threading.Lock()

# Validation helpers ———————————————————————————————————————————————————
SAFE_FILENAME_RE = re.compile(r"^[a-zA-Z0-9_\- ]+\.txt$")

VALID_APP_STATUSES = {
    "applied", "manual_required", "error", "skipped", "saved",
    "reviewed", "interview", "interviewed", "interviewing",
    "rejected", "accepted", "withdrawn", "offer", "failed", "unknown",
}
