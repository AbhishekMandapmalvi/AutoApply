"""Greenhouse preparer (#158), run in a real browser with every outside request blocked.

What is real and what is not:

* ``saved page`` tests serve ``application_page_figma.html`` exactly as saved. Its form
  is server-rendered, so it shows without network, but its scripts are on a CDN and were
  not saved: text, long-text and file fields work, the script-driven selects do not.
* ``scripted page`` tests keep the saved markup, drop the CDN tags and add a small script
  written here that imitates the page's select (react-select) and location widgets.
  Select options come from the saved question list and the page's own saved data; the
  country, location and Hispanic/Latino options are invented.
* ``built page`` tests (checkbox groups, multi-select, one-option legal selects) use the
  saved question lists in markup written here. No saved page has these controls, so
  their markup is unverified.
"""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import html
import json
import re

import pytest

from answers.models import (
    Category,
    FieldType,
    MatchResult,
    MatchStatus,
    Option,
    Question,
    QuestionSet,
)
from applyflow.models import PrepareOutcome, PrepareRequest, QueueItem
from applyflow.preparers import greenhouse
from tests.real_fixtures import load_fixture
from tests.ui_harness import ui_browser

URL = "https://job-boards.greenhouse.io/figma/jobs/6238015004"
SAVED = load_fixture("greenhouse", "application_page_figma")

# Records every way a form could be sent; works with the page's own scripts blocked.
SPY = """
window.__submits = [];
document.addEventListener('submit', e => { window.__submits.push('submit');
  e.preventDefault(); }, true);
document.addEventListener('click', e => {
  if (e.target.closest && e.target.closest('button[type=submit], input[type=submit]'))
    window.__submits.push('click'); }, true);
document.addEventListener('keydown', e => {
  if (e.key === 'Enter') window.__submits.push('enter'); }, true);
HTMLFormElement.prototype.submit = () => window.__submits.push('submit()');
HTMLFormElement.prototype.requestSubmit = () => window.__submits.push('requestSubmit()');
"""

# Imitation of react-select, for pages whose own scripts are not available.
WIDGETS = """
const DATA = __DATA__;
for (const [id, spec] of Object.entries(DATA)) wire(id, spec);
function wire(id, spec) {
  const input = document.getElementById(id);
  if (!input) return;
  const container = input.closest('.select__value-container');
  const control = input.closest('.select__control');
  const shell = input.closest('.select-shell');
  if (spec.multi) container.classList.add('select__value-container--is-multi');
  const chosen = [];
  const close = () => { shell.querySelector('.select__menu')?.remove();
    input.setAttribute('aria-expanded', 'false'); };
  const render = () => {
    container.querySelectorAll(
      '.select__single-value, .select__multi-value, .select__placeholder')
      .forEach(n => n.remove());
    for (const label of chosen) {
      const node = document.createElement('div');
      node.className = spec.multi ? 'select__multi-value' : 'select__single-value';
      const text = document.createElement('div');
      if (spec.multi) text.className = 'select__multi-value__label';
      text.textContent = spec.shown ? spec.shown(label) : label;
      node.append(text);
      container.prepend(node);
    }
  };
  const open = () => {
    close();
    const typed = input.value.toLowerCase();
    let labels = spec.options.filter(o => !chosen.includes(o));
    if (spec.search) labels = typed
      ? labels.filter(o => o.toLowerCase().startsWith(typed.split(',')[0])) : [];
    const menu = document.createElement('div');
    menu.className = 'select__menu';
    labels.forEach((label, i) => {
      const option = document.createElement('div');
      option.id = `react-select-${id}-option-${i}`;
      option.setAttribute('role', 'option');
      option.className = 'select__option';
      option.textContent = label;
      option.addEventListener('click', () => {
        if (!spec.multi) chosen.length = 0;
        chosen.push(label); input.value = ''; render(); close();
        if (spec.reveals) spec.reveals(label);
      });
      menu.append(option);
    });
    shell.append(menu);
    input.setAttribute('aria-expanded', 'true');
  };
  control.addEventListener('click', open);
  // As on the real page (seen 2026-12-28): the first text entered opens no list.
  let entries = 0;
  if (spec.search) input.addEventListener('input', () => { if (entries++) setTimeout(open, 50); });
  input.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
}
"""

