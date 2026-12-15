"""Tests for rate limiting middleware (NFR-ME9).

Verifies the token bucket rate limiter enforces limits correctly
and returns 429 with Retry-After header when exceeded.
"""

from __future__ import annotations

import pytest

from app import _RateLimiter, app


@pytest.fixture
def rate_limiter():
    """Fresh rate limiter instance for isolated tests."""
    return _RateLimiter()


class TestRateLimiterUnit:
    """Unit tests for _RateLimiter token bucket logic."""

    def test_allows_requests_within_limit(self, rate_limiter):
        for _ in range(30):
            result = rate_limiter.check("127.0.0.1", "/api/assistant/search", "POST")
            assert result is None

    def test_blocks_after_limit_exceeded(self, rate_limiter):
        # Exhaust the write bucket
        for _ in range(30):
            rate_limiter.check("127.0.0.1", "/api/assistant/search", "POST")
        # One more request should be blocked
        result = rate_limiter.check("127.0.0.1", "/api/assistant/search", "POST")
        assert result is not None
        assert isinstance(result, int)
        assert result > 0

    def test_health_exempt(self, rate_limiter):
        for _ in range(100):
            result = rate_limiter.check("127.0.0.1", "/api/health", "GET")
            assert result is None

    def test_non_api_exempt(self, rate_limiter):
        for _ in range(100):
            result = rate_limiter.check("127.0.0.1", "/", "GET")
            assert result is None

    def test_different_ips_independent(self, rate_limiter):
        # Exhaust bucket for IP A
        for _ in range(30):
            rate_limiter.check("10.0.0.1", "/api/assistant/search", "POST")
        # IP A blocked
        assert rate_limiter.check("10.0.0.1", "/api/assistant/search", "POST") is not None
        # IP B still allowed
        assert rate_limiter.check("10.0.0.2", "/api/assistant/search", "POST") is None

    def test_read_bucket_separate_from_write(self, rate_limiter):
        # Exhaust write bucket (30 tokens)
        for _ in range(30):
            rate_limiter.check("127.0.0.1", "/api/assistant/jobs/1", "PATCH")
        # Write blocked
        assert rate_limiter.check("127.0.0.1", "/api/assistant/jobs/1", "PATCH") is not None
        # Read still allowed
        assert rate_limiter.check("127.0.0.1", "/api/assistant/jobs", "GET") is None

    def test_classify_write_bucket(self, rate_limiter):
        assert rate_limiter._classify("/api/assistant/config", "PUT") == "write"
        assert rate_limiter._classify("/api/assistant/jobs/1", "PATCH") == "write"
        assert rate_limiter._classify("/api/assistant/jobs/1", "DELETE") == "write"

    def test_classify_read_bucket(self, rate_limiter):
        assert rate_limiter._classify("/api/assistant/jobs", "GET") == "read"
        assert rate_limiter._classify("/api/assistant/config", "GET") == "read"

    def test_classify_exempt(self, rate_limiter):
        assert rate_limiter._classify("/", "GET") is None
        assert rate_limiter._classify("/api/health", "GET") is None
        assert rate_limiter._classify("/static/style.css", "GET") is None


class TestRateLimitMiddleware:
    """Integration test: rate limiter returns 429 via Flask middleware."""

    def test_429_when_rate_exceeded(self, monkeypatch):
        # Disable dev mode so both auth and rate limiting are active
        monkeypatch.delenv("AUTOAPPLY_DEV", raising=False)

        import app_state
        token = app_state.api_token
        headers = {"Authorization": f"Bearer {token}"}

        # Use a fresh rate limiter to avoid cross-test state
        fresh_limiter = _RateLimiter()
        monkeypatch.setattr("app._rate_limiter", fresh_limiter)
        monkeypatch.setattr("routes.assistant._task", lambda _operation: ({}, 202))

        client = app.test_client()
        # Exhaust the write bucket
        for _ in range(30):
            client.post("/api/assistant/search", headers=headers)

        resp = client.post("/api/assistant/search", headers=headers)
        assert resp.status_code == 429
        data = resp.get_json()
        assert "Muitas solicitações" in data["error"]
        assert "Retry-After" in resp.headers

    def test_dev_mode_bypasses_rate_limit(self, monkeypatch):
        monkeypatch.setenv("AUTOAPPLY_DEV", "1")

        client = app.test_client()
        # Even after many requests, should never get 429 in dev mode
        for _ in range(70):
            resp = client.get("/api/assistant/config")
            assert resp.status_code != 429
