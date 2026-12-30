"""Platform-split report: counts on a seeded watchlist and the panel (#147)."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from monitor.models import Company, Platform
from routes.reports import reports_bp
from tests.ui_harness import emit, open_ui, show_screen, ui_browser, ui_page

URL = "/api/reports/platform-split"
AT = "2026-01-01T00:00:00Z"


def _company(n, platform, status="supported", needs_sign_in=False):
    return Company(
        id=n, name=f"Company {n}", careers_url=None, platform=platform, board_id=None,
        status=status, reason_code=None, needs_sign_in=needs_sign_in, enabled=True,
        unattended_submit=False, etag=None, last_modified=None, last_polled_at=None,
        last_poll_ok=None, last_error_code=None, created_at=AT, updated_at=AT,
    )


SEEDED = [
    _company(1, Platform.LEVER),
    _company(2, Platform.GREENHOUSE),
    _company(3, Platform.GREENHOUSE),
    _company(4, Platform.GREENHOUSE, "not_monitored_rules"),
    _company(5, Platform.WORKDAY, "not_yet_supported", needs_sign_in=True),
    _company(6, Platform.WORKDAY, "not_yet_supported", needs_sign_in=True),
    _company(7, None, "not_yet_supported"),
    _company(8, None, "resolving"),
    _company(9, None, "resolving"),
    _company(10, None, "resolving"),
]


def _row(platform, count, supported=0, not_yet=0, sign_in=0):
    return {"platform": platform, "count": count, "supported": supported,
            "not_yet_supported": not_yet, "needs_sign_in": sign_in}


REPORT = {
    "total": 10, "supported": 3, "not_yet_supported": 3, "needs_sign_in": 2,
    "platforms": [
        _row("greenhouse", 3, supported=2),
        _row("workday", 2, not_yet=2, sign_in=2),
        _row("lever", 1, supported=1),
        _row("other", 4, not_yet=1),
    ],
}


def _get(companies):
    app = Flask(__name__)
    app.register_blueprint(reports_bp)
    app.extensions["autoapply"] = SimpleNamespace(
        watchlist=SimpleNamespace(list_all=lambda: companies))
    response = app.test_client().get(URL)
    assert response.status_code == 200
    return response.get_json()


def test_counts_on_seeded_watchlist():
    assert _get(SEEDED) == REPORT


def test_empty_watchlist():
    assert _get([]) == {"total": 0, "supported": 0, "not_yet_supported": 0,
                        "needs_sign_in": 0, "platforms": []}


def _open(page, report, **kwargs):
    api = {f"GET {URL}": report}
    open_ui(page, api, **kwargs)
    show_screen(page, "watchlist")
    page.click("#platform-split-root summary")       # folded at first
    return api


def _cells(page):
    return [row.locator("th, td").all_inner_texts()
            for row in page.locator("#platform-split-root tbody tr").all()]


def test_panel_shows_counts(ui_page):
    _open(ui_page, REPORT)
    ui_page.wait_for_selector("#platform-split-root tbody tr")

    assert _cells(ui_page) == [
        ["Greenhouse", "3", "2", "0", "0", "3"],
        ["Workday", "2", "0", "2", "2", "0"],
        ["Lever", "1", "1", "0", "0", "1"],
        ["Other or unknown", "4", "0", "1", "0", "4"],
    ]
    assert ui_page.inner_text("#platform-split-total") == "10"
    assert ui_page.inner_text("#platform-split-needs_sign_in") == "2"
    assert ui_page.inner_text("#platform-split-unsorted").endswith(": 4")


def test_panel_is_accessible(ui_page):
    _open(ui_page, REPORT)
    ui_page.wait_for_selector("#platform-split-root tbody tr")

    root = ui_page.locator("#platform-split-root")
    assert ui_page.get_by_role("heading", name="Report: job platforms").count() == 1
    assert ui_page.get_by_role("table", name="Watched companies per platform").count() == 1
    assert root.locator("thead th[scope=col]").count() == 6
    assert root.locator("tbody th[scope=row]").count() == 4


def test_panel_is_translated(ui_page):
    _open(ui_page, REPORT, locale="es")
    ui_page.wait_for_selector("#platform-split-root tbody tr")

    text = ui_page.inner_text("#platform-split-root")
    assert "Informe: plataformas de empleo" in text
    assert "Otra o desconocida" in text
    assert "reports." not in text


def test_panel_empty_then_refreshed_by_event(ui_page):
    api = _open(ui_page, {"total": 0, "supported": 0, "not_yet_supported": 0,
                          "needs_sign_in": 0, "platforms": []})
    ui_page.wait_for_selector("#platform-split-empty:not([hidden])")
    assert not ui_page.is_visible("#platform-split-content")

    api[f"GET {URL}"] = REPORT
    emit(ui_page, "watchlist_updated", {"company_id": 1, "status": "supported"})
    ui_page.wait_for_selector("#platform-split-root tbody tr")
    assert not ui_page.is_visible("#platform-split-empty")


def test_panel_keeps_counts_when_a_refresh_fails(ui_page):
    api = _open(ui_page, REPORT)
    ui_page.wait_for_selector("#platform-split-root tbody tr")

    api[f"GET {URL}"] = (500, {"error": "x", "code": "internal_error"})
    emit(ui_page, "watchlist_updated", {"company_id": 1, "status": "supported"})
    ui_page.wait_for_selector("#platform-split-error:not([hidden])")

    assert ui_page.inner_text("#platform-split-total") == "10"