def _listed(name: str, *, skip: tuple[str, ...] = ()) -> QuestionSet:
    """A saved question list, mapped as SAD 5.5 describes."""
    data = load_fixture("greenhouse", name)
    types = {
        "input_text": FieldType.TEXT, "textarea": FieldType.LONG_TEXT,
        "multi_value_single_select": FieldType.SINGLE_SELECT,
        "multi_value_multi_select": FieldType.MULTI_SELECT, "input_file": FieldType.FILE,
    }
    sections = [("questions", data["questions"]),
                ("location", data.get("location_questions") or [])]
    sections += [("compliance", c["questions"]) for c in data.get("compliance") or []]
    questions = []
    for section, entries in sections:
        for entry in entries:
            fields = entry["fields"]
            chosen = next((f for f in fields if f["type"] == "input_file"), fields[0])
            if chosen["type"] == "input_hidden" or chosen["name"] in skip:
                continue
            questions.append(Question(
                field_name=chosen["name"],
                label=entry["label"],
                field_type=types[chosen["type"]],
                required=bool(entry["required"]),
                category=Category.DEMOGRAPHIC if section == "compliance" else Category.GENERAL,
                options=tuple(
                    Option(v["label"], str(v["value"])) for v in chosen.get("values") or []
                ),
                description=entry.get("description") or "",
                section=section,
            ))
    return QuestionSet("greenhouse", "b", "p", tuple(questions))


def _remix_job() -> dict:
    start = SAVED.index("window.__remixContext = ") + len("window.__remixContext = ")
    data, _ = json.JSONDecoder().raw_decode(SAVED[start:])
    return next(v["jobPost"] for v in data["state"]["loaderData"].values()
                if isinstance(v, dict) and "jobPost" in v)


def _figma_widgets() -> str:
    specs = {
        q.field_name: {"options": [o.label for o in q.options]}
        for q in _listed("job_questions_figma").questions if q.options
    }
    for section in _remix_job()["eeoc_sections"]:
        for question in section["questions"]:
            for field in question["fields"]:
                specs[field["name"]] = {"options": [v["label"] for v in field["values"]]}
    specs["country"] = {"options": ["Canada +1", "India +91", "United States +1"]}
    specs["hispanic_ethnicity"] = {"options": ["Yes", "No", "Decline To Self Identify"]}
    specs["candidate-location"] = {
        "search": True,
        "options": ["Springfield, Illinois, United States",
                    "Springfield, Missouri, United States"],
    }
    return WIDGETS.replace("__DATA__", json.dumps(specs)) + (
        "DATA.country.shown = l => '+' + l.split('+')[1];"
    )


def scripted_page(extra: str = "") -> str:
    page = re.sub(r"<script\b.*?</script>", "", SAVED, flags=re.S)
    page = re.sub(r"<link\b[^>]*>", "", page)
    script = f"<style>.select__option{{display:block}}</style><script>{_figma_widgets()}{extra}"
    return page.replace("</body>", f"{script}</script></body>")


