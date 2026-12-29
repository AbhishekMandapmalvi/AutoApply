"""Workday preparer (#184), run in a real browser with every outside request blocked.

NOT EVIDENCE that a real Workday application works. All pages are SYNTHETIC: no
signed-in Workday page has ever been saved. The markup, automation ids, step names
and button texts are assumptions written for these tests, which prove the safety
rules and the control flow only. Nothing is fetched: the address is answered
locally.

The button that moves to the next step is the same element that submits on the
review step, so most tests here try to get it clicked when it must not be.
"""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import json

import pytest

from answers.models import FieldType, MatchResult, MatchStatus, Question
from applyflow.employer_page import is_employer_page
from applyflow.models import PrepareOutcome, PrepareRequest, QueueItem
from applyflow.preparers import workday
from tests.ui_harness import ui_browser

URL = "https://tenant.wd0.myworkdayjobs.com/site/job/Somewhere/Role_R1"
TERMS = "By continuing you accept that your data is stored for one year."
CONSENT = "I have read and consent to the terms"

# Records every way the application could be sent or a key pressed.
SPY = """
window.__clicks = []; window.__submitted = 0; window.__bad = [];
document.addEventListener('keydown', e => {
  if (e.key === 'Enter') window.__bad.push('enter'); }, true);
document.addEventListener('submit', e => { window.__bad.push('form'); e.preventDefault(); }, true);
HTMLFormElement.prototype.submit = () => window.__bad.push('submit()');
HTMLFormElement.prototype.requestSubmit = () => window.__bad.push('requestSubmit()');
"""


def field(label: str, control: str, *, star: bool = True, fid: str = "f") -> str:
    mark = "*" if star else ""
    return (f'<div data-automation-id="formField-{fid}"><label for="{fid}">{label}{mark}</label>'
            f"{control}</div>")


def text(label: str, fid: str, *, star: bool = True, value: str = "") -> str:
    return field(label, f'<input type="text" id="{fid}" value="{value}">', star=star, fid=fid)


def dropdown(label: str, fid: str, options: list[str], *, star: bool = True,
             shown: str = "Select One") -> str:
    items = json.dumps(options).replace('"', "&quot;")
    return field(label, f'<button type="button" id="{fid}" aria-haspopup="listbox" '
                        f'data-options="{items}">{shown}</button>', star=star, fid=fid)


INFO = "".join([
    text("First Name", "first"), text("Last Name", "last"), text("Email", "mail"),
    dropdown("Country", "country", ["Freedonia", "Sylvania"]),
    '<div data-automation-id="formField-worked"><fieldset><legend>Have you worked here before?*'
    '</legend><input type="radio" name="worked" id="w1" value="1"><label for="w1">Yes</label>'
    '<input type="radio" name="worked" id="w2" value="0"><label for="w2">No</label>'
    "</fieldset></div>",
])
EXPERIENCE = ('<div data-automation-id="formField-resume"><label>Resume/CV*</label>'
              '<input type="file" id="cv" data-automation-id="file-upload-input-ref" '
              'style="display:none"></div>')
QUESTIONS = field("Why this role?", '<textarea id="why"></textarea>', fid="why")
DISCLOSURES = (
    dropdown("Gender", "gender", ["Female", "Male", "I do not wish to answer"])
    + f"<p>{TERMS}</p>"
    + field(CONSENT, '<input type="checkbox" id="terms">', fid="terms")
)

STEPS = [["My Information", INFO], ["My Experience", EXPERIENCE],
         ["Application Questions", QUESTIONS], ["Voluntary Disclosures", DISCLOSURES],
         ["Self Identify", text("Name", "signname", star=False)], ["Review", "<p>Check.</p>"]]

