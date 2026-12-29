"""Unit tests for bot base classes — search and apply.

Requirement traceability:
    FR-044  Search abstraction (RawJob, BaseSearcher)
    FR-046  Applier abstraction (ApplyResult, BaseApplier)
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from bot.apply.base import ApplyResult, BaseApplier
from bot.search.base import BaseSearcher, RawJob

# ===================================================================
# RawJob
# ===================================================================


class TestRawJob:
    """RawJob dataclass construction and fields."""

    def test_create_raw_job(self):
        job = RawJob(
            title="Software Engineer",
            company="Acme Corp",
            location="Remote",
            salary="$120K",
            description="Build things.",
            apply_url="https://example.com/apply",
            platform="linkedin",
            external_id="abc-123",
            posted_at="2026-03-01",
        )
        assert job.title == "Software Engineer"
        assert job.platform == "linkedin"
        assert job.external_id == "abc-123"

    def test_raw_job_optional_fields(self):
        job = RawJob(
            title="Dev",
            company="Co",
            location="NY",
            salary=None,
            description="",
            apply_url="https://example.com",
            platform="indeed",
            external_id="x",
            posted_at=None,
        )
        assert job.salary is None
        assert job.posted_at is None


# ===================================================================
# BaseSearcher
# ===================================================================


class TestBaseSearcher:
    """BaseSearcher is abstract and cannot be instantiated directly."""

    def test_cannot_instantiate_abstract(self):
        with pytest.raises(TypeError):
            BaseSearcher()

    def test_subclass_must_implement_search(self):
        class IncompleteSearcher(BaseSearcher):
            pass

        with pytest.raises(TypeError):
            IncompleteSearcher()

    def test_concrete_subclass_works(self):
        class TestSearcher(BaseSearcher):
            def search(self, criteria, page=None):
                yield RawJob(
                    title="Test", company="Co", location="Remote",
                    salary=None, description="", apply_url="https://x.com",
                    platform="test", external_id="1", posted_at=None,
                )

        searcher = TestSearcher()
        results = list(searcher.search(None))
        assert len(results) == 1
        assert results[0].title == "Test"


# ===================================================================
# ApplyResult
# ===================================================================


class TestApplyResult:
    """ApplyResult dataclass fields and defaults."""

    def test_success_result(self):
        r = ApplyResult(success=True)
        assert r.success is True
        assert r.error_message is None
        assert r.captcha_detected is False
        assert r.manual_required is False

    def test_failure_with_error(self):
        r = ApplyResult(success=False, error_message="Button not found")
        assert r.success is False
        assert r.error_message == "Button not found"

    def test_captcha_result(self):
        r = ApplyResult(success=False, captcha_detected=True, error_message="CAPTCHA")
        assert r.captcha_detected is True

    def test_manual_required_result(self):
        r = ApplyResult(success=False, manual_required=True, error_message="External ATS")
        assert r.manual_required is True


# ===================================================================
# BaseApplier
# ===================================================================


class _Applier(BaseApplier):
    def _do_apply(self, job, resume_pdf_path, cover_letter_text, profile):
        return ApplyResult(success=True)


class TestBaseApplier:
    """BaseApplier abstract class and helper methods."""

    def test_cannot_instantiate_abstract(self):
        with pytest.raises(TypeError):
            BaseApplier(MagicMock())

    def test_detect_captcha_no_captcha(self):
        page = MagicMock()
        page.query_selector.return_value = None
        assert _Applier(page)._detect_captcha() is False

    def test_detect_captcha_found(self):
        page = MagicMock()
        page.query_selector.return_value = MagicMock()
        assert _Applier(page)._detect_captcha() is True

    def test_no_human_imitation_helpers(self):
        assert not hasattr(BaseApplier, "_human_type")
        assert not hasattr(BaseApplier, "_random_pause")


# ===================================================================
# Fills and condition-based waits
# ===================================================================


def _field(value: str = "") -> MagicMock:
    el = MagicMock()
    el.is_visible.return_value = True
    el.input_value.return_value = value
    return el


class TestSafeFill:
    """_safe_fill sets the value in one plain fill."""

    @pytest.mark.parametrize("current", ["", "old"])
    def test_fills_once_without_sleeping_or_typing(self, current):
        page = MagicMock()
        el = page.query_selector.return_value = _field(current)

        with patch("bot.apply.base.time.sleep") as mock_sleep:
            assert _Applier(page)._safe_fill("#a", "new") is True

        el.fill.assert_called_once_with("new")
        el.type.assert_not_called()
        mock_sleep.assert_not_called()

    @pytest.mark.parametrize(
        ("current", "clear_first"), [("new", True), ("old", False)],
    )
    def test_leaves_value_alone(self, current, clear_first):
        page = MagicMock()
        el = page.query_selector.return_value = _field(current)

        assert _Applier(page)._safe_fill("#a", "new", clear_first) is False
        el.fill.assert_not_called()

    @pytest.mark.parametrize("element", [None, "hidden"])
    def test_missing_or_hidden_element(self, element):
        page = MagicMock()
        if element:
            element = _field()
            element.is_visible.return_value = False
        page.query_selector.return_value = element

        assert _Applier(page)._safe_fill("#a", "new") is False

    def test_empty_value(self):
        page = MagicMock()
        assert _Applier(page)._safe_fill("#a", "") is False
        page.query_selector.assert_not_called()


class TestConditionWaits:
    """Waits are tied to an element or to the page changing."""

    def test_wait_for_uses_selector_state_and_default_timeout(self):
        page = MagicMock()
        assert _Applier(page)._wait_for("#a", state="hidden") is True
        page.wait_for_selector.assert_called_once_with(
            "#a", timeout=BaseApplier.ELEMENT_TIMEOUT, state="hidden",
        )

    def test_wait_for_timeout_returns_false(self):
        page = MagicMock()
        page.wait_for_selector.side_effect = TimeoutError("late")
        assert _Applier(page)._wait_for("#a", timeout=10) is False

    def test_click_waits_for_page_text_to_change(self):
        page = MagicMock()
        page.evaluate.return_value = "step 1"
        button = MagicMock()

        _Applier(page)._click_and_wait_for_change(button)

        button.click.assert_called_once_with()
        assert page.wait_for_function.call_args.kwargs["arg"] == "step 1"
        page.wait_for_load_state.assert_called_once_with("domcontentloaded")

    def test_click_continues_when_page_does_not_change(self):
        page = MagicMock()
        page.wait_for_function.side_effect = TimeoutError("same")
        button = MagicMock()

        _Applier(page)._click_and_wait_for_change(button)

        button.click.assert_called_once_with()

    @pytest.mark.parametrize("wait_for_change", [True, False])
    def test_safe_click(self, wait_for_change):
        page = MagicMock()
        el = page.query_selector.return_value = _field()

        assert _Applier(page)._safe_click("#go", wait_for_change=wait_for_change)

        el.click.assert_called_once_with()
        assert page.wait_for_function.called is wait_for_change

    @pytest.mark.parametrize("error", [None, TimeoutError("not shown")])
    def test_upload_waits_for_file_name(self, error, tmp_path):
        page = MagicMock()
        page.wait_for_function.side_effect = error
        resume = tmp_path / "resume.pdf"

        assert _Applier(page)._safe_upload(resume, "input") is True
        assert page.wait_for_function.call_args.kwargs["arg"] == "resume.pdf"