def built_page(questions: QuestionSet, *, multi_style: str = "checkbox") -> str:
    """A form for a saved question list, in markup written for this test."""
    parts, widgets = [], {}
    for q in questions.questions:
        name, label = q.field_name, html.escape(q.label)
        star = '<span aria-hidden="true">*</span>' if q.required else ""
        required = str(q.required).lower()
        labelled = f'<label for="{name}">{label}{star}</label>'
        if q.field_type == FieldType.TEXT:
            parts.append(f'{labelled}<input type="text" id="{name}" aria-required="{required}">')
        elif q.field_type == FieldType.LONG_TEXT:
            parts.append(f'{labelled}<textarea id="{name}" aria-required="{required}"></textarea>')
        elif q.field_type == FieldType.FILE:
            parts.append(f'{labelled}<input type="file" id="{name}" aria-required="{required}">')
        elif q.field_type == FieldType.MULTI_SELECT and multi_style == "checkbox":
            boxes = "".join(
                f'<input type="checkbox" id="{name}_{o.value}" name="{name}" value="{o.value}">'
                f'<label for="{name}_{o.value}">{html.escape(o.label)}</label>'
                for o in q.options
            )
            parts.append(f'<fieldset class="checkbox" id="{name}" aria-required="{required}">'
                         f"<legend>{label}{star}</legend>{boxes}</fieldset>")
        else:
            widgets[name] = {"options": [o.label for o in q.options],
                             "multi": q.field_type == FieldType.MULTI_SELECT}
            parts.append(
                f'{labelled}<div class="select-shell"><div class="select__control">'
                '<div class="select__value-container"><div class="select__placeholder">Select...'
                f'</div><input id="{name}" role="combobox" aria-expanded="false" '
                f'aria-required="{required}"></div></div></div>'
            )
    body = "".join(f"<div>{part}</div>" for part in parts)
    script = WIDGETS.replace("__DATA__", json.dumps(widgets))
    return (f'<!DOCTYPE html><meta charset="utf-8"><form id="application-form">{body}'
            f'<button type="submit">Submit application</button></form><script>{script}</script>')


class Served:
    """Serve one document at ``URL``; abort and record every other request."""

    def __init__(self, page, body: str, frames: dict[str, str] | None = None) -> None:
        self.page = page
        self.documents = {URL: body, **(frames or {})}
        self.requested: list[str] = []

        def handle(route):
            url = route.request.url
            self.requested.append(url)
            if url in self.documents:
                route.fulfill(body=self.documents[url], content_type="text/html; charset=utf-8")
            else:
                route.abort()

        page.context.route("**/*", handle)
        page.add_init_script(SPY)

    def assert_never_submitted(self) -> None:
        for frame in self.page.frames:
            assert frame.evaluate("window.__submits || []") == []
        assert [u for u in self.requested if u.startswith(URL)] == [URL]
        assert self.page.url == URL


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
        value = self.values[question.field_name]
        by_label = {o.label: o.value for o in question.options}
        if isinstance(value, list):
            value = [by_label.get(v, v) for v in value]
        else:
            value = by_label.get(value, value)
        return MatchResult(MatchStatus.FILLED, "exact", 1.0, value)

    def is_approved(self, text: str) -> bool:
        self.legal_seen.append(text)
        return any(text.startswith(label) for label in self.approved)


def _classify(label: str, description: str, declared: Category) -> Category:
    if declared == Category.GENERAL and re.search(r"agree|arbitration|consent", label, re.I):
        return Category.LEGAL
    return declared


@pytest.fixture(autouse=True)
def _fake_classifier(monkeypatch):
    monkeypatch.setattr(greenhouse, "classify_category", _classify)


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
        "posting_id": 1, "company_id": 1, "platform": "greenhouse", "board_id": "figma",
        "external_id": "6238015004", "company": "Example", "title": "Role",
        "apply_url": "https://example.com/careers?gh_jid=6238015004", "id": 1,
    }
    return QueueItem(**{**values, **changes})


def _preparer(option_timeout_ms: int):
    # Generous, so a busy machine does not fail a test. Only waits that must fail are short.
    preparer = greenhouse.create_preparer()
    preparer.action_timeout_ms = 15_000
    preparer.form_timeout_ms = 3_000
    preparer.settle_timeout_ms = 10_000
    preparer.option_timeout_ms = option_timeout_ms
    return preparer


def _prepare(page, resume, stored: Stored, questions=None, is_allowed=lambda url: True,
             option_timeout_ms: int = 15_000):
    request = PrepareRequest(
        item=_item(), url=URL, resume_path=resume, resolve=stored.resolve,
        is_approved=stored.is_approved, is_allowed=is_allowed, questions=questions,
    )
    return _preparer(option_timeout_ms).prepare(page, request)