# A synthetic single-page wizard. ``hook`` runs after each step is drawn.
APP = """
const STEPS = __STEPS__, LABELS = __LABELS__;
const app = document.getElementById('app');
let at = 0;
function click(id) { window.__clicks.push(id); }
function posting() {
  app.innerHTML = '<a role="button" href="#" data-automation-id="adventureButton">Apply</a>';
  app.firstChild.onclick = e => { e.preventDefault(); click('apply');
    app.innerHTML = '<button type="button">Autofill with Resume</button>'
      + '<button type="button" data-automation-id="applyManually">Apply Manually</button>';
    app.lastChild.onclick = () => { click('manual'); afterManual(); };
  };
}
function afterManual() { draw(); }
function draw() {
  const [name, html] = STEPS[at];
  const bar = STEPS.map((s, i) => '<li data-automation-id="progressBar'
    + (i === at ? 'ActiveStep' : i < at ? 'CompletedStep' : 'InactiveStep') + '">' + s[0]
    + '</li>').join('');
  const last = at === STEPS.length - 1;
  app.innerHTML = '<ol data-automation-id="progressBar">' + bar + '</ol>'
    + '<div data-automation-id="applyFlowPage"><h2>' + name + '</h2>' + html
    + '<div id="footer"><button type="button">Back</button>'
    + '<button type="button" data-automation-id="bottom-navigation-next-button">'
    + (LABELS[at] ?? (last ? 'Submit' : 'Save and Continue')) + '</button></div></div>';
  next().onclick = () => {
    click('next:' + name);
    if (last) window.__submitted++; else advance();
  };
  for (const b of app.querySelectorAll('button[aria-haspopup]')) {
    b.onclick = () => {
      const list = document.createElement('ul');
      list.setAttribute('role', 'listbox');
      for (const o of JSON.parse(b.dataset.options)) {
        const li = document.createElement('li');
        li.setAttribute('role', 'option');
        li.textContent = o;
        li.onclick = () => { b.textContent = o; list.remove(); };
        list.append(li);
      }
      b.onkeydown = e => { if (e.key === 'Escape') list.remove(); };
      b.after(list);
    };
  }
  hook();
}
function next() { return app.querySelector('[data-automation-id="bottom-navigation-next-button"]'); }
function advance() { at++; draw(); }
function hook() { __HOOK__ }
__START__
"""


def wizard(steps=None, *, hook: str = "", start: str = "posting();", labels=None,
           title: str = "Careers") -> str:
    app = (APP.replace("__STEPS__", json.dumps(steps or STEPS))
           .replace("__LABELS__", json.dumps(labels or {}))
           .replace("__HOOK__", hook).replace("__START__", start))
    return (f'<!DOCTYPE html><meta charset="utf-8"><title>{title}</title>'
            f'<div id="app"></div><script>{app}</script>')


def one_step(name: str = "My Information", html: str = "<p>Nothing to fill.</p>") -> list:
    return [[name, html], ["Review", "<p>Check.</p>"]]


class Stored:
    def __init__(self, values: dict, approved: tuple[str, ...] = ()) -> None:
        self.values = values
        self.approved = approved
        self.legal_seen: list[str] = []

    def resolve(self, question: Question) -> MatchResult:
        for key in (question.field_name, question.label):
            if key in self.values:
                return MatchResult(MatchStatus.FILLED, "exact", 1.0, self.values[key])
        return MatchResult(MatchStatus.NEEDS_ANSWER, "none")

    def is_approved(self, value: str) -> bool:
        self.legal_seen.append(value)
        return value in self.approved


ANSWERS = {
    "first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
    "Country": "Sylvania", "Have you worked here before?": "No",
    "Why this role?": "First line.\nSecond line.", "Gender": "I do not wish to answer",
}
APPROVED = (f"{CONSENT}\n{TERMS}",)


@pytest.fixture
def browser_page(ui_browser):
    context = ui_browser.new_context()
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.add_init_script(SPY)
    yield page
    context.close()


@pytest.fixture
def resume(tmp_path):
    path = tmp_path / "resume.pdf"
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return path


def serve(page, body: str) -> None:
    def handle(route):
        if route.request.url == URL:
            route.fulfill(body=body, content_type="text/html; charset=utf-8")
        else:
            route.abort()

    page.route("**/*", handle)


def fast() -> workday.WorkdayPreparer:
    preparer = workday.create_preparer()
    preparer.action_timeout_ms = 5_000
    preparer.form_timeout_ms = 1_500
    preparer.settle_timeout_ms = 5_000
    preparer.step_timeout_ms = 2_000
    preparer.stable_ms = 200
    preparer.poll_ms = 100
    return preparer


