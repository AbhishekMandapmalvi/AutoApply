"""Lever preparer (#179, #180), run in a real browser with every outside request blocked.

NOT EVIDENCE that a real Lever form works. No real Lever page has been saved or
fetched: every page here is written for these tests from Lever's public
documentation (the field table in ``.claude/docs/SPIKE-TASK-032-lever.md``). The
markup, class names, suggestion list and hCaptcha widgets are invented. The tests
prove the filling logic only. Nothing is fetched from jobs.lever.co: the browser's
request is answered locally.
"""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

from types import SimpleNamespace

import pytest

from answers.coverage import LOCATION_QUALIFIER, CoverageService
from answers.legal import LegalApprovals
from answers.matching import Matcher
from answers.models import (
    Category,
    FieldType,
    MatchResult,
    MatchStatus,
    NewAnswer,
    Question,
    QuestionSet,
)
from applyflow.evidence import ConfirmationDetector
from applyflow.models import PageSignal, PrepareOutcome, PrepareRequest, QueueItem
from applyflow.preparers import lever
from core.events import EventBus
from db.answers_store import AnswersStore
from db.coverage_store import CoverageStore
from db.database import Database
from tests.ui_harness import ui_browser

URL = "https://jobs.lever.co/example/abc-123/apply"

# Records every way a form could be sent.
SPY = """
window.__submits = [];
document.addEventListener('submit', e => { window.__submits.push('submit');
  e.preventDefault(); }, true);
document.addEventListener('click', e => {
  if (e.target.closest && e.target.closest('button, input[type=submit]'))
    window.__submits.push('click'); }, true);
document.addEventListener('keydown', e => {
  if (e.key === 'Enter') window.__submits.push('enter'); }, true);
HTMLFormElement.prototype.submit = () => window.__submits.push('submit()');
HTMLFormElement.prototype.requestSubmit = () => window.__submits.push('requestSubmit()');
"""


def _q(label: str, control: str, *, star: bool = False) -> str:
    mark = "<span>✱</span>" if star else ""
    return (f'<li class="application-question"><label><div class="application-label">{label}'
            f'{mark}</div><div class="application-field">{control}</div></label></li>')


def _choices(label: str, kind: str, name: str, options: list[str], *, star: bool = False) -> str:
    mark = "<span>✱</span>" if star else ""
    boxes = "".join(
        f'<li><label><input type="{kind}" name="{name}" value="{o}"><span>{o}</span></label></li>'
        for o in options
    )
    return (f'<li class="application-question"><div class="application-label">{label}{mark}</div>'
            f'<div class="application-field"><ul>{boxes}</ul></div></li>')


def _select(label: str, name: str, options: list[str], *, star: bool = False) -> str:
    items = "".join(f"<option>{o}</option>" for o in options)
    return _q(label, f'<select name="{name}"><option value="">Select...</option>{items}</select>',
              star=star)


AUTH = "Are you legally authorized to work in the United States?"
CONSENT = "I consent to the storage of my application data."
MARKETING = "Contact me about future opportunities."

QUESTIONS = "".join([
    _q("Resume/CV", '<input type="file" name="resume">', star=True),
    _q("Full name", '<input type="text" name="name">', star=True),
    _q("Email", '<input type="email" name="email">', star=True),
    _q("Phone", '<input type="tel" name="phone">'),
    _q("Current location", '<input type="text" name="location" autocomplete="off">'
       '<div class="dropdown-results"></div>', star=True),
    _q("Current company", '<input type="text" name="org">'),
    _q("LinkedIn URL", '<input type="text" name="urls[LinkedIn]">'),
    _q("GitHub URL", '<input type="text" name="urls[GitHub]">'),
    _choices(AUTH, "radio", "cards[a][field0]", ["Yes", "No"], star=True),
    _choices("Which shifts can you work?", "checkbox", "cards[a][field1]",
             ["Days", "Nights", "Weekends"], star=True),
    _select("How did you hear about us?", "cards[a][field2]", ["Friend", "Job board"],
            star=True),
    _q("Why do you want this role?", '<textarea name="cards[a][field3]"></textarea>'),
    _q("Additional information", '<textarea name="comments"></textarea>'),
    '<div class="eeo-survey">' + _select("Gender", "eeo[gender]",
                                         ["Female", "Male", "Decline to self-identify"])
    + "</div>",
    f'<li><label><input type="checkbox" name="consent[store]" required><span>{CONSENT}</span>'
    "</label></li>",
    f'<li><label><input type="checkbox" name="consent[marketing]"><span>{MARKETING}</span>'
    "</label></li>",
])