FIGMA_ANSWERS = {
    "first_name": "Jane",
    "last_name": "Doe",
    "email": "jane@example.com",
    "phone": "5550100",
    "country": "United States",
    "location": "Springfield, Illinois, United States",
    "question_20431007004": "Jay",
    "question_20431008004": "they/them/theirs",
    "question_20431009004": "https://linkedin.com/in/example",
    "question_20431010004": "First line.\nSecond line.",
    "question_20431011004": True,
    "question_20431012004": "Yes",
    "question_20431013004": "No",
    "question_20431014004": "New York, NY",
    "question_20431015004": "Yes",
    "question_20431016004": "After October 2029",
    "question_20431017004": "Research about examples.",
    "question_20431018004": "Nothing else.",
    "gender": "Decline To Self Identify",
    "hispanic_ethnicity": "No",
    "race": "Two or More Races",
    "veteran_status": "I don't wish to answer",
}

# Race is asked only once Hispanic/Latino has been answered "No".
REVEAL_RACE = """
const race = document.getElementById('hispanic_ethnicity').closest('.eeoc__question__wrapper')
  || document.getElementById('hispanic_ethnicity').closest('.select');
DATA.hispanic_ethnicity.reveals = label => {
  if (label !== 'No' || document.getElementById('race')) return;
  const node = race.cloneNode(true);
  node.querySelector('label').textContent = 'Race';
  node.querySelector('label').setAttribute('for', 'race');
  node.querySelector('.select__single-value')?.remove();
  node.querySelector('input').id = 'race';
  race.after(node);
  wire('race', DATA.race);
};
"""


def _value(page, field_id: str) -> str:
    return page.locator(f'[id="{field_id}"]').input_value()


def _selected(page, field_id: str) -> str:
    return page.evaluate(
        "id => document.getElementById(id).closest('.select__value-container')"
        ".querySelector('.select__single-value')?.textContent || ''", field_id,
    )


# -- saved page ---------------------------------------------------------------

def test_saved_page_fills_text_and_file_and_reports_the_rest(browser_page, resume):
    served = Served(browser_page, SAVED)
    stored = Stored(FIGMA_ANSWERS)

    # No select can open here, so waiting for its choices is kept short.
    result = _prepare(browser_page, resume, stored, _listed("job_questions_figma"),
                      option_timeout_ms=300)

    for field_id in ("first_name", "last_name", "email", "phone", "question_20431007004",
                     "question_20431009004", "question_20431010004", "question_20431017004"):
        assert _value(browser_page, field_id) == FIGMA_ANSWERS[field_id], field_id
    assert browser_page.locator("#resume").evaluate("e => e.files[0].name") == "resume.pdf"
    assert "resume" in result.filled and "first_name" in result.filled
    # Selects need the page's scripts, which were not saved: each required one is reported.
    missing = {q.field_name for q in result.unfilled_required}
    assert {"question_20431011004", "question_20431016004", "country", "location"} <= missing
    assert "question_20431008004" not in missing  # optional
    assert result.outcome == PrepareOutcome.INCOMPLETE
    assert result.reason_code == "incomplete"
    assert result.reason_detail is None  # nothing that was filled read back differently
    assert result.submit_selector == greenhouse.SUBMIT_SELECTOR
    served.assert_never_submitted()


# -- scripted page ------------------------------------------------------------

def test_scripted_page_fills_every_field(browser_page, resume):
    served = Served(browser_page, scripted_page(REVEAL_RACE))
    stored = Stored(FIGMA_ANSWERS)

    result = _prepare(browser_page, resume, stored, _listed("job_questions_figma"))

    assert result.outcome == PrepareOutcome.READY, (result.unfilled_required,
                                                   result.reason_detail)
    assert result.unfilled_required == ()
    assert result.reason_detail is None
    for field_id in ("question_20431008004", "question_20431012004", "question_20431013004",
                     "question_20431014004", "question_20431016004", "gender",
                     "hispanic_ethnicity", "race", "veteran_status"):
        assert _selected(browser_page, field_id) == FIGMA_ANSWERS[field_id], field_id
    assert _selected(browser_page, "question_20431011004") == "Yes"
    assert _selected(browser_page, "country") == "+1"
    assert _selected(browser_page, "candidate-location") == FIGMA_ANSWERS["location"]
    assert _value(browser_page, "question_20431010004") == "First line.\nSecond line."
    assert set(FIGMA_ANSWERS) | {"resume"} == set(result.filled)
    assert stored.asked["gender"].category == Category.DEMOGRAPHIC
    assert stored.asked["hispanic_ethnicity"].category == Category.DEMOGRAPHIC
    assert result.human_check is None
    served.assert_never_submitted()


