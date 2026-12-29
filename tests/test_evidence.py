"""Confirmation detection and evidence capture (#159).

UNVERIFIED: no real confirmation or validation-error page has been saved. The
pages below are modelled on the confirmationPath and confirmation_message found
in a saved application page. Passing here is not evidence that a real Greenhouse
confirmation is recognised. Only the pre-submit application page is real.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from applyflow.evidence import PATTERNS_FILE, ConfirmationDetector, EvidenceStore
from applyflow.models import Detection, EvidenceKind, PageSignal
from db.connection import connect
from db.database import Database
from db.errors import NotFound
from tests.real_fixtures import load_fixture
from tests.ui_harness import ui_browser, ui_page  # noqa: F401  (fixtures)

JOB_URL = "https://job-boards.greenhouse.io/example/jobs/123"
CONFIRM_URL = JOB_URL + "/confirmation"
FORM = (
    '<form id="application-form"><input id="first_name" aria-label="First Name">'
    '<button type="submit">Submit application</button></form>'
)
# Modelled, unverified.
CONFIRMATION = (
    "<main><h1>Thank you for applying.</h1><p>Your application has been received.</p></main>"
)


def show(page, body: str, url: str = JOB_URL):
    page.route("**/*", lambda route: route.abort())
    page.route(url, lambda route: route.fulfill(body=body, content_type="text/html"))
    page.goto(url)
    return page


def classify(page, body: str, url: str = JOB_URL) -> Detection:
    return ConfirmationDetector().classify(show(page, body, url), "greenhouse")


def test_patterns_are_marked_unverified():
    data = json.loads(PATTERNS_FILE.read_text(encoding="utf-8"))
    assert "UNVERIFIED" in data["_note"]
    assert data["greenhouse"]["verified"] is False


@pytest.mark.parametrize(
    "body,url",
    [
        (CONFIRMATION, CONFIRM_URL),
        (CONFIRMATION, "https://careers.example.com/done"),
        ("<p>We will be in touch.</p>", CONFIRM_URL),  # employer's own message
        ("<form id='application-form' style='display:none'></form>" + CONFIRMATION, JOB_URL),
    ],
)
def test_confirmation_page(ui_page, body, url):  # noqa: F811
    found = classify(ui_page, body, url)
    assert found.signal == PageSignal.CONFIRMED
    assert found.text
    assert found.url == url


@pytest.mark.parametrize(
    "body",
    [
        "<p>Thank you for your interest in this role.</p>" + FORM,
        "<h1>Thank you for applying.</h1>" + FORM,  # form still there
    ],
)
def test_text_before_submission_is_not_confirmation(ui_page, body):  # noqa: F811
    assert classify(ui_page, body).signal == PageSignal.FORM_OPEN


@pytest.mark.parametrize(
    "body,url",
    [
        ("<p>Thank you for your interest.</p>", JOB_URL),
        ("<p>Once your application has been received, we review it.</p>", JOB_URL),
        ("<h1>Page not found</h1>", JOB_URL),
        ("", CONFIRM_URL),
        ("<p>Signed out</p>", "https://example.com/jobs/1?next=/jobs/1/confirmation"),
        ("<div style='display:none'>Thank you for applying.</div><p>Loading</p>", JOB_URL),
        ("<script>var m = '\\nThank you for applying.';</script><p>Hi</p>", JOB_URL),
        (CONFIRMATION + "<div id='x-error'>Something went wrong</div>", CONFIRM_URL),
    ],
)
def test_no_signal(ui_page, body, url):  # noqa: F811
    assert classify(ui_page, body, url).signal == PageSignal.FORM_GONE


def test_form_inside_frame_blocks_confirmation(ui_page):  # noqa: F811
    body = f"<h1>Thank you for applying.</h1><iframe srcdoc='{FORM.replace(chr(39), '')}'></iframe>"
    show(ui_page, body)
    ui_page.frame_locator("iframe").locator("#application-form").wait_for()
    assert ConfirmationDetector().classify(ui_page, "greenhouse").signal == PageSignal.FORM_OPEN


def test_real_application_page_is_not_confirmed(ui_page):  # noqa: F811
    html = load_fixture("greenhouse", "application_page_figma")
    assert "Thank you for applying" in html  # embedded before any submission
    url = "https://job-boards.greenhouse.io/figma/jobs/6238015004"
    assert classify(ui_page, html, url).signal == PageSignal.FORM_OPEN
    ui_page.evaluate("document.querySelector('#application-form').remove()")
    assert ConfirmationDetector().classify(ui_page, "greenhouse").signal == PageSignal.FORM_GONE


def test_validation_error_message(ui_page):  # noqa: F811
    body = FORM.replace(
        "<button", '<p id="first_name-error">First Name is required.</p><button'
    )
    found = classify(ui_page, body)
    assert found.signal == PageSignal.VALIDATION_ERROR
    assert found.text == "First Name is required."


def test_invalid_field_without_message_is_named(ui_page):  # noqa: F811
    body = FORM.replace('id="first_name"', 'id="first_name" aria-invalid="true"')
    found = classify(ui_page, body)
    assert found.signal == PageSignal.VALIDATION_ERROR
    assert found.text == "First Name"


def test_unknown_platform_is_never_confirmed(ui_page):  # noqa: F811
    show(ui_page, CONFIRMATION, CONFIRM_URL)
    assert ConfirmationDetector().classify(ui_page, "other").signal == PageSignal.FORM_GONE


class BrokenPage:
    url = JOB_URL
    frames = property(lambda self: (_ for _ in ()).throw(RuntimeError("navigating")))

    def __init__(self, closed: bool) -> None:
        self.closed = closed

    def is_closed(self) -> bool:
        return self.closed


def test_unreadable_page_is_no_signal_and_closed_page_raises():
    detector = ConfirmationDetector()
    assert detector.classify(BrokenPage(False), "greenhouse").signal == PageSignal.FORM_GONE
    with pytest.raises(RuntimeError):
        detector.classify(BrokenPage(True), "greenhouse")


# --- store -----------------------------------------------------------------


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO application_queue (platform, board_id, external_id, company,"
            " title, apply_url, created_at, updated_at)"
            " VALUES ('greenhouse', 'example', '123', 'Example', 'Role', ?, 'now', 'now')",
            (JOB_URL,),
        )
        conn.execute(
            "INSERT INTO applications (external_id, platform, job_title, company,"
            " apply_url, match_score, status)"
            " VALUES ('123', 'greenhouse', 'Role', 'Example', ?, 0, 'applied')",
            (JOB_URL,),
        )
    return path


@pytest.fixture
def store(db_path, tmp_path):
    return EvidenceStore(db_path, tmp_path / "evidence")


def test_capture_stores_screenshot_and_links_application(ui_page, store, tmp_path):  # noqa: F811
    found = classify(ui_page, CONFIRMATION, CONFIRM_URL)
    saved = store.capture(ui_page, 1, found)
    shot = tmp_path / "evidence" / "1"
    assert [str(p.resolve()) for p in shot.iterdir()] == [saved.screenshot_path]
    assert next(shot.iterdir()).read_bytes().startswith(b"\x89PNG")
    assert Path(saved.screenshot_path).is_absolute()  # routes serve it (#160)
    assert saved.kind == EvidenceKind.CONFIRMATION
    assert saved.url == CONFIRM_URL
    assert "Thank you for applying" in saved.confirmation_text
    assert saved.captured_at
    store.link_application(saved.id, 1)
    assert store.get(saved.id).application_id == 1
    assert store.for_queue(1) == [store.get(saved.id)]


class FakePage:
    def screenshot(self, *, path: str, full_page: bool, timeout: int) -> None:
        with open(path, "wb") as handle:
            handle.write(b"png")


@pytest.mark.parametrize(
    "detection",
    [
        Detection(PageSignal.FORM_GONE, "text"),
        Detection(PageSignal.VALIDATION_ERROR, "text"),
        Detection(PageSignal.CONFIRMED, "  "),
    ],
)
def test_capture_refuses_anything_but_confirmation(store, detection):
    with pytest.raises(ValueError):
        store.capture(FakePage(), 1, detection)
    assert store.for_queue(1) == []


def test_capture_removes_screenshot_when_row_fails(store, tmp_path):
    with pytest.raises(Exception, match="FOREIGN KEY"):
        store.capture(FakePage(), 99, Detection(PageSignal.CONFIRMED, "done"))
    assert list((tmp_path / "evidence" / "99").iterdir()) == []


def test_owner_statement_is_distinct(store):
    saved = store.add_owner_statement(application_id=1, note="by hand")
    assert store.get(saved.id) == saved
    assert saved.kind == EvidenceKind.OWNER_STATEMENT
    assert saved.screenshot_path is None
    with pytest.raises(ValueError):
        store.add_owner_statement()


def test_owner_statement_joins_callers_transaction(store, db_path):
    with pytest.raises(RuntimeError):
        with connect(db_path) as conn:
            store.add_owner_statement(queue_id=1, conn=conn)
            raise RuntimeError("rolled back")
    assert store.for_queue(1) == []


def test_missing_evidence(store):
    with pytest.raises(NotFound):
        store.get(5)
    with pytest.raises(NotFound):
        store.link_application(5, 1)


# Synthetic: no signed-in Workday page has ever been saved.
def test_workday_patterns_are_unverified_and_have_no_error_selectors():
    entry = json.loads(PATTERNS_FILE.read_text(encoding="utf-8"))["workday"]
    assert entry["verified"] is False and "synthetic" in entry["_note"]
    assert entry["error_selectors"] == [] and entry["confirm_url"] == []


@pytest.mark.parametrize("body,signal", [
    ("<main><h2>Thank you for applying</h2></main>", PageSignal.CONFIRMED),
    ("<p>Your application has been submitted.</p>", PageSignal.CONFIRMED),
    ("<ul><li>Role - Your application has been submitted</li></ul>", PageSignal.FORM_GONE),
    ('<div data-automation-id="applyFlowPage">Thank you for applying</div>',
     PageSignal.FORM_OPEN),
    ('<div data-automation-id="applyFlowPage"><p aria-invalid="true">Required</p></div>',
     PageSignal.FORM_OPEN),
    ('<button data-automation-id="bottom-navigation-next-button">Submit</button>',
     PageSignal.FORM_OPEN),
    ('<p>Thank you for applying</p><input type="password">', PageSignal.FORM_OPEN),
])
def test_workday_synthetic_pages(ui_page, body, signal):  # noqa: F811
    url = "https://tenant.wd0.myworkdayjobs.com/site/done"
    page = show(ui_page, body, url)
    assert ConfirmationDetector().classify(page, "workday").signal == signal