# A suggestion list under the location box, filled a moment after typing.
SUGGEST = """
const box = document.querySelector('[name=location]');
const list = document.querySelector('.dropdown-results');
const PLACES = ['Springfield, Illinois', 'Springfield, Missouri'];
box.addEventListener('input', () => setTimeout(() => {
  list.innerHTML = '';
  if (!box.value) return;
  for (const place of PLACES.filter(p => p.toLowerCase().startsWith(box.value.toLowerCase()))) {
    const item = document.createElement('div');
    item.textContent = place;
    item.addEventListener('click', () => { box.value = place; list.innerHTML = ''; });
    list.append(item);
  }
}, 50));
"""
# hCaptcha as it loads before any challenge: a hidden frame of no size.
INVISIBLE = ('<div class="h-captcha" data-size="invisible">'
             '<iframe src="https://newassets.hcaptcha.com/x" style="display:none"></iframe></div>')
CHALLENGE = ('<iframe src="https://newassets.hcaptcha.com/challenge" '
             'style="position:fixed;top:50px;left:50px;width:400px;height:500px"></iframe>')


def form_page(questions: str = QUESTIONS, *, script: str = SUGGEST, extra: str = "") -> str:
    return (f'<!DOCTYPE html><meta charset="utf-8"><title>Apply</title>'
            f'<form id="application-form"><ul>{questions}</ul>{extra}'
            '<button type="submit">Submit application</button></form>'
            f"<script>{script}</script>")


class Served:
    """Answer the page's own URL locally; abort and record every other request."""

    def __init__(self, page, body: str, url: str = URL) -> None:
        self.page = page
        self.requested: list[str] = []

        def handle(route):
            self.requested.append(route.request.url)
            if route.request.url == url:
                route.fulfill(body=body, content_type="text/html; charset=utf-8")
            else:
                route.abort()

        page.context.route("**/*", handle)
        page.add_init_script(SPY)

    def assert_never_submitted(self) -> None:
        assert self.page.evaluate("window.__submits || []") == []
        assert [u for u in self.requested if "jobs.lever.co" in u] == [URL]
        assert self.page.url == URL


class Stored:
    """Fake matcher, keyed by field name, or by label for alternative wordings."""

    def __init__(self, values: dict, approved: tuple[str, ...] = ()) -> None:
        self.values = values
        self.approved = approved
        self.asked: dict[str, Question] = {}
        self.legal_seen: list[str] = []

    def resolve(self, question: Question) -> MatchResult:
        self.asked[question.field_name] = question
        for key in (question.field_name, question.label):
            if key in self.values:
                return MatchResult(MatchStatus.FILLED, "exact", 1.0, self.values[key])
        return MatchResult(MatchStatus.NEEDS_ANSWER, "none")

    def is_approved(self, text: str) -> bool:
        self.legal_seen.append(text)
        return text in self.approved


ANSWERS = {
    "first_name": "Jane",
    "last_name": "Doe",
    "email": "jane@example.com",
    "phone": "5550100",
    "location": "Springfield, Illinois",
    "org": "Example Ltd",
    "LinkedIn Profile": "https://linkedin.com/in/example",  # the imported wording
    "github_url": "https://github.com/example",
    "cards[a][field0]": "Yes",
    "cards[a][field1]": ["Days", "Weekends"],
    "cards[a][field2]": "Job board",
    "cards[a][field3]": "First line.\nSecond line.",
    "comments": "None.",
    "eeo[gender]": "Decline to self-identify",
}


@pytest.fixture
def browser_page(ui_browser):
    context = ui_browser.new_context()
    page = context.new_page()
    page.set_default_timeout(10_000)
    yield page
    context.close()


@pytest.fixture
def resume(tmp_path):
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return path


def _item(**changes) -> QueueItem:
    values = {
        "posting_id": 1, "company_id": 1, "platform": "lever", "board_id": "example",
        "external_id": "abc-123", "company": "Example", "title": "Role",
        "apply_url": URL, "id": 1,
    }
    return QueueItem(**{**values, **changes})