def test_reports_required_fields_it_could_not_fill(browser_page, resume):
    served = Served(browser_page, scripted_page())
    answers = {**FIGMA_ANSWERS,
               "question_20431014004": "Berlin",          # not one of the options
               "location": "Springfield"}                 # two suggestions: ambiguous
    del answers["question_20431010004"]
    del answers["question_20431007004"]                    # optional
    stored = Stored(answers)

    result = _prepare(browser_page, resume, stored, _listed("job_questions_figma"))

    assert result.outcome == PrepareOutcome.INCOMPLETE
    assert {q.field_name for q in result.unfilled_required} == {
        "question_20431010004", "question_20431014004", "location",
    }
    assert _selected(browser_page, "question_20431014004") == ""
    assert _selected(browser_page, "candidate-location") == ""
    assert _value(browser_page, "candidate-location") == ""
    served.assert_never_submitted()


def test_a_city_with_a_state_abbreviation_is_found(browser_page, resume):
    """The profile stores "Springfield, IL"; the page knows full names only."""
    served = Served(browser_page, scripted_page())
    stored = Stored({**FIGMA_ANSWERS, "location": "Springfield, IL"})

    result = _prepare(browser_page, resume, stored, _listed("job_questions_figma"))

    assert "location" in result.filled
    assert (_selected(browser_page, "candidate-location")
            == "Springfield, Illinois, United States")
    served.assert_never_submitted()


def test_reads_back_and_reports_a_value_the_page_changed(browser_page, resume):
    mangle = """
    for (const id of ['first_name', 'question_20431007004']) {
      const input = document.getElementById(id);
      input.addEventListener('input', () => { input.value = input.value.toUpperCase(); });
    }
    """
    served = Served(browser_page, scripted_page(mangle))
    stored = Stored(FIGMA_ANSWERS)

    result = _prepare(browser_page, resume, stored, _listed("job_questions_figma"))

    assert result.reason_detail == "readback_mismatch: first_name, question_20431007004"
    assert "first_name" not in result.filled
    assert [q.field_name for q in result.unfilled_required if q.field_name != "race"] == [
        "first_name",
    ]
    assert result.outcome == PrepareOutcome.INCOMPLETE
    served.assert_never_submitted()


def test_a_value_wiped_once_is_filled_again(browser_page, resume):
    wipe_once = """
    document.getElementById('last_name').addEventListener('input', function () {
      setTimeout(() => { this.value = ''; }, 20); }, {once: true});
    """
    served = Served(browser_page, scripted_page(wipe_once))

    result = _prepare(browser_page, resume, Stored(FIGMA_ANSWERS),
                      _listed("job_questions_figma"))

    assert "last_name" in result.filled
    assert _value(browser_page, "last_name") == "Doe"
    served.assert_never_submitted()


# -- built pages --------------------------------------------------------------

def test_built_page_checkbox_groups(browser_page, resume):
    questions = _listed("job_questions_databricks", skip=("location",))
    by_name = {q.field_name: q for q in questions.questions}
    group, other = "question_36863745002[]", "question_36863746002[]"
    none_apply = by_name[group].options[-1].label
    two = [by_name[other].options[0].label, by_name[other].options[2].label]
    served = Served(browser_page, built_page(questions))
    stored = Stored({group: [none_apply], other: two})

    result = _prepare(browser_page, resume, stored, questions)

    checked = browser_page.evaluate(
        "() => [...document.querySelectorAll('input:checked')]"
        ".map(e => e.nextElementSibling.textContent)"
    )
    assert sorted(checked) == sorted([none_apply, *two])
    assert group in result.filled and other in result.filled
    assert stored.asked[group].field_type == FieldType.MULTI_SELECT
    assert stored.asked[group].options[-1].value == by_name[group].options[-1].value
    served.assert_never_submitted()


