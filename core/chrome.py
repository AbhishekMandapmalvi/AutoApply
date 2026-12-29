"""Find a Chrome or Chromium binary for the app's browser windows.

Implements: FR-043 (browser session management).
"""

from __future__ import annotations

import logging
import os
import platform
import threading

logger = logging.getLogger(__name__)

_PLAYWRIGHT_TIMEOUT_SECONDS = 30.0


def find_system_chrome() -> str | None:
    """Find system-installed Chrome/Chromium for faster browser sessions."""
    candidates = []
    if platform.system() == "Windows":
        for base in [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.path.expandvars(r"%LOCALAPPDATA%"),
        ]:
            candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    elif platform.system() == "Darwin":
        candidates.append("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    else:
        candidates.extend(["/usr/bin/google-chrome", "/usr/bin/chromium-browser", "/usr/bin/chromium"])

    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def find_playwright_chromium() -> str | None:
    """Path of the Chromium that Playwright installed, or None."""
    found: list[str] = []

    def look() -> None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                found.append(playwright.chromium.executable_path)
        except Exception as e:
            logger.warning("Could not ask Playwright for its Chromium: %s", e)

    # The sync API refuses to run beside an event loop, so use a thread of its own.
    thread = threading.Thread(target=look, name="find-chromium", daemon=True)
    thread.start()
    thread.join(_PLAYWRIGHT_TIMEOUT_SECONDS)
    if found and os.path.isfile(found[0]):
        return found[0]
    return None


def find_browser() -> str | None:
    """System Chrome if there is one, else Playwright's Chromium."""
    return find_system_chrome() or find_playwright_chromium()
