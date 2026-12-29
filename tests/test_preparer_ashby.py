"""Ashby preparer (#177), run in a real browser with every outside request blocked.

Every form here is WRITTEN FOR THE TESTS from Ashby's documented class hooks
(see ``tests/ashby_pages.py``). No rendered Ashby form has been saved, so none of this
shows that the control markup is right. The one saved real page is the server's response,
which holds no form.
"""

# ruff: noqa: F811  (imported fixtures are used as parameters)

from __future__ import annotations

import pytest

from answers.models import MatchResult, MatchStatus, Question
from applyflow.models import PrepareOutcome, PrepareRequest, QueueItem
from applyflow.preparers import ashby
from tests.ashby_pages import (
    YES_NO_BUTTONS,
    choices,
    combobox,
    entry,
    page,
    text_input,
)
from tests.real_fixtures import load_fixture
from tests.ui_harness import ui_browser  # noqa: F401

URL = "https://jobs.ashbyhq.com/example/abc/application"

# Records every button click and every way a form could be sent.
SPY = """
window.__submits = [];
document.addEventListener('click', e => {
  if (e.target.closest && e.target.closest('button, input[type=submit]'))
    window.__submits.push('click:' + e.target.textContent); }, true);
document.addEventListener('keydown', e => {
  if (e.key === 'Enter') window.__submits.push('enter'); }, true);
document.addEventListener('submit', e => { window.__submits.push('submit');
  e.preventDefault(); }, true);
"""


class Served:
    def __init__(self, browser_page, body: str) -> None:
        self.page = browser_page
        self.requested: list[str] = []

        def handle(route):
            self.requested.append(route.request.url)
            if route.request.url == URL:
                route.fulfill(body=body, content_type="text/html; charset=utf-8")
            else:
                route.abort()

        browser_page.context.route("**/*", handle)
        browser_page.add_init_script(SPY)

    def assert_never_submitted(self) -> None:
        assert self.page.evaluate("window.__submits || []") == []
        assert self.page.url == URL
        autofill = self.page.locator("#autofill-file")
        if autofill.count():
            assert autofill.evaluate("e => e.files.length") == 0


class Stored:
    """Fake matcher and legal approvals, keyed by field name."""

    def __init__(self, values: dict, approved: tuple[str, ...] = ()) -> None:
        self.values = values
        self.approved = approved
        self.asked: dict[str, Question] = {}
        self.legal_seen: list[str] = []

    def resolve(self, question: Question) -> MatchResult:
        self.asked[question.field_name] = question
        if question.field_name not in self.values:
            return MatchResult(MatchStatus.NEEDS_ANSWER, "none")
        return MatchResult(MatchStatus.FILLED, "exact", 1.0, self.values[question.field_name])

    def is_approved(self, text: str) -> bool:
        self.legal_seen.append(text)
        return any(text.startswith(label) for label in self.approved)


@pytest.fixture
def browser_page(ui_browser):
    context = ui_browser.new_context()
    opened = context.new_page()
    opened.set_default_timeout(10_000)
    yield opened
    context.close()


@pytest.fixture
def resume(tmp_path):
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return path


def _item(**changes) -> QueueItem:
    values = {
        "posting_id": 1, "company_id": 1, "platform": "ashby", "board_id": "example",
        "external_id": "abc", "company": "Example", "title": "Role", "apply_url": URL, "id": 1,
    }
    return QueueItem(**{**values, **changes})


def _prepare(browser_page, resume, stored, questions=None, is_allowed=lambda url: True):
    preparer = ashby.create_preparer()
    preparer.action_timeout_ms = 15_000
    preparer.form_timeout_ms = 3_000
    preparer.settle_timeout_ms = 10_000
    preparer.option_timeout_ms = 3_000
    request = PrepareRequest(
        item=_item(), url=URL, resume_path=resume, resolve=stored.resolve,
        is_approved=stored.is_approved, is_allowed=is_allowed, questions=questions,
    )
    return preparer.prepare(browser_page, request)