def test_built_page_multi_select(browser_page, resume):
    questions = _listed("job_questions_stripe", skip=("location",))
    name = "question_71132796[]"
    served = Served(browser_page, built_page(questions, multi_style="select"))
    stored = Stored({name: ["Canada", "France"]})

    result = _prepare(browser_page, resume, stored, questions)

    labels = browser_page.evaluate(
        "() => [...document.querySelectorAll('.select__multi-value__label')]"
        ".map(e => e.textContent).sort()"
    )
    assert labels == ["Canada", "France"]
    assert name in result.filled
    served.assert_never_submitted()


@pytest.mark.parametrize("approve", [True, False])
def test_built_page_legal_select_is_filled_only_when_approved(browser_page, resume, approve):
    questions = _listed("job_questions_anthropic", skip=("location",))
    name = "question_19540463008"
    listed = next(q for q in questions.questions if q.field_name == name)
    served = Served(browser_page, built_page(questions))
    # A stored answer must not be enough for a legal attestation.
    stored = Stored({name: listed.options[0].label},
                    approved=(listed.label,) if approve else ())

    result = _prepare(browser_page, resume, stored, questions)

    expected = "\n".join(
        p for p in (listed.label, listed.description, listed.options[0].label) if p
    )
    assert expected in stored.legal_seen
    assert name not in stored.asked
    assert (name in result.filled) is approve
    assert (name in {q.field_name for q in result.unfilled_required}) is not approve
    assert _selected(browser_page, name) == (listed.options[0].label if approve else "")
    served.assert_never_submitted()


FORM = ('<!DOCTYPE html><meta charset="utf-8"><form id="application-form">'
        '<label for="first_name">First Name*</label>'
        '<input id="first_name" type="text" aria-required="true">{extra}'
        '<button type="submit">Submit</button></form>{after}')


@pytest.mark.parametrize("approve", [True, False])
def test_consent_checkbox_text_is_taken_from_the_page(browser_page, resume, approve):
    extra = ('<label><input type="checkbox" name="consent" required> '
             "I consent to the processing of my data.</label>"
             '<label><input type="checkbox" name="news"> Send me news</label>'
             '<label for="pick">Unsupported</label><input id="pick" type="date" required>')
    served = Served(browser_page, FORM.format(extra=extra, after=""))
    stored = Stored({"first_name": "Jane", "news": True},
                    approved=("I consent",) if approve else ())

    result = _prepare(browser_page, resume, stored)

    assert stored.legal_seen == ["I consent to the processing of my data."]
    assert browser_page.locator('[name="consent"]').is_checked() is approve
    assert browser_page.locator('[name="news"]').is_checked()
    missing = {q.field_name: q.field_type for q in result.unfilled_required}
    assert missing.pop("pick") == FieldType.UNSUPPORTED
    assert set(missing) == (set() if approve else {"consent"})
    served.assert_never_submitted()


def test_required_listed_question_absent_from_the_page_is_reported(browser_page, resume):
    served = Served(browser_page, FORM.format(extra="", after=""))
    questions = QuestionSet("greenhouse", "b", "p", (
        Question("question_9", "Hidden question", FieldType.TEXT, True),
        Question("resume_text", "Resume/CV", FieldType.LONG_TEXT, True),
    ))

    result = _prepare(browser_page, resume, Stored({"first_name": "Jane"}), questions)

    assert [q.field_name for q in result.unfilled_required] == ["question_9"]
    served.assert_never_submitted()


# -- human checks, sign-in, redirects -----------------------------------------

BADGE = ('<iframe src="https://www.recaptcha.net/recaptcha/enterprise/anchor?k=x" '
         'width="256" height="60"></iframe><div class="application--turnstile"></div>')
OVERLAY = ('<div style="position:fixed;inset:0;background:#000">'
           '<iframe src="https://www.google.com/recaptcha/api2/bframe" width="400" '
           'height="580"></iframe></div>')


def test_a_check_that_does_not_block_is_named_and_left_alone(browser_page, resume):
    served = Served(browser_page, FORM.format(extra="", after=BADGE))

    result = _prepare(browser_page, resume, Stored({"first_name": "Jane"}))

    assert result.outcome == PrepareOutcome.READY
    assert result.human_check == "recaptcha"
    served.assert_never_submitted()