def _preparer(option_timeout_ms: int = 15_000):
    preparer = lever.create_preparer()
    preparer.action_timeout_ms = 15_000
    preparer.form_timeout_ms = 1_000
    preparer.settle_timeout_ms = 10_000
    preparer.option_timeout_ms = option_timeout_ms
    preparer.resume_wait_ms = 200
    return preparer


def _prepare(page, resume, stored: Stored, questions=None, is_allowed=lambda url: True,
             option_timeout_ms: int = 15_000):
    request = PrepareRequest(
        item=_item(), url=URL, resume_path=resume, resolve=stored.resolve,
        is_approved=stored.is_approved, is_allowed=is_allowed, questions=questions,
    )
    return _preparer(option_timeout_ms).prepare(page, request)


def _value(page, name: str) -> str:
    return page.locator(f'[name="{name}"]').input_value()


def _checked(page) -> list[str]:
    return page.evaluate("[...document.querySelectorAll('input:checked')].map(e => e.value)")


# -- filling ------------------------------------------------------------------

def test_fills_every_documented_field_and_never_submits(browser_page, resume):
    served = Served(browser_page, form_page(extra=INVISIBLE))
    stored = Stored(ANSWERS, approved=(CONSENT,))

    result = _prepare(browser_page, resume, stored)

    assert result.outcome == PrepareOutcome.READY, (result.unfilled_required,
                                                    result.reason_detail)
    assert browser_page.locator("[name=resume]").evaluate("e => e.files[0].name") == "resume.pdf"
    assert _value(browser_page, "name") == "Jane Doe"
    assert _value(browser_page, "email") == "jane@example.com"
    assert _value(browser_page, "location") == "Springfield, Illinois"
    assert _value(browser_page, "urls[LinkedIn]") == "https://linkedin.com/in/example"
    assert _value(browser_page, "urls[GitHub]") == "https://github.com/example"
    assert _value(browser_page, "cards[a][field2]") == "Job board"
    assert _value(browser_page, "cards[a][field3]") == "First line.\nSecond line."
    assert _value(browser_page, "eeo[gender]") == "Decline to self-identify"
    assert _checked(browser_page) == ["Yes", "Days", "Weekends", "on"]
    assert not browser_page.locator('[name="consent[marketing]"]').is_checked()
    assert stored.legal_seen == [CONSENT]  # only the required legal text is asked about
    assert result.human_check == "hcaptcha"  # seen, not in the way, not touched
    assert result.submit_selector is None
    assert result.reason_detail is None
    assert result.filled[:3] == ("resume", "name", "email")
    served.assert_never_submitted()


def test_returns_the_questions_it_found(browser_page, resume):
    served = Served(browser_page, form_page())

    result = _prepare(browser_page, resume, Stored({}), option_timeout_ms=300)

    found = {q.field_name: q for q in result.discovered}
    assert list(found)[:8] == ["resume", "name", "email", "phone", "location", "org",
                               "linkedin_url", "github_url"]
    auth = found["cards[a][field0]"]
    assert (auth.label, auth.field_type, auth.required, auth.category) == (
        AUTH, FieldType.SINGLE_SELECT, True, Category.ELIGIBILITY)
    assert [o.label for o in auth.options] == ["Yes", "No"]
    assert found["cards[a][field1]"].field_type == FieldType.MULTI_SELECT
    assert [o.label for o in found["cards[a][field2]"].options] == ["Friend", "Job board"]
    assert found["eeo[gender]"].category == Category.DEMOGRAPHIC
    assert found["consent[store]"].category == Category.LEGAL
    assert found["consent[marketing]"].field_type == FieldType.BOOLEAN
    assert not found["phone"].required and found["email"].required
    # Nothing was stored: nothing chosen or typed, and every required field reported.
    assert result.filled == ("resume",)
    assert _checked(browser_page) == []
    assert _value(browser_page, "name") == ""
    assert {q.field_name for q in result.unfilled_required} == {
        "name", "email", "location", "cards[a][field0]", "cards[a][field1]",
        "cards[a][field2]", "consent[store]",
    }
    assert result.outcome == PrepareOutcome.INCOMPLETE
    served.assert_never_submitted()