def every_type() -> str:
    return page(
        entry("Name", text_input("_systemfield_name")),
        entry("Email", text_input("_systemfield_email", "email")),
        entry("Phone", text_input("q-phone", "tel")),
        entry("Resume", '<input type="file" id="_systemfield_resume">'
                        "<button type=button>Upload File</button>"),
        entry("Why us?", "<textarea id='q-why'></textarea>"),
        entry("Years", text_input("q-years", "number")),
        entry("Start date", text_input("q-start", "date")),
        entry("Pick one", choices("q-one", ["Red", "Blue"]), path="q-one"),
        entry("Pick many", choices("q-many", ["A", "B", "C"], "checkbox"), path="q-many"),
        entry("Drop down", "<select id='q-drop'><option value=''>Select</option>"
                           "<option>Low</option><option>High</option></select>"),
        entry("Location", combobox("q-place", ["Springfield, Illinois", "Shelbyville"])),
        entry("Relocate", "<input type='checkbox' id='q-move'>"),
    )


ANSWERS = {
    "_systemfield_name": "Jane Doe", "email": "jane@example.com", "q-phone": "5550100",
    "q-why": "First line.\nSecond line.", "q-years": 5, "q-start": "2027-01-05",
    "q-one": "Blue", "q-many": ["A", "C"], "q-drop": "High",
    "q-place": "Springfield, Illinois", "q-move": True,
}


def test_fills_every_type_and_stops_before_submit(browser_page, resume):
    served = Served(browser_page, every_type())

    result = _prepare(browser_page, resume, Stored(ANSWERS))

    assert result.outcome == PrepareOutcome.READY, (result.unfilled_required,
                                                   result.reason_detail)
    assert set(result.filled) == set(ANSWERS) | {"_systemfield_resume"}
    assert result.reason_detail is None
    value = browser_page.locator
    assert value("#_systemfield_email").input_value() == "jane@example.com"
    assert value("#q-why").input_value() == ANSWERS["q-why"]
    assert value("#q-years").input_value() == "5"
    assert value("#q-place").input_value() == "Springfield, Illinois"
    assert value("#q-drop").input_value() == "High"
    assert value("#q-one-1").is_checked() and not value("#q-one-0").is_checked()
    assert [value(f"#q-many-{i}").is_checked() for i in range(3)] == [True, False, True]
    assert value("#q-move").is_checked()
    assert value("#_systemfield_resume").evaluate("e => e.files[0].name") == "resume.pdf"
    assert result.submit_selector is None
    assert result.human_check == "recaptcha"  # always named: no unattended submit
    served.assert_never_submitted()


def test_buttons_and_unknown_controls_are_left_to_the_owner(browser_page, resume):
    served = Served(browser_page, page(
        entry("Authorized?", YES_NO_BUTTONS, path="q-yesno"),
        entry("Range", "<input type='text' id='a'><input type='text' id='b'>", path="q-range"),
        entry("Cover letter", '<input type="file" id="q-cover">'),
    ))
    stored = Stored({"q-yesno": True, "q-range": "1"})

    result = _prepare(browser_page, resume, stored)

    assert result.outcome == PrepareOutcome.INCOMPLETE
    assert {q.field_name for q in result.unfilled_required} == {"q-yesno", "q-range", "q-cover"}
    assert browser_page.locator("#q-cover").evaluate("e => e.files.length") == 0
    assert stored.asked == {}
    served.assert_never_submitted()


@pytest.mark.parametrize("approve", [True, False])
def test_consent_is_ticked_only_when_its_exact_text_is_approved(browser_page, resume, approve):
    box = ("<input type='checkbox' id='q-consent'>"
           "<label for='q-consent'>I agree to the privacy notice.</label>")
    served = Served(browser_page, page(entry("Consent", box)))
    stored = Stored({"q-consent": True}, approved=("Consent",) if approve else ())

    result = _prepare(browser_page, resume, stored)

    assert stored.legal_seen == ["Consent\nI agree to the privacy notice."]
    assert browser_page.locator("#q-consent").is_checked() is approve
    assert (result.outcome == PrepareOutcome.READY) is approve
    assert stored.asked == {}
    served.assert_never_submitted()