@pytest.mark.parametrize("body", [
    FORM.format(extra="", after=OVERLAY),
    "<title>Just a moment...</title><p>Checking your browser</p>",
    '<div class="cf-turnstile"></div>',
])
def test_a_blocking_check_stops_the_preparer(browser_page, resume, body):
    served = Served(browser_page, body)
    stored = Stored({"first_name": "Jane"})

    result = _prepare(browser_page, resume, stored)

    assert result.outcome == PrepareOutcome.HUMAN_CHECK
    assert result.reason_code == "human_check"
    assert result.human_check
    assert result.filled == () and stored.asked == {}
    served.assert_never_submitted()


def test_a_check_that_appears_while_filling_is_reported(browser_page, resume):
    pop = ("<script>document.getElementById('first_name').addEventListener('input', () => "
           f"document.body.insertAdjacentHTML('beforeend', `{OVERLAY}`), {{once: true}});"
           "</script>")
    served = Served(browser_page, FORM.format(extra="", after=pop))

    result = _prepare(browser_page, resume, Stored({"first_name": "Jane"}))

    assert result.outcome == PrepareOutcome.HUMAN_CHECK
    assert result.submit_selector is None
    served.assert_never_submitted()


@pytest.mark.parametrize(("body", "outcome", "code"), [
    ('<form><input type="password"></form>', PrepareOutcome.FAILED, "prepare_failed"),
    ("<p>This job is closed.</p>", PrepareOutcome.FAILED, "prepare_failed"),
])
def test_page_without_a_form(browser_page, resume, body, outcome, code):
    served = Served(browser_page, body)

    result = _prepare(browser_page, resume, Stored({}))

    assert (result.outcome, result.reason_code) == (outcome, code)
    served.assert_never_submitted()


def test_refused_redirect_target_is_not_filled(browser_page, resume):
    served = Served(browser_page, SAVED)
    stored = Stored(FIGMA_ANSWERS)

    result = _prepare(browser_page, resume, stored, is_allowed=lambda url: False)

    assert result.reason_code == "disallowed_by_rules"
    assert stored.asked == {}
    assert _value(browser_page, "first_name") == ""
    served.assert_never_submitted()


@pytest.mark.parametrize("allowed", [True, False])
def test_framed_form_is_filled_only_if_the_frame_is_allowed(browser_page, resume, allowed):
    frame_url = "https://job-boards.greenhouse.io/embed/job_app?for=figma&token=6238015004"
    served = Served(browser_page, f'<iframe src="{frame_url}"></iframe>',
                    frames={frame_url: FORM.format(extra="", after="")})

    result = _prepare(browser_page, resume, Stored({"first_name": "Jane"}),
                      is_allowed=lambda url: allowed or url == URL)

    value = browser_page.frames[1].locator("#first_name").input_value()
    assert value == ("Jane" if allowed else "")
    assert result.submit_selector is None
    assert result.reason_code == (None if allowed else "disallowed_by_rules")
    served.assert_never_submitted()


def test_navigation_failure(browser_page, resume):
    browser_page.context.route("**/*", lambda route: route.abort())

    result = _prepare(browser_page, resume, Stored({}))

    assert result.outcome == PrepareOutcome.FAILED
    assert result.reason_detail == "navigation_failed"


def test_closed_page_is_not_swallowed(browser_page, resume):
    Served(browser_page, FORM.format(extra="", after=""))

    def close_then_answer(question):
        browser_page.close()
        return MatchResult(MatchStatus.FILLED, "exact", 1.0, "Jane")

    stored = Stored({})
    stored.resolve = close_then_answer
    with pytest.raises(greenhouse.PlaywrightError):
        _prepare(browser_page, resume, stored)


def test_form_urls_prefer_the_hosted_page_and_skip_embeds():
    preparer = greenhouse.create_preparer()

    assert preparer.form_urls(_item()) == [URL, _item().apply_url]
    embed = "https://boards.greenhouse.io/embed/job_app?for=figma"
    assert preparer.form_urls(_item(apply_url=embed)) == [URL]
    assert preparer.form_urls(_item(apply_url=URL)) == [URL]
    assert preparer.form_urls(_item(board_id="", apply_url="javascript:x")) == []