def test_half_a_name_and_an_unoffered_choice_are_not_guessed(browser_page, resume):
    served = Served(browser_page, form_page())
    answers = {**ANSWERS, "cards[a][field2]": "Newspaper",
               "cards[a][field1]": ["Days", "Holidays"], "location": "Springfield"}
    del answers["last_name"]

    result = _prepare(browser_page, resume, Stored(answers), option_timeout_ms=600)

    assert _value(browser_page, "name") == ""
    assert _value(browser_page, "location") == ""  # two suggestions: ambiguous
    assert _value(browser_page, "cards[a][field2]") == ""
    assert "Days" not in _checked(browser_page)
    assert {q.field_name for q in result.unfilled_required} >= {
        "name", "location", "cards[a][field1]", "cards[a][field2]", "consent[store]",
    }
    served.assert_never_submitted()


def test_unrecognised_and_unlabelled_controls_stay_empty(browser_page, resume):
    extra = (_q("Pick a colour", '<input type="color" name="colour">', star=True)
             + '<li><input type="text" name="mystery"></li>'
             + '<li><input type="text" name="comments"></li>')
    served = Served(browser_page, form_page(QUESTIONS + extra))
    stored = Stored({**ANSWERS, "mystery": "x", "colour": "#ff0000"}, approved=(CONSENT,))

    result = _prepare(browser_page, resume, stored)

    found = {q.field_name: q for q in result.discovered}
    assert found["mystery"].field_type == FieldType.UNSUPPORTED
    assert found["colour"].field_type == FieldType.UNSUPPORTED
    assert found["comments#2"].label == "Additional information"  # name as fallback
    assert _value(browser_page, "mystery") == ""
    assert [q.field_name for q in result.unfilled_required] == ["colour"]
    served.assert_never_submitted()


def test_values_the_resume_parser_overwrites_are_filled_again(browser_page, resume):
    parser = SUGGEST + """
    document.querySelector('[name=resume]').addEventListener('change', () =>
      setTimeout(() => { document.querySelector('[name=name]').value = 'From Resume'; }, 50));
    document.querySelector('[name=org]').addEventListener('input', function () {
      this.value = this.value.toUpperCase(); });
    """
    served = Served(browser_page, form_page(script=parser))

    result = _prepare(browser_page, resume, Stored(ANSWERS, approved=(CONSENT,)))

    assert _value(browser_page, "name") == "Jane Doe"
    assert result.reason_detail == "readback_mismatch: org"
    assert "org" not in result.filled
    served.assert_never_submitted()


def test_listed_questions_ask_with_the_saved_location_wording(browser_page, resume):
    label = "Are you authorized to work in the country of this role?"
    page = form_page(_choices(label, "radio", "cards[b][field0]", ["Yes", "No"], star=True)
                     + _q("Email", '<input type="email" name="email">'))
    served = Served(browser_page, page)
    qualified = f"{label}{LOCATION_QUALIFIER}Berlin)"
    saved = QuestionSet("lever", "example", "abc-123", (
        Question("cards[b][field0]", qualified, FieldType.SINGLE_SELECT, True,
                 Category.ELIGIBILITY),
        Question("cards[b][field9]", "Gone from the page", FieldType.TEXT, True),
    ))
    stored = Stored({"cards[b][field0]": "Yes"})

    result = _prepare(browser_page, resume, stored, saved)

    assert stored.asked["cards[b][field0]"].label == qualified
    assert _checked(browser_page) == ["Yes"]
    assert [q.field_name for q in result.unfilled_required] == ["cards[b][field9]"]
    assert [q.field_name for q in result.discovered] == ["email"]
    served.assert_never_submitted()


# -- human checks and failures ------------------------------------------------

def test_a_visible_challenge_leaves_the_form_untouched(browser_page, resume):
    served = Served(browser_page, form_page(extra=CHALLENGE))
    stored = Stored(ANSWERS)

    result = _prepare(browser_page, resume, stored)

    assert (result.outcome, result.human_check) == (PrepareOutcome.HUMAN_CHECK, "hcaptcha")
    assert stored.asked == {}
    assert _value(browser_page, "email") == ""
    assert browser_page.locator("[name=resume]").evaluate("e => e.files.length") == 0
    served.assert_never_submitted()