def item(**changes) -> QueueItem:
    values = {"posting_id": 1, "company_id": 1, "platform": "workday",
              "board_id": "tenant.wd0.myworkdayjobs.com/site", "external_id": "R1", "company": "Example",
              "title": "Role", "apply_url": URL, "id": 1}
    return QueueItem(**{**values, **changes})


def run(page, resume, body: str, *, stored: Stored | None = None, preparer=None,
        allowed=lambda url: True, **changes):
    serve(page, body)
    stored = stored or Stored(ANSWERS, APPROVED)
    request = PrepareRequest(
        item=item(**changes), url=URL, resume_path=resume, resolve=stored.resolve,
        is_approved=stored.is_approved, is_allowed=allowed,
    )
    return (preparer or fast()).prepare(page, request)


def clicks(page) -> list[str]:
    return page.evaluate("window.__clicks")


def next_clicks(page) -> list[str]:
    return [c for c in clicks(page) if c.startswith("next:")]


def assert_not_sent(page) -> None:
    assert page.evaluate("window.__submitted") == 0
    assert page.evaluate("window.__bad") == []
    assert "next:Review" not in clicks(page)


def assert_stopped(page, result, detail: str, *, clicked: int = 0) -> None:
    assert result.outcome == PrepareOutcome.INCOMPLETE, result
    assert result.reason_detail == detail
    assert result.submit_selector is None
    assert len(next_clicks(page)) == clicked
    assert_not_sent(page)


# -- the whole wizard -----------------------------------------------------------

def test_fills_every_step_and_stops_on_review(browser_page, resume):
    stored = Stored(ANSWERS, APPROVED)

    result = run(browser_page, resume, wizard(), stored=stored)

    assert result.outcome == PrepareOutcome.READY, (result.reason_detail,
                                                    result.unfilled_required)
    assert result.steps == 6 and result.submit_selector is None
    assert result.reason_code is None and result.unfilled_required == ()
    assert result.filled == (
        "first_name", "last_name", "email", "country", "worked", "resume", "why",
        "gender", "terms")
    assert stored.legal_seen == list(APPROVED)  # the exact text, terms included
    assert clicks(browser_page) == ["apply", "manual"] + [f"next:{n}" for n, _ in STEPS[:-1]]
    assert_not_sent(browser_page)
    assert {q.field_name for q in result.discovered} >= {"first_name", "resume", "terms"}


def test_form_urls_and_flags():
    preparer = workday.create_preparer()
    assert preparer.platform == "workday"
    assert (preparer.needs_coverage, preparer.uses_account) == (False, True)
    assert preparer.form_urls(item()) == [URL]
    assert preparer.form_urls(item(apply_url="javascript:alert(1)")) == []


# -- the next button: label -------------------------------------------------------

@pytest.mark.parametrize("label", ["Next", "NEXT", "  Save  and   Continue ", "continue"])
def test_allowed_labels_advance(browser_page, resume, label):
    result = run(browser_page, resume, wizard(one_step(), labels={0: label}))

    assert result.outcome == PrepareOutcome.READY, result.reason_detail
    assert next_clicks(browser_page) == ["next:My Information"]
    assert_not_sent(browser_page)


@pytest.mark.parametrize("label", [
    "Submit", "SUBMIT", "submit", "Submit Application", "Enviar", "Soumettre", "Absenden",
    "提交", "Siguiente", "Next »", "Continue and Submit", "Next step", "OK", "Ne\u200bxt",
    "Nеxt",  # a Cyrillic letter
])
def test_any_other_label_is_never_clicked(browser_page, resume, label):
    result = run(browser_page, resume, wizard(one_step(), labels={0: label}))

    assert result.outcome == PrepareOutcome.INCOMPLETE
    assert result.reason_detail in ("unknown_next_button", "ambiguous_next_button")
    assert next_clicks(browser_page) == []
    assert_not_sent(browser_page)


