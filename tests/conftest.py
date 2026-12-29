"""Shared fixtures for AutoApply test suite."""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import threading

import keyring
import pytest
from keyring.backends import null

# Isolate user data. This must run before any test module imports ``app``, which
# opens the database under the home directory and reads the OS keyring.
_TEST_HOME = tempfile.mkdtemp(prefix="autoapply-test-home-")
os.environ["HOME"] = os.environ["USERPROFILE"] = _TEST_HOME
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
keyring.set_keyring(null.Keyring())
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)


@pytest.fixture(autouse=True)
def _reset_global_state():
    """Undo process-wide state a test leaves behind, so file order does not matter."""
    yield
    i18n = sys.modules.get("core.i18n")
    if i18n is not None and i18n.get_locale() != "en":
        i18n.set_locale("en")
    app = sys.modules.get("app")
    if app is not None:
        app._rate_limiter._state.clear()


@pytest.fixture
def captured_threads(monkeypatch):
    """Record threads instead of starting them; call ``.target()`` to run one.

    Lets tests of /api/shutdown run the delayed kill thread while ``os.kill``
    is still patched, so it can never terminate the test process.
    """
    threads = []

    class _CapturedThread:
        def __init__(self, target=None, daemon=None, **_kwargs):
            self.target = target
            self.daemon = daemon

        def start(self):
            threads.append(self)

    monkeypatch.setattr(threading, "Thread", _CapturedThread)
    return threads


@pytest.fixture(autouse=True)
def _dev_mode_auth_bypass(monkeypatch):
    """Bypass API auth in all tests by setting AUTOAPPLY_DEV."""
    monkeypatch.setenv("AUTOAPPLY_DEV", "1")


@pytest.fixture
def mock_data_dir(tmp_path, monkeypatch):
    """Redirect get_data_dir() to a temporary directory for filesystem isolation."""
    monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def valid_profile_data() -> dict:
    """Minimal valid UserProfile data."""
    return {
        "first_name": "Jane",
        "last_name": "Doe",
        "email": "jane@example.com",
        "phone_country_code": "+1",
        "phone": "555-0100",
        "city": "New York",
        "state": "NY",
        "bio": "Experienced software engineer.",
        "linkedin_url": "https://linkedin.com/in/janedoe",
    }


@pytest.fixture
def valid_search_criteria_data() -> dict:
    """Minimal valid SearchCriteria data."""
    return {
        "job_titles": ["Software Engineer"],
        "locations": ["Remote"],
    }


@pytest.fixture
def valid_app_config_data(valid_profile_data, valid_search_criteria_data) -> dict:
    """Full valid AppConfig data dictionary."""
    return {
        "profile": valid_profile_data,
        "search_criteria": valid_search_criteria_data,
        "bot": {},
    }