def test_a_value_the_page_changes_is_reported(browser_page, resume):
    mangle = ("<script>document.getElementById('q-a').addEventListener('input', function () "
              "{ this.value = this.value.toUpperCase(); });</script>")
    served = Served(browser_page, page(entry("A", text_input("q-a")), after=mangle))

    result = _prepare(browser_page, resume, Stored({"q-a": "word"}))

    assert result.reason_detail == "readback_mismatch: q-a"
    assert result.outcome == PrepareOutcome.INCOMPLETE and result.filled == ()
    served.assert_never_submitted()


def test_ambiguous_suggestions_leave_the_combobox_empty(browser_page, resume):
    served = Served(browser_page, page(
        entry("Location", combobox("q-place", ["Springfield, A", "Springfield, B"]))))

    result = _prepare(browser_page, resume, Stored({"q-place": "Springfield"}))

    assert result.filled == ()
    assert browser_page.locator("#q-place").input_value() == ""
    served.assert_never_submitted()


def test_a_question_revealed_by_an_answer_is_filled(browser_page, resume):
    reveal = ("<script>document.getElementById('q-one-0').addEventListener('change', () => "
              "document.querySelector('.ashby-application-form-section-container')"
              f".insertAdjacentHTML('beforeend', `{entry('More', text_input('q-more'))}`));"
              "</script>")
    served = Served(browser_page, page(
        entry("One", choices("q-one", ["Yes", "No"]), path="q-one"), after=reveal))

    result = _prepare(browser_page, resume, Stored({"q-one": "Yes", "q-more": "x"}))

    assert set(result.filled) == {"q-one", "q-more"}
    served.assert_never_submitted()


BADGE = '<iframe src="https://www.recaptcha.net/recaptcha/anchor" width="256" height="60"></iframe>'
OVERLAY = ('<div style="position:fixed;inset:0;background:#000">'
           '<iframe src="https://www.google.com/recaptcha/api2/bframe" width="400" '
           'height="580"></iframe></div>')


def test_a_visible_challenge_stops_and_is_left_alone(browser_page, resume):
    served = Served(browser_page, page(entry("A", text_input("q-a")), after=OVERLAY))
    stored = Stored({"q-a": "x"})

    result = _prepare(browser_page, resume, stored)

    assert result.outcome == PrepareOutcome.HUMAN_CHECK
    assert result.human_check == "recaptcha" and stored.asked == {}
    served.assert_never_submitted()


def test_a_badge_does_not_stop_filling(browser_page, resume):
    served = Served(browser_page, page(entry("A", text_input("q-a")), after=BADGE))

    result = _prepare(browser_page, resume, Stored({"q-a": "x"}))

    assert result.outcome == PrepareOutcome.READY and result.human_check == "recaptcha"
    served.assert_never_submitted()


@pytest.mark.parametrize(("body", "outcome", "detail"), [
    (load_fixture("ashby", "application_page_linear"), PrepareOutcome.FAILED, "form_not_found"),
    ('<form><input type="password"></form>', PrepareOutcome.SIGN_IN_REQUIRED, None),
], ids=["real server response", "sign-in"])
def test_page_without_a_form(browser_page, resume, body, outcome, detail):
    """The first is the real server response: without its scripts there is no form."""
    served = Served(browser_page, body)

    result = _prepare(browser_page, resume, Stored({}))

    assert (result.outcome, result.reason_detail) == (outcome, detail)
    served.assert_never_submitted()


def test_a_refused_redirect_is_not_filled(browser_page, resume):
    Served(browser_page, every_type())
    stored = Stored(ANSWERS)

    result = _prepare(browser_page, resume, stored, is_allowed=lambda url: False)

    assert result.reason_code == "disallowed_by_rules" and stored.asked == {}


def test_navigation_failure(browser_page, resume):
    browser_page.context.route("**/*", lambda route: route.abort())

    result = _prepare(browser_page, resume, Stored({}))

    assert result.reason_detail == "navigation_failed"


def test_form_urls():
    preparer = ashby.create_preparer()
    assert preparer.form_urls(_item()) == [URL]
    other = _item(board_id="a b", external_id="1", apply_url="javascript:x")
    assert preparer.form_urls(other) == ["https://jobs.ashbyhq.com/a%20b/1/application"]
