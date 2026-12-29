"""Removed portal-credential endpoints stay removed.

Credential endpoints removed (#122).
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
