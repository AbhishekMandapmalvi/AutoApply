"""Integration tests for portal auth API routes.

Tests: FR-089 (login decision endpoint); credential endpoints removed (#122).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app import create_app


@pytest.fixture()
def client(tmp_path):
    """Create a test Flask client with a temporary database."""
    with patch("config.settings.get_data_dir", return_value=tmp_path):
        flask_app, _ = create_app()
        flask_app.config["TESTING"] = True
        with flask_app.test_client() as c:
            yield c


class TestCredentialEndpointsRemoved:
    @pytest.mark.parametrize("method, path", [
        ("get", "/api/portal-credentials"),
        ("post", "/api/portal-credentials"),
        ("delete", "/api/portal-credentials/example.com"),
        ("post", "/api/portal-auth/extract-domain"),
    ])
    def test_gone(self, client, method, path):
        resp = getattr(client, method)(path, headers={"Authorization": "Bearer test"})
        assert resp.status_code == 404


class TestLoginDecisionRoute:
    def test_not_awaiting_login(self, client):
        resp = client.post(
            "/api/portal-auth/login-decision",
            json={"decision": "done"},
            headers={"Authorization": "Bearer test"},
        )
        assert resp.status_code == 409

    def test_invalid_decision(self, client):
        resp = client.post(
            "/api/portal-auth/login-decision",
            json={"decision": "invalid"},
            headers={"Authorization": "Bearer test"},
        )
        assert resp.status_code == 400


class TestLoginStatusRoute:
    def test_login_status(self, client):
        resp = client.get(
            "/api/portal-auth/login-status",
            headers={"Authorization": "Bearer test"},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["awaiting_login"] is False
        assert data["login_context"] is None