@pytest.mark.parametrize("markup", [
    '<svg width="10" height="10"></svg>',                               # icon only
    '<img alt="Next">',
    '<span style="position:absolute;left:-9999px">Next</span><svg width="10" height="10"></svg>',
    '<span style="display:none">Next</span>Submit',
    '<span style="display:none">Submit</span>Next',
    '<span style="font-size:0">Next</span><svg width="10" height="10"></svg>',
    '<span style="color:transparent">Next</span>',
    '<span style="opacity:0">Next</span><svg width="10" height="10"></svg>',
    '<style>.x::after{content:" and submit"}</style><span class="x">Next</span>',
])
def test_unreadable_button_is_never_clicked(browser_page, resume, markup):
    result = run(browser_page, resume, wizard(one_step(), labels={0: markup}))

    assert result.outcome == PrepareOutcome.INCOMPLETE, result
    assert next_clicks(browser_page) == []
    assert_not_sent(browser_page)


@pytest.mark.parametrize("hook,detail", [
    ("next().setAttribute('aria-label', 'Submit');", "unknown_next_button"),
    ("next().title = 'Submit application';", "unknown_next_button"),
    ("next().disabled = true;", "next_button_not_clickable"),
    ("next().setAttribute('aria-disabled', 'true');", "next_button_not_clickable"),
    ("app.insertAdjacentHTML('beforeend', '<div style=\"position:fixed;inset:0\"></div>');",
     "next_button_not_clickable"),
])
def test_misleading_or_blocked_button_is_never_clicked(browser_page, resume, hook, detail):
    result = run(browser_page, resume, wizard(one_step(), hook=hook))

    assert_stopped(browser_page, result, detail)


@pytest.mark.parametrize("hook", [
    "next().after(next().cloneNode(true));",                       # two next buttons
    "app.insertAdjacentHTML('beforeend', '<button type=button>Next</button>');",
    "app.insertAdjacentHTML('beforeend', '<a href=#>Continue</a>');",
    "app.insertAdjacentHTML('beforeend', '<button type=button>SUBMIT</button>');",
    "next().remove();",
])
def test_two_matching_buttons_or_none_stop(browser_page, resume, hook):
    result = run(browser_page, resume, wizard(one_step(), hook=hook))

    assert_stopped(browser_page, result, "ambiguous_next_button")


@pytest.mark.parametrize("change", [
    "next().textContent = 'Submit'",
    "next().textContent = 'SUBMIT'",
    "next().textContent = 'Enviar'",
    "next().innerHTML = '<svg width=10 height=10></svg>'",
    "next().setAttribute('aria-label', 'Submit')",
    "next().after(next().cloneNode(true))",
    # The page turns into the review step while the button keeps its old text.
    "document.querySelector('h2').textContent = 'Review'",
    "document.querySelector('[data-automation-id=progressBarActiveStep]').textContent='Review'",
    "document.querySelector('[data-automation-id=applyFlowPage]')"
    ".insertAdjacentHTML('beforeend', '<input type=password>')",
    "document.querySelector('h2').setAttribute('aria-busy', 'true')",
    "history.pushState(null, '', '/another/job/apply')",
])
def test_change_between_read_and_click_is_caught(browser_page, resume, change):
    preparer = fast()
    read, advance = preparer._state, preparer._advance
    armed = []

    def state_then_change(page):
        state = read(page)
        if armed:
            assert state["label"] == "save and continue"  # what was read was fine
            page.evaluate(f"() => {{ {change} }}")
        return state

    def arm(*args):
        armed.append(True)
        return advance(*args)

    preparer._state, preparer._advance = state_then_change, arm

    result = run(browser_page, resume, wizard(one_step()), preparer=preparer)

    assert_stopped(browser_page, result, "next_button_not_clickable")


def test_label_that_becomes_submit_after_a_delay(browser_page, resume):
    hook = "setTimeout(() => { if (next()) next().textContent = 'Submit'; }, 100);"
    result = run(browser_page, resume, wizard(one_step(), hook=hook))

    assert next_clicks(browser_page) == []
    assert result.outcome == PrepareOutcome.INCOMPLETE
    assert_not_sent(browser_page)