def test_a_challenge_that_appears_while_filling_stops_filling(browser_page, resume):
    pop = SUGGEST + """
    document.querySelector('[name=email]').addEventListener('input', () => {
      document.body.insertAdjacentHTML('beforeend', `""" + CHALLENGE + """`); }, {once: true});
    """
    served = Served(browser_page, form_page(script=pop))

    result = _prepare(browser_page, resume, Stored(ANSWERS))

    assert result.outcome == PrepareOutcome.HUMAN_CHECK
    assert _value(browser_page, "email") == "jane@example.com"
    assert _value(browser_page, "org") == ""
    assert _checked(browser_page) == []
    served.assert_never_submitted()


def test_a_control_the_check_keeps_blocked_is_reported(browser_page, resume):
    block = "document.querySelector('[name=location]').disabled = true;"
    served = Served(browser_page, form_page(script=block, extra=INVISIBLE))

    result = _prepare(browser_page, resume, Stored(ANSWERS))

    assert result.outcome == PrepareOutcome.HUMAN_CHECK
    served.assert_never_submitted()


def test_no_form_and_refused_redirects(browser_page, resume):
    served = Served(browser_page, "<p>Nothing here</p>")
    result = _prepare(browser_page, resume, Stored({}))
    assert (result.outcome, result.reason_detail) == (PrepareOutcome.FAILED, "form_not_found")

    result = _prepare(browser_page, resume, Stored({}), is_allowed=lambda url: False)
    assert result.reason_code == "disallowed_by_rules"
    assert served.page.url == URL


def test_form_urls():
    urls = lever.create_preparer().form_urls
    assert urls(_item()) == [URL]
    assert urls(_item(apply_url="https://jobs.lever.co/example/abc-123")) == [URL]
    assert urls(_item(apply_url="https://jobs.eu.lever.co/example/abc-123/apply")) == []
    assert urls(_item(apply_url="http://jobs.lever.co/example/abc-123/apply")) == []
    assert urls(_item(apply_url="")) == []


# -- coverage from the page's questions (#180) --------------------------------

def test_discovered_questions_give_coverage_and_gaps(browser_page, resume, tmp_path):
    """Saving discovered questions is #177's part; the reader here is a stand-in."""
    Served(browser_page, form_page())
    found = _prepare(browser_page, resume, Stored({}), option_timeout_ms=300).discovered
    questions = QuestionSet("lever", "example", "abc-123", found)
    db = tmp_path / "t.db"
    Database(db)
    answers = AnswersStore(db)
    for label, value in (("Full name", "Jane Doe"), ("Email", "jane@example.com"),
                         ("Current location", "Springfield, Illinois")):
        answers.add(NewAnswer("profile", label, value, "text", Category.GENERAL))
    record = SimpleNamespace(platform="lever", board_id="example", posting_id="abc-123",
                             location="Springfield", updated_at="v1")
    posting = SimpleNamespace(id=1, record=record, company_name="Example", first_seen_at="v1")
    store = CoverageStore(db)
    store.save_questions = lambda *args: None  # no posting row in this database
    store.get_questions = lambda *args: None
    store.save = lambda coverage: None
    coverage = CoverageService(
        SimpleNamespace(get=lambda posting_id: posting), store,
        {"lever": SimpleNamespace(fetch=lambda *args: questions)}, answers, Matcher(),
        LegalApprovals(db, EventBus()), SimpleNamespace(available=lambda: True), EventBus(),
    )

    result = coverage.refresh_posting(1)

    assert result.status == "gaps"
    assert (result.required_total, result.required_filled) == (8, 4)
    assert [g.field_name for g in result.gaps] == [
        "cards[a][field0]", "cards[a][field1]", "cards[a][field2]",
    ]
    assert len(result.legal_pending) == 1  # the required consent


# -- confirmation patterns ----------------------------------------------------

@pytest.mark.parametrize("body,url,signal", [
    ("<h3>Application submitted!</h3>", URL, PageSignal.CONFIRMED),
    ("<p>We will be in touch.</p>", URL.replace("/apply", "/thanks"), PageSignal.CONFIRMED),
    (form_page(script=""), URL, PageSignal.FORM_OPEN),
    (form_page(script="", extra='<p class="error-message">Enter an email</p>'), URL,
     PageSignal.VALIDATION_ERROR),
])
def test_confirmation_patterns(browser_page, body, url, signal):
    Served(browser_page, body, url)
    browser_page.goto(url)
    assert ConfirmationDetector().classify(browser_page, "lever").signal == signal
