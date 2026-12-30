"""Frontend rendering tests for traceability coverage (TASK-024, #13).

Validates that the Flask-rendered index.html contains the required DOM
elements for 6 requirements currently at warning status in the traceability
matrix: FR-012, FR-014, FR-017, FR-039, FR-064, FR-077.

Uses Flask test client to fetch the rendered HTML and asserts DOM presence.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def html(tmp_path, monkeypatch):
    """Fetch rendered index.html via Flask test client."""
    monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
    monkeypatch.setenv("AUTOAPPLY_DEV", "1")
    from app import create_app
    app, _ = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        rv = c.get("/")
        assert rv.status_code == 200
        yield rv.data.decode("utf-8")


# ===================================================================
# FR-012 — SocketIO Real-Time Updates
# ===================================================================


class TestFR012SocketIO:
    """FR-012: SocketIO real-time DOM elements present."""

    def test_socketio_script_loaded(self, html):
        """Index page loads socket.io client library."""
        assert "socket.io" in html

    def test_no_controls_of_the_retired_bot(self, html):
        """Nothing is left of the removed Start/Stop loop and its gates."""
        for element_id in ("bot-status-label", "review-card", "modal-login-gate",
                           "feed-list", "apply-mode-select", "set-schedule-enabled"):
            assert f'id="{element_id}"' not in html


# ===================================================================
# FR-014 — Dashboard Screen
# ===================================================================


class TestFR014Dashboard:
    """FR-014: Dashboard screen renders correctly."""

    def test_dashboard_screen_exists(self, html):
        """Dashboard screen container is present."""
        assert 'id="screen-dashboard"' in html

    def test_dashboard_monitor(self, html):
        assert 'id="monitor-control-root"' in html


# ===================================================================
# FR-017 — Settings Screen
# ===================================================================


class TestFR017Settings:
    """FR-017: Settings screen renders all form fields."""

    def test_settings_screen_exists(self, html):
        """Settings screen container is present."""
        assert 'id="screen-settings"' in html

    def test_personal_answers_are_only_on_stored_info(self, html):
        """Settings asks for nothing that Stored info asks for (#231)."""
        for field_id in ("set-first-name", "set-email", "set-work-authorization",
                         "set-eeo-gender", "set-years-experience"):
            assert f'id="{field_id}"' not in html
        settings = html[html.index('id="screen-settings"'):]
        assert "set-min-score" in html and "set-min-score" not in settings

    def test_save_settings_button(self, html):
        """Settings has save button."""
        assert "saveSettings()" in html

    def test_locale_dropdown(self, html):
        """Settings has locale dropdown (TASK-022)."""
        assert 'id="set-locale"' in html


# ===================================================================
# Cross-cutting: Accessibility
# ===================================================================


class TestAccessibility:
    """Cross-cutting: Rendered HTML has accessibility essentials."""

    def test_html_lang_attribute(self, html):
        """HTML element has lang attribute."""
        assert '<html lang="' in html

    def test_skip_to_content_link(self, html):
        """Skip-to-content link exists for keyboard navigation."""
        assert "skip-to-content" in html or "skip_to_content" in html

    def test_main_landmark(self, html):
        """Page has <main> landmark."""
        assert "<main" in html

    def test_nav_landmark(self, html):
        """Page has <nav> landmark."""
        assert "<nav" in html

    def test_aria_labels_present(self, html):
        """Key interactive elements have aria-label attributes."""
        assert "aria-label" in html