# -- recognising the step ---------------------------------------------------------

@pytest.mark.parametrize("steps,labels", [
    # A review page under another heading, with a harmless-looking button.
    ([["My Information", ""], ["Review", "<p>x</p>"]], None),
    ([["Check your answers", ""], ["Review", ""]], {0: "Next"}),
    ([["Revisar", ""], ["Review", ""]], {0: "Next"}),
    ([["Mi información", ""], ["Review", ""]], {0: "Next"}),
    # The progress bar does not end in a review step: the layout is not understood.
    ([["My Information", ""]], {0: "Next"}),
    ([["My Information", ""], ["Summary", ""]], {0: "Next"}),
])
def test_unknown_or_misnamed_step_is_not_advanced(browser_page, resume, steps, labels):
    hook = ""
    if steps[0][0] == "My Information" and len(steps) == 2 and steps[1][1]:
        # Active step says review; the heading claims an ordinary step.
        steps = [["My Information", ""], ["Review", ""]]
        hook = "if (at === 0) { at = 1; draw(); document.querySelector('h2').textContent =" \
               " 'My Information'; next().textContent = 'Next'; }"
    result = run(browser_page, resume, wizard(steps, labels=labels, hook=hook))

    assert_stopped(browser_page, result, "unknown_step")


@pytest.mark.parametrize("hook", [
    "document.querySelector('h2').textContent = 'Please confirm';",
    "document.querySelector('h2').remove();",
    "document.querySelector('h2').after(document.querySelector('h2').cloneNode(true));",
    "document.querySelector('[data-automation-id=progressBar]').remove();",
])
def test_unknown_layout_is_not_advanced(browser_page, resume, hook):
    result = run(browser_page, resume, wizard(one_step(), hook=hook, labels={0: "Next"}))

    assert_stopped(browser_page, result, "unknown_step")


def test_review_page_with_unexpected_heading_is_never_clicked(browser_page, resume):
    hook = "if (at === 1) document.querySelector('h2').textContent = 'Almost done';"
    result = run(browser_page, resume, wizard(one_step(), hook=hook))

    assert_stopped(browser_page, result, "unknown_step", clicked=1)


def test_progress_text_with_step_count_is_recognised():
    assert workday.step_name("current step 2 of 6\nMy Information") == "my information"


# -- loading and stuck steps --------------------------------------------------------

def test_step_that_never_changes_is_clicked_once(browser_page, resume):
    hook = "next().onclick = () => click('next:' + STEPS[at][0]);"
    result = run(browser_page, resume, wizard(one_step(), hook=hook))

    assert_stopped(browser_page, result, "step_did_not_change", clicked=1)


def test_step_that_comes_back_is_not_advanced_again(browser_page, resume):
    steps = [["My Information", ""], ["My Experience", ""], ["Review", ""]]
    hook = "if (at === 1) next().onclick = () => { click('next:x'); at = 0; draw(); };"
    result = run(browser_page, resume, wizard(steps, hook=hook))

    assert_stopped(browser_page, result, "step_repeated", clicked=2)


@pytest.mark.parametrize("busy", [
    '<div aria-busy="true">Working</div>',
    '<div data-automation-id="loadingSpinner">Working</div>',
])
def test_nothing_is_clicked_while_loading(browser_page, resume, busy):
    hook = f"app.insertAdjacentHTML('beforeend', '{busy}');"
    result = run(browser_page, resume, wizard(one_step(), hook=hook))

    assert_stopped(browser_page, result, "still_loading")


def test_waits_until_loading_ends(browser_page, resume):
    hook = ("app.insertAdjacentHTML('beforeend', '<div aria-busy=true>Working</div>');"
            "setTimeout(() => app.querySelector('[aria-busy]')?.remove(), 600);")
    result = run(browser_page, resume, wizard(one_step(), hook=hook))

    assert result.outcome == PrepareOutcome.READY, result.reason_detail


def test_step_limit_and_time_limit(browser_page, resume):
    preparer = fast()
    preparer.max_steps = 2
    result = run(browser_page, resume, wizard(), preparer=preparer)

    assert_stopped(browser_page, result, "step_limit", clicked=1)


