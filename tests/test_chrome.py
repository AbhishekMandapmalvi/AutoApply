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
