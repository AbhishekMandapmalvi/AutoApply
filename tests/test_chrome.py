"""Finding a browser for the app's windows (core.chrome, FR-043)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from core import chrome


@pytest.mark.parametrize("system,installed", [
    ("Windows", "chrome.exe"),
    ("Darwin", "Google Chrome"),
    ("Linux", "/usr/bin/chromium"),
])
def test_system_chrome_found(system, installed):
    with patch("core.chrome.platform.system", return_value=system), \
            patch("core.chrome.os.path.isfile", side_effect=lambda p: installed in p):
        assert installed in chrome.find_system_chrome()


@pytest.mark.parametrize("system", ["Windows", "Darwin", "Linux"])
def test_no_system_chrome(system):
    with patch("core.chrome.platform.system", return_value=system), \
            patch("core.chrome.os.path.isfile", return_value=False):
        assert chrome.find_system_chrome() is None


def test_system_chrome_is_preferred():
    with patch("core.chrome.find_system_chrome", return_value="system"), \
            patch("core.chrome.find_playwright_chromium") as bundled:
        assert chrome.find_browser() == "system"
    bundled.assert_not_called()


def test_playwright_chromium_when_there_is_no_chrome(tmp_path):
    binary = tmp_path / "chromium"
    binary.write_bytes(b"")
    with patch("core.chrome.find_system_chrome", return_value=None), \
            patch("playwright.sync_api.sync_playwright") as playwright:
        playwright.return_value.__enter__.return_value.chromium.executable_path = str(binary)
        assert chrome.find_browser() == str(binary)


@pytest.mark.parametrize("effect", [
    RuntimeError("no driver"), None,   # None: Playwright's Chromium is not downloaded
])
def test_no_browser_at_all(tmp_path, effect):
    with patch("core.chrome.find_system_chrome", return_value=None), \
            patch("playwright.sync_api.sync_playwright", side_effect=effect) as playwright:
        playwright.return_value.__enter__.return_value.chromium.executable_path = str(
            tmp_path / "missing")
        assert chrome.find_browser() is None