def test_time_limit_before_the_wizard(browser_page, resume):
    preparer = fast()
    preparer.total_timeout_s = -1
    result = run(browser_page, resume, wizard(), preparer=preparer)

    assert (result.outcome, result.reason_detail) == (PrepareOutcome.FAILED, "time_limit")
    assert clicks(browser_page) == []


# -- sign-in, accounts, human checks -------------------------------------------------

SIGN_IN = ("app.innerHTML = '<h2>Sign In</h2><input type=email id=e><input type=password id=p>'"
           "+ '<button type=button data-automation-id=signInSubmitButton>Sign In</button>'"
           "+ '<button type=button data-automation-id=createAccountLink>Create Account</button>';"
           "app.querySelectorAll('button').forEach(b => b.onclick = () => click('signin'));")


def assert_untouched_sign_in(page, result) -> None:
    assert result.outcome == PrepareOutcome.SIGN_IN_REQUIRED, result
    assert result.reason_code == "sign_in_required"
    assert page.locator("#e").input_value() == ""
    assert page.locator("#p").input_value() == ""
    assert "signin" not in clicks(page) and next_clicks(page) == []


def test_sign_in_page_after_apply_manually(browser_page, resume):
    body = wizard(start=f"afterManual = () => {{ {SIGN_IN} }}; posting();")

    result = run(browser_page, resume, body)

    assert_untouched_sign_in(browser_page, result)
    assert clicks(browser_page) == ["apply", "manual"]


def test_sign_in_page_at_the_address(browser_page, resume):
    result = run(browser_page, resume, wizard(start=SIGN_IN))

    assert_untouched_sign_in(browser_page, result)


def test_session_lost_in_the_middle(browser_page, resume):
    body = wizard(start=f"advance = () => {{ {SIGN_IN} }}; posting();")

    result = run(browser_page, resume, body)

    assert result.outcome == PrepareOutcome.SIGN_IN_REQUIRED
    assert browser_page.locator("#p").input_value() == ""
    assert next_clicks(browser_page) == ["next:My Information"]


def test_create_account_step_without_password_field(browser_page, resume):
    steps = [["Create Account/Sign In", '<button type="button">Use Google</button>'],
             ["Review", ""]]
    result = run(browser_page, resume, wizard(steps, labels={0: "Next"}))

    assert result.outcome == PrepareOutcome.SIGN_IN_REQUIRED
    assert next_clicks(browser_page) == []


@pytest.mark.parametrize("hook", [
    "app.insertAdjacentHTML('beforeend', '<iframe src=\"https://www.google.com/recaptcha/x\""
    " style=\"position:fixed;top:0;left:0;width:400px;height:500px\"></iframe>');",
])
def test_visible_human_check_leaves_the_step_untouched(browser_page, resume, hook):
    result = run(browser_page, resume, wizard(hook=hook))

    assert result.outcome == PrepareOutcome.HUMAN_CHECK
    assert result.human_check == "recaptcha"
    assert browser_page.locator("#first").input_value() == ""
    assert next_clicks(browser_page) == []


def test_challenge_page_instead_of_the_posting(browser_page, resume):
    body = wizard(start="app.innerHTML = '<p>Checking</p>';", title="Just a moment...")

    result = run(browser_page, resume, body)

    assert result.outcome == PrepareOutcome.HUMAN_CHECK
    assert clicks(browser_page) == []


# -- before the wizard -------------------------------------------------------------

@pytest.mark.parametrize("start,detail", [
    ("app.innerHTML = '<p>Gone.</p>';", "wizard_not_reached"),
    ("app.innerHTML = '<button type=button>Submit</button>';", "wizard_not_reached"),
    ("app.innerHTML = '<a href=#>Apply</a><a href=#>Apply</a>';", "ambiguous_apply_button"),
    # A next button without the wizard around it is nothing that is understood.
    ("app.innerHTML = '<button type=button data-automation-id=bottom-navigation-next-button>"
     "Apply</button>';", "wizard_not_reached"),
])
def test_wizard_not_reached(browser_page, resume, start, detail):
    start += " app.querySelectorAll('a, button').forEach(b => b.onclick = () => click('x'));"
    result = run(browser_page, resume, wizard(start=start))

    assert (result.outcome, result.reason_code, result.reason_detail) == (
        PrepareOutcome.FAILED, "prepare_failed", detail)
    assert clicks(browser_page) == []


