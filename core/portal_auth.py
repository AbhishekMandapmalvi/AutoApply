"""Login-wall detection for job portals. No passwords are stored or typed.

Implements: FR-087 (login detection), FR-089 (browser handoff).
"""

from __future__ import annotations

import logging
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# Login-related URL path segments
_LOGIN_PATH_SEGMENTS = {
    "login", "signin", "sign-in", "sign_in", "auth", "sso", "authenticate",
}

# Shared-domain ATS portals where company is a path segment
_SHARED_DOMAIN_ATS = {
    "boards.greenhouse.io",
    "jobs.lever.co",
    "jobs.ashbyhq.com",
}


class PortalAuthManager:
    """Detects login walls so the user can be told that sign-in is needed."""

    # ------------------------------------------------------------------
    # Domain extraction
    # ------------------------------------------------------------------

    @staticmethod
    def extract_domain(url: str) -> str:
        """Extract the company-specific domain key from a job URL.

        Examples:
            https://adobe.myworkdayjobs.com/... → adobe.myworkdayjobs.com
            https://boards.greenhouse.io/stripe/... → boards.greenhouse.io/stripe
            https://jobs.lever.co/openai/... → jobs.lever.co/openai
            https://careers.google.com/apply → careers.google.com
        """
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
        path_parts = [p for p in parsed.path.split("/") if p]

        # Shared-domain portals: company is the first path segment
        if hostname in _SHARED_DOMAIN_ATS and path_parts:
            return f"{hostname}/{path_parts[0].lower()}"

        # Everything else (Workday subdomains, custom career sites): hostname
        return hostname

    @staticmethod
    def detect_portal_type(url: str) -> str:
        """Detect ATS type from URL, falling back to 'generic'."""
        from core.filter import detect_ats
        return detect_ats(url) or "generic"

    # ------------------------------------------------------------------
    # Login detection
    # ------------------------------------------------------------------

    @staticmethod
    def detect_login_wall(page) -> bool:
        """Check if the current page is a login/signup wall.

        Uses URL patterns first (fast), then DOM inspection (slower).
        """
        # Tier 1: URL-based detection
        try:
            current_url = page.url.lower()
            parsed = urlparse(current_url)
            # Whole segments only: "/job/author-..." is not an "auth" page
            segments = {part.split(".")[0] for part in parsed.path.split("/")}
            if segments & _LOGIN_PATH_SEGMENTS:
                return True
        except Exception as e:
            logger.debug("Login wall URL check failed: %s", e)

        # Tier 2: DOM-based detection
        login_selectors = [
            'input[type="password"]:visible',
            'form[action*="login"]',
            'form[action*="signin"]',
            '[data-automation-id="signIn-email"]',  # Workday
            '[data-automation-id="createAccountLink"]',  # Workday
        ]
        for selector in login_selectors:
            try:
                el = page.query_selector(selector)
                if el:
                    return True
            except Exception as e:
                logger.debug("Login wall selector %s failed: %s", selector, e)
                continue

        return False
