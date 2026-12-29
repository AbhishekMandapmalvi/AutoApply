"""LinkedIn Easy Apply automation.

Implements: FR-047 (LinkedIn Easy Apply).
"""

from __future__ import annotations

import logging

from bot.apply.base import ApplyResult, BaseApplier

logger = logging.getLogger(__name__)


class LinkedInApplier(BaseApplier):
    """Automate LinkedIn Easy Apply submissions."""

    def _do_apply(
        self, job, resume_pdf_path, cover_letter_text, profile
    ) -> ApplyResult:
        logger.info("LinkedIn: applying to %s at %s", job.raw.title, job.raw.company)

        # Skip navigation if _apply_to_job already navigated to this page
        if not self.page.url.startswith(job.raw.apply_url.rstrip("/")):
            self._safe_goto(job.raw.apply_url)
            self._wait_for(
                "button.jobs-apply-button, a.jobs-apply-button, "
                "button[aria-label*='Easy Apply'], button[aria-label*='Apply now']",
                timeout=8000,
            )

        if self._detect_captcha():
            return ApplyResult(
                success=False, captcha_detected=True,
                error_message="CAPTCHA detected",
            )

        # Detect external application links early — skip without waiting
        external_btn = self.page.query_selector(
            "button[aria-label*='Apply now'], "
            "a.jobs-apply-button[href]:not([href*='linkedin.com']), "
            "button.jobs-apply-button span.artdeco-button__text"
        )
        if external_btn:
            btn_text = external_btn.inner_text().strip().lower()
            # "Easy Apply" = native, anything else ("Apply", "Apply now") = external
            if "easy apply" not in btn_text:
                logger.info(
                    "LinkedIn: external application detected ('%s') for %s — skipping",
                    btn_text, job.raw.title,
                )
                return ApplyResult(
                    success=False, manual_required=True,
                    error_message=f"External application ('{btn_text}') — not Easy Apply",
                )

        # Find and click Easy Apply button with explicit wait
        easy_apply_btn = self._wait_and_query(
            "button.jobs-apply-button, "
            "button[aria-label*='Easy Apply'], "
            ".jobs-apply-button--top-card",
            timeout=8000,
        )

        if not easy_apply_btn:
            return ApplyResult(
                success=False, manual_required=True,
                error_message="Easy Apply button not found — external application required",
            )

        self._click_and_wait_for_change(easy_apply_btn)

        # Process multi-step Easy Apply modal
        max_steps = 10
        for step in range(max_steps):
            if self._detect_captcha():
                return ApplyResult(
                    success=False, captcha_detected=True,
                    error_message="CAPTCHA detected in application form",
                )

            self._fill_form_fields(profile)

            if resume_pdf_path:
                self._safe_upload(resume_pdf_path, [
                    "input[type='file'][name*='resume']",
                    "input[type='file']",
                ])

            self._fill_cover_letter(cover_letter_text)

            # Check for submit button (final step)
            if self._safe_click(
                "button[aria-label*='Submit application'], "
                "button[aria-label*='Submit']",
                timeout=2000,
            ):
                # Close confirmation modal if present
                self._safe_click(
                    "button[aria-label*='Dismiss'], "
                    "[data-test-modal-close-btn]",
                    timeout=self.SUBMIT_TIMEOUT,
                )
                return ApplyResult(success=True)

            # Click "Next" or "Review" to advance
            if not self._safe_click(
                "button[aria-label*='Continue'], "
                "button[aria-label*='Next'], "
                "button[aria-label*='Review']",
                timeout=2000,
                wait_for_change=True,
            ):
                break

        return ApplyResult(
            success=False,
            error_message="Could not complete Easy Apply — ran out of steps",
        )

    def _fill_form_fields(self, profile) -> None:
        """Fill common form fields if they are empty."""
        self._safe_fill(
            "input[name*='phone'], input[id*='phone']",
            profile.phone_full,
        )

    def _fill_cover_letter(self, text: str) -> None:
        """Fill cover letter textarea if visible."""
        if not text:
            return
        textarea = self.page.query_selector(
            "textarea[name*='cover'], "
            "textarea[id*='cover'], "
            "textarea[aria-label*='cover']"
        )
        if textarea and textarea.is_visible() and not textarea.input_value():
            textarea.fill(text)