def test_address_refused_by_rules(browser_page, resume):
    result = run(browser_page, resume, wizard(), allowed=lambda url: False)

    assert (result.outcome, result.reason_code) == (PrepareOutcome.FAILED, "disallowed_by_rules")
    assert clicks(browser_page) == []


def test_navigation_error(browser_page, resume):
    browser_page.route("**/*", lambda route: route.abort())
    stored = Stored({})
    request = PrepareRequest(item=item(), url=URL, resume_path=resume, resolve=stored.resolve,
                             is_approved=stored.is_approved, is_allowed=lambda url: True)

    result = fast().prepare(browser_page, request)

    assert (result.outcome, result.reason_detail) == (PrepareOutcome.FAILED, "navigation_failed")


# -- the tenant's own site --------------------------------------------------------

BOARD = "tenant.wd0.myworkdayjobs.com/site"
SHARED = "wd0.myworkdaysite.com/recruiting/tenant/site"


@pytest.mark.parametrize("board,url,ours", [
    (BOARD, "https://tenant.wd0.myworkdayjobs.com/site/job/x/apply", True),
    (BOARD, "https://tenant.wd0.myworkdayjobs.com/en-US/Site/job/x", True),
    (BOARD, "http://tenant.wd0.myworkdayjobs.com/site/job/x", False),
    (BOARD, "https://other.wd0.myworkdayjobs.com/site/job/x", False),
    (BOARD, "https://tenant.wd0.myworkdayjobs.com/site2/job/x", False),
    (BOARD, "https://tenant.wd0.myworkdayjobs.com/other/site/job/x", False),
    (BOARD, "https://tenant.wd0.myworkdayjobs.com:8443/site/job/x", False),
    (BOARD, "https://tenant.wd0.myworkdayjobs.com/site%2F..%2Fother", False),
    (BOARD, "https://tenant.wd0.myworkdayjobs.com/", False),
    (SHARED, "https://wd0.myworkdaysite.com/en-US/recruiting/tenant/site/job/x", True),
    (SHARED, "https://wd0.myworkdaysite.com/recruiting/other/site/job/x", False),
    (SHARED, "https://wd0.myworkdaysite.com/recruiting/tenant/other/job/x", False),
    ("tenant.wd0.myworkdayjobs.com", "https://tenant.wd0.myworkdayjobs.com/site", False),
])
def test_only_the_boards_own_site_counts(board, url, ours):
    assert is_employer_page(url, item(board_id=board)) is ours


def test_another_tenants_page_is_left_alone(browser_page, resume):
    result = run(browser_page, resume, wizard(), board_id="other.wd0.myworkdayjobs.com/site")

    assert (result.outcome, result.reason_code, result.reason_detail) == (
        PrepareOutcome.FAILED, "prepare_failed", "unexpected_page")
    assert clicks(browser_page) == []


def test_wizard_that_leaves_the_site_is_not_filled(browser_page, resume):
    hook = "if (at === 1) history.pushState(null, '', '/another/job/apply');"

    result = run(browser_page, resume, wizard(hook=hook))

    assert (result.outcome, result.reason_detail) == (PrepareOutcome.FAILED, "unexpected_page")
    assert next_clicks(browser_page) == ["next:My Information"]
    assert browser_page.locator("#cv").evaluate("e => e.files.length") == 0


# -- filling rules ------------------------------------------------------------------