@pytest.mark.parametrize("other", [
    "https://careers.other.example/apply",
    "https://job-boards.greenhouse.io/other/jobs/6238015004",
])
def test_a_form_that_is_not_the_employers_is_left_empty(browser_page, resume, other):
    """A redirect to an unrelated form must not receive the stored answers."""
    body = FORM.format(extra="", after="")
    Served(browser_page, f"<script>location.replace('{other}')</script>",
           frames={other: body})
    stored = Stored({"first_name": "Jane"})

    result = _prepare(browser_page, resume, stored)

    assert (result.reason_code, result.reason_detail) == ("prepare_failed", "unexpected_page")
    assert stored.asked == {}
    assert _value(browser_page, "first_name") == ""


# -- what the owner fills in afterwards (#236) ----------------------------------

def _choose(page, field_id: str, label: str) -> None:
    page.locator(f"#{field_id}").locator(
        "xpath=ancestor::div[contains(@class, 'select__control')][1]").click()
    page.locator(f'[id^="react-select-{field_id}-option-"]', has_text=label).first.click()


def test_reads_what_the_owner_fills_into_the_empty_fields(browser_page, resume):
    text, select, box = "question_20431010004", "question_20431012004", "question_20431009004"
    left = {text, select, box, "first_name"}
    served = Served(browser_page, scripted_page())
    result = _prepare(browser_page, resume,
                      Stored({k: v for k, v in FIGMA_ANSWERS.items() if k not in left}),
                      _listed("job_questions_figma"))
    assert result.typed() == []

    browser_page.fill(f"#{text}", " Because. ")
    assert result.typed() == []                       # still in the field: unfinished
    _choose(browser_page, select, "Yes")
    browser_page.fill("#first_name", "Jane")
    browser_page.fill("#email", "changed@example.com")      # the app had filled this one
    browser_page.locator("#email").blur()

    typed = {q.field_name: value for q, value in result.typed()}
    assert typed == {text: "Because.", select: "Yes"}       # contact details stay out
    assert "Because" not in repr(result)
    served.assert_never_submitted()

    browser_page.evaluate("document.querySelector('form').remove()")
    assert result.typed() is None


def test_a_security_code_the_site_asks_for_is_never_read(browser_page, resume):
    """Greenhouse adds these fields to the form after Submit (#250)."""
    Served(browser_page, scripted_page())
    result = _prepare(browser_page, resume, Stored({}), _listed("job_questions_figma"))
    browser_page.evaluate("""() => {
        const form = document.querySelector('form');
        for (const id of ['security-code', 'security-input-0', 'security-input-1']) {
            const input = document.createElement('input');
            input.type = 'text'; input.id = id;
            const label = document.createElement('label');
            label.htmlFor = id; label.textContent = id;
            form.prepend(label, input);
        }
    }""")
    assert result.typed() == []
    for name in ("security-code", "security-input-0", "security-input-1"):
        browser_page.fill(f"#{name}", "7")
    browser_page.fill("#question_20431010004", "Because.")
    browser_page.locator("#question_20431010004").blur()
    assert {q.field_name: v for q, v in result.typed()} == {"question_20431010004": "Because."}


def test_a_value_the_page_chose_itself_is_not_the_owners(browser_page, resume):
    field = "question_20431009004"
    Served(browser_page, scripted_page(
        f"document.getElementById('{field}').value = 'preset';"))
    result = _prepare(browser_page, resume, Stored({}), _listed("job_questions_figma"))
    assert result.typed() == []
    browser_page.fill(f"#{field}", "https://example.com/me")
    browser_page.locator(f"#{field}").blur()
    assert [value for _, value in result.typed()] == ["https://example.com/me"]


def test_checkbox_groups_and_multi_selects_are_read_as_labels(browser_page, resume):
    questions = _listed("job_questions_stripe", skip=("location",))
    name = "question_71132796[]"
    Served(browser_page, built_page(questions))
    result = _prepare(browser_page, resume, Stored({}), questions)
    browser_page.get_by_label("Canada", exact=True).first.check()
    browser_page.get_by_label("France", exact=True).first.check()
    assert {q.field_name: v for q, v in result.typed()}[name] == ["Canada", "France"]
