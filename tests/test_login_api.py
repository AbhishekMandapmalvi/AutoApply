"""Unit tests for login browser API endpoints.

Requirement traceability:
    FR-068  Platform login browser endpoints
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from db.database import Database


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    """Yield (test_client, tmp_path) with paths redirected to tmp_path."""
    monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("app.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("routes.profile.get_data_dir", lambda: tmp_path)
    monkeypatch.setattr("routes.login.get_data_dir", lambda: tmp_path)

    (tmp_path / "profile" / "experiences").mkdir(parents=True)

    minimal_config = {
        "profile": {
            "first_name": "Test",
            "last_name": "User",
            "email": "test@example.com",
            "phone": "555-0100",
            "city": "Remote",
            "state": "",
            "bio": "Test bio",
        },
        "search_criteria": {"job_titles": ["Engineer"], "locations": ["Remote"]},
        "bot": {},
    }
    (tmp_path / "config.json").write_text(json.dumps(minimal_config), encoding="utf-8")

    test_db = Database(tmp_path / "test.db")
    monkeypatch.setattr("app.db", test_db)
    monkeypatch.setattr("app_state.db", test_db)

    import app as app_module

    # Reset login state between tests
    monkeypatch.setattr(app_module, "_login_proc", None)
    monkeypatch.setattr("app_state.login_proc", None)

    app_module.app.config["TESTING"] = True
    return app_module.app.test_client(), tmp_path


class TestLoginOpen:
    """POST /api/login/open — opens the sign-in browser."""

    def test_missing_url_returns_400(self, app_client):
        client, _ = app_client
        rv = client.post("/api/login/open", json={})
        assert rv.status_code == 400
        assert "url" in rv.get_json()["error"]

    def test_no_body_returns_400(self, app_client):
        client, _ = app_client
        rv = client.post(
            "/api/login/open",
            data="",
            content_type="application/json",
        )
        assert rv.status_code == 400

    @pytest.mark.parametrize("url", ["file:///etc/passwd", "chrome://flags", "not a url", 7])
    def test_non_web_address_returns_400(self, app_client, url):
        client, _ = app_client
        rv = client.post("/api/login/open", json={"url": url})
        assert rv.status_code == 400

    @patch("routes.login.find_browser", return_value=None)
    def test_no_chrome_returns_500(self, _mock, app_client):
        client, _ = app_client
        rv = client.post(
            "/api/login/open",
            json={"url": "https://jobs.example.com/login"},
        )
        assert rv.status_code == 500
        assert "No browser found" in rv.get_json()["error"]

    @patch("routes.login.subprocess.Popen")
    @patch("routes.login.find_browser", return_value="C:/chrome.exe")
    def test_any_web_address_opens_on_the_app_profile(self, _chrome, mock_popen, app_client):
        client, tmp_path = app_client
        mock_popen.return_value = MagicMock(pid=1234)
        url = "https://acme.wd1.myworkdayjobs.com/en-US/careers/login"
        rv = client.post("/api/login/open", json={"url": url})
        assert rv.status_code == 200
        assert rv.get_json()["status"] == "opening"
        command = mock_popen.call_args.args[0]
        assert command[0] == "C:/chrome.exe"
        assert f"--user-data-dir={tmp_path / 'browser_profile'}" in command
        assert command[-1] == url

    @patch("routes.login.subprocess.Popen")
    @patch("routes.login.find_browser", return_value="C:/chrome.exe")
    def test_already_open_terminates_old(self, _chrome, mock_popen, app_client, monkeypatch):
        """If a browser is already open, it terminates the old process."""
        client, _ = app_client
        import app as app_module

        fake_proc = MagicMock()
        monkeypatch.setattr(app_module, "_login_proc", fake_proc)
        monkeypatch.setattr("app_state.login_proc", fake_proc)

        mock_popen.return_value = MagicMock(pid=5678)
        rv = client.post(
            "/api/login/open",
            json={"url": "https://jobs.example.com/login"},
        )
        assert rv.status_code == 200
        fake_proc.terminate.assert_called_once()


class TestLoginClose:
    """POST /api/login/close — closes the login browser."""

    def test_close_when_not_open_returns_already_closed(self, app_client):
        client, _ = app_client
        rv = client.post("/api/login/close")
        assert rv.status_code == 200
        assert rv.get_json()["status"] == "already_closed"

    def test_close_when_open_terminates_process(self, app_client, monkeypatch):
        client, _ = app_client
        import app as app_module

        fake_proc = MagicMock()
        monkeypatch.setattr(app_module, "_login_proc", fake_proc)
        monkeypatch.setattr("app_state.login_proc", fake_proc)
        rv = client.post("/api/login/close")
        assert rv.status_code == 200
        assert rv.get_json()["status"] == "closed"
        fake_proc.terminate.assert_called_once()
        import app_state
        assert app_state.login_proc is None


class TestLoginStatus:
    """GET /api/login/status — reports whether a login browser is open."""

    def test_status_when_closed(self, app_client):
        client, _ = app_client
        rv = client.get("/api/login/status")
        assert rv.status_code == 200
        assert rv.get_json()["open"] is False

    def test_status_when_running(self, app_client, monkeypatch):
        client, _ = app_client
        import app as app_module

        fake_proc = MagicMock()
        fake_proc.poll.return_value = None  # still running
        monkeypatch.setattr(app_module, "_login_proc", fake_proc)
        monkeypatch.setattr("app_state.login_proc", fake_proc)
        rv = client.get("/api/login/status")
        assert rv.status_code == 200
        assert rv.get_json()["open"] is True

    def test_status_exited_process_auto_cleans(self, app_client, monkeypatch):
        """If Chrome process exited, status returns false and cleans up."""
        client, _ = app_client
        import app as app_module

        fake_proc = MagicMock()
        fake_proc.poll.return_value = 0  # process exited
        monkeypatch.setattr(app_module, "_login_proc", fake_proc)
        monkeypatch.setattr("app_state.login_proc", fake_proc)
        rv = client.get("/api/login/status")
        assert rv.status_code == 200
        assert rv.get_json()["open"] is False
        import app_state
        assert app_state.login_proc is None


# ===================================================================
# login_open — error paths
# ===================================================================


class TestLoginOpenErrors:
    """Error paths in POST /api/login/open."""

    @patch("routes.login.subprocess.Popen", side_effect=OSError("Permission denied"))
    @patch("routes.login.find_browser", return_value="C:/chrome.exe")
    def test_popen_failure_returns_500(self, _chrome, _popen, app_client):
        client, _ = app_client
        rv = client.post("/api/login/open", json={"url": "https://jobs.example.com/login"})
        assert rv.status_code == 500
        assert "Failed to open Chrome" in rv.get_json()["error"]

    @patch("routes.login.subprocess.Popen")
    @patch("routes.login.find_browser", return_value="C:/chrome.exe")
    def test_terminate_old_proc_exception_handled(self, _chrome, mock_popen, app_client, monkeypatch):
        """Exception during terminate of old login proc is caught."""
        client, _ = app_client
        old_proc = MagicMock()
        old_proc.terminate.side_effect = OSError("process gone")
        monkeypatch.setattr("app_state.login_proc", old_proc)

        mock_popen.return_value = MagicMock(pid=999)
        rv = client.post("/api/login/open", json={"url": "https://jobs.example.com/login"})
        assert rv.status_code == 200


# ===================================================================
# login_close — terminate exception
# ===================================================================


class TestLoginCloseErrors:
    """Error paths in POST /api/login/close."""

    def test_close_terminate_exception_handled(self, app_client, monkeypatch):
        client, _ = app_client
        fake_proc = MagicMock()
        fake_proc.terminate.side_effect = OSError("already dead")
        monkeypatch.setattr("app_state.login_proc", fake_proc)
        rv = client.post("/api/login/close")
        assert rv.status_code == 200
        assert rv.get_json()["status"] == "closed"