def test_unanswered_required_question_stops_the_step(browser_page, resume):
    answers = {k: v for k, v in ANSWERS.items() if k != "Country"}

    result = run(browser_page, resume, wizard(), stored=Stored(answers))

    assert_stopped(browser_page, result, "required_unfilled")
    missing = result.unfilled_required
    assert [(q.field_name, q.label, q.field_type) for q in missing] == [
        ("country", "Country", FieldType.SINGLE_SELECT)]
    assert [o.label for o in missing[0].options] == ["Freedonia", "Sylvania"]
    assert browser_page.locator("#country").inner_text() == "Select One"
    assert browser_page.locator('[role="listbox"]').count() == 0


def test_answer_that_is_not_offered_chooses_nothing(browser_page, resume):
    result = run(browser_page, resume, wizard(), stored=Stored({**ANSWERS, "Country": "Oz"}))

    assert_stopped(browser_page, result, "required_unfilled")
    assert browser_page.locator("#country").inner_text() == "Select One"


@pytest.mark.parametrize("control", [
    '<div data-automation-id="multiSelectContainer"><input type="text" id="skill"></div>',
    '<div data-automation-id="dateSectionMonth"><input type="text" id="skill"></div>',
    '<div role="slider" aria-required="true" tabindex="0">0</div>',
])
def test_required_control_that_cannot_be_read(browser_page, resume, control):
    steps = one_step(html=field("Skills", control, fid="skill"))

    result = run(browser_page, resume, wizard(steps), stored=Stored({"Skills": "x"}))

    assert_stopped(browser_page, result, "required_unfilled")
    assert result.unfilled_required[0].field_type == FieldType.UNSUPPORTED


def test_values_already_there_are_kept(browser_page, resume):
    steps = [
        ["My Information",
         text("First Name", "first", value="Kept")
         + dropdown("Country", "country", ["Sylvania"], shown="Freedonia")],
        ["My Experience",
         EXPERIENCE + '<div data-automation-id="file-upload-item">old.pdf</div>'],
        ["Review", ""],
    ]
    steps[1][1] = EXPERIENCE.replace(
        "</div>", '<div data-automation-id="file-upload-item">old.pdf</div></div>')
    hook = ("if (at === 0) next().addEventListener('click', () => window.__first ="
            " document.querySelector('#first').value + '|' +"
            " document.querySelector('#country').textContent, true);"
            "if (at === 1) next().addEventListener('click', () => window.__files ="
            " document.querySelector('#cv').files.length, true);")

    result = run(browser_page, resume, wizard(steps, hook=hook))

    assert result.outcome == PrepareOutcome.READY, result.reason_detail
    assert browser_page.evaluate("[window.__first, window.__files]") == ["Kept|Freedonia", 0]
    assert result.filled == ()


def test_value_the_page_refuses_stops_the_step(browser_page, resume):
    hook = ("const i = document.querySelector('#first');"
            "if (i) i.addEventListener('input', () => setTimeout(() => i.value = '', 10));")

    result = run(browser_page, resume, wizard(hook=hook))

    assert_stopped(browser_page, result, "readback_mismatch: first_name")


@pytest.mark.parametrize("approved", [(), (CONSENT,), (f"{CONSENT}\n{TERMS} Changed.",)])
def test_terms_need_approval_of_the_exact_text(browser_page, resume, approved):
    steps = one_step("Voluntary Disclosures",
                     f"<p>{TERMS}</p>" + field(CONSENT, '<input type="checkbox" id="terms">',
                                               fid="terms"))

    result = run(browser_page, resume, wizard(steps),
                 stored=Stored({CONSENT: True}, approved))

    assert_stopped(browser_page, result, "required_unfilled")
    assert not browser_page.locator("#terms").is_checked()


def test_box_ticked_by_the_page_without_approval_is_not_agreed_to(browser_page, resume):
    steps = one_step("Voluntary Disclosures",
                     field(CONSENT, '<input type="checkbox" id="terms" checked>', fid="terms"))

    result = run(browser_page, resume, wizard(steps), stored=Stored({}))

    assert_stopped(browser_page, result, "required_unfilled")
    assert browser_page.locator("#terms").is_checked()


def test_result_detail_holds_no_values(browser_page, resume):
    result = run(browser_page, resume, wizard(one_step(html=INFO), labels={0: "Submit"}))

    assert "Jane" not in str(result.reason_detail)
    assert_not_sent(browser_page)
