"""Ashby form preparer (#177, #178): fill the hosted form and stop before Submit.

UNVERIFIED MARKUP. No rendered Ashby application form has been saved: the server sends an
empty page and the form is built by the page's scripts. Only the ``.ashby-application-form-*``
class hooks and the field types are documented (SPIKE-TASK-032-ashby.md, sections 5.3 and
5.4). How each control is marked up is a guess from those hooks and ordinary HTML/ARIA,
and the tests run on pages written for them. A control that is not recognised is reported
as unsupported and left to the owner.

:func:`read_fields` is the only reader of Ashby questions, for filling and for coverage
alike. It reads the page the preparer already has open; nothing fetches a question list.

What it may touch: inputs, textareas, selects, options of a combobox and the resume file
input. It never clicks a button, never presses Enter, never uses "Autofill from resume",
never touches reCAPTCHA and reports no submit selector, so nothing can submit for the owner.
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any
from urllib.parse import quote

from playwright.sync_api import Error as PlaywrightError

from answers.coverage import LOCATION_QUALIFIER
from answers.matching import classify_category
from answers.models import Category, FieldType, MatchStatus, Option, Question, normalise_question
from applyflow.employer_page import is_employer_page
from applyflow.models import Page, PrepareOutcome, PrepareRequest, PrepareResult, QueueItem
from applyflow.preparers._common import BasePreparer, Field, as_text, words

logger = logging.getLogger(__name__)

FORM_SELECTOR = ".ashby-application-form-container"
# Ashby loads reCAPTCHA on every application page, seen or not (spike 3.3 and 4c).
_ALWAYS_PRESENT_CHECK = "recaptcha"
# Ashby's system paths, renamed where stored answers know the field by another name.
_FIELD_NAMES = {"_systemfield_email": "email"}
_RESUME = "_systemfield_resume"
_MAX_PASSES = 3  # an answer can reveal further questions

# The questions of the form, in page order. Read only.
_SCAN_JS = r"""
() => {
  const text = el => {
    if (!el) return '';
    const copy = el.cloneNode(true);
    copy.querySelectorAll('[aria-hidden="true"]').forEach(n => n.remove());
    return copy.textContent.replace(/\s+/g, ' ').trim().replace(/\s*\*$/, '');
  };
  const path = el => {
    if (el.id) return `[id="${CSS.escape(el.id)}"]`;
    const steps = [];
    for (let n = el; n && n !== document.body; n = n.parentElement) {
      const same = [...n.parentElement.children].filter(c => c.tagName === n.tagName);
      steps.unshift(`${n.tagName.toLowerCase()}:nth-of-type(${same.indexOf(n) + 1})`);
    }
    return 'body > ' + steps.join(' > ');
  };
  const labelFor = el => text(
    (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.closest('label')
  ) || el.getAttribute('aria-label') || el.value;
  const marked = title => /\*\s*$/.test(title.textContent)
    || /required/i.test(title.getAttribute('class') || '')
    || getComputedStyle(title, '::after').content.includes('*');
  const textTypes = ['', 'text', 'email', 'tel', 'url', 'number', 'date'];
  const out = [];
  const entries = document.querySelectorAll(
    '.ashby-application-form-container .ashby-application-form-field-entry, '
    + '.ashby-survey-form-container .ashby-application-form-field-entry');
  for (const entry of entries) {
    const title = entry.querySelector('.ashby-application-form-question-title');
    const label = text(title);
    if (!label || !entry.checkVisibility()) continue;
    const resume = entry.querySelector('[id="_systemfield_resume"]');
    if (!resume && /autofill/i.test(entry.textContent)) continue;
    const controls = [...entry.querySelectorAll('input, textarea, select')].filter(el => {
      const type = (el.getAttribute('type') || '').toLowerCase();
      if (['hidden', 'submit', 'button', 'reset', 'image'].includes(type)) return false;
      if (el.disabled || el.getAttribute('aria-hidden') === 'true') return false;
      if (/captcha/i.test(`${el.name} ${el.id}`)) return false;
      return ['file', 'radio', 'checkbox'].includes(type) || el.checkVisibility();
    });
    const of = type => controls.filter(el => (el.getAttribute('type') || '') === type);
    const files = of('file'), radios = of('radio'), boxes = of('checkbox');
    const combo = controls.find(el => el.getAttribute('role') === 'combobox');
    const area = controls.find(el => el.tagName === 'TEXTAREA');
    const list = controls.find(el => el.tagName === 'SELECT');
    const plain = controls.filter(el => el.tagName === 'INPUT'
      && textTypes.includes((el.getAttribute('type') || '').toLowerCase()));
    let kind = 'unsupported', chosen = controls[0] || null, group = [];
    if (files.length) {
      const file = resume || (files.length === 1 ? files[0] : null);
      if (file) { kind = 'file'; chosen = file; }
    } else if (area) { kind = 'long_text'; chosen = area; }
    else if (list) { kind = 'select'; chosen = list; }
    else if (combo) { kind = 'combobox'; chosen = combo; }
    else if (radios.length) { kind = 'radio'; group = radios; }
    else if (boxes.length) {
      // Buttons beside a checkbox are a yes/no control: a button is never clicked.
      if (!entry.querySelector('button, [role="button"]')) {
        kind = boxes.length === 1 ? 'checkbox' : 'checkbox_group';
        chosen = boxes[0];
        group = kind === 'checkbox_group' ? boxes : [];
      }
    } else if (plain.length === 1) {
      chosen = plain[0];
      const type = (chosen.getAttribute('type') || '').toLowerCase();
      kind = type === 'number' || type === 'date' ? type : 'text';
    }
    const named = (radios[0] || boxes[0]);
    const id = entry.getAttribute('data-field-path')
      || ((radios.length || boxes.length > 1) && named.name)
      || (chosen && (chosen.id || chosen.name)) || normalise_(label);
    let options = group.map(el => ({label: labelFor(el), selector: path(el)}));
    if (kind === 'select') {
      options = [...chosen.options].filter(o => o.value !== '')
        .map(o => ({label: o.textContent.replace(/\s+/g, ' ').trim()}));
    }
    const section = entry.closest('.ashby-application-form-section-container');
    const part = name => section ? text(section.querySelector(`.${name}`)) : '';
    out.push({
      id, kind, label, options,
      description: text(entry.querySelector('.ashby-application-form-question-description')),
      section: part('ashby-application-form-section-header-title'),
      sectionDescription: part('ashby-application-form-section-header-description'),
      boxLabel: kind === 'checkbox' ? labelFor(chosen) : '',
      demographic: !!entry.closest('.ashby-survey-form-container'),
      multiple: !!(chosen && chosen.multiple),
      required: marked(title) || entry.getAttribute('aria-required') === 'true'
        || controls.some(el => el.required || el.getAttribute('aria-required') === 'true'),
      type: chosen ? (chosen.getAttribute('type') || '') : '',
      selector: chosen ? path(chosen) : null,
    });
  }
  return out;

  function normalise_(value) { return value.toLowerCase().replace(/\W+/g, '_'); }
}
"""

_FIELD_TYPES = {
    "text": FieldType.TEXT, "long_text": FieldType.LONG_TEXT, "number": FieldType.NUMBER,
    "date": FieldType.DATE, "file": FieldType.FILE, "checkbox": FieldType.BOOLEAN,
    "checkbox_group": FieldType.MULTI_SELECT, "radio": FieldType.SINGLE_SELECT,
    "select": FieldType.SINGLE_SELECT,
    # Its choices appear only while typing: the stored answer is text.
    "combobox": FieldType.TEXT,
}

# The attached file's name. The page may replace the input once it has the file.
_FILE_JS = r"""
([selector, name]) => {
  const input = document.querySelector(selector);
  if (input && input.files && input.files.length) return input.files[0].name;
  return [...document.querySelectorAll('.ashby-application-form-field-entry')]
    .some(e => e.textContent.includes(name)) ? name : null;
}
"""


def _question(dom: dict[str, Any], known: dict[str, Question]) -> Question:
    name = _FIELD_NAMES.get(dom["id"], dom["id"])
    listed = known.get(name)
    field_type = _FIELD_TYPES.get(dom["kind"], FieldType.UNSUPPORTED)
    if dom["kind"] == "select" and dom["multiple"]:
        field_type = FieldType.MULTI_SELECT
    description = dom["description"]
    if dom["kind"] == "checkbox":
        # What is agreed to may stand beside the box or above the section.
        extra = [dom["sectionDescription"], description, dom["boxLabel"]]
        description = "\n".join(dict.fromkeys(
            p for p in extra if p and words(p) not in (words(dom["label"]), "on")
        ))
    declared = listed.category if listed else (
        Category.DEMOGRAPHIC if dom["demographic"] else Category.GENERAL
    )
    label = dom["label"]
    # Coverage adds the job's location to questions about an unnamed place. Ask with
    # that wording: an answer for one place must not fill another.
    if listed and words(listed.label).startswith(words(label) + LOCATION_QUALIFIER):
        label = listed.label
    return Question(
        field_name=name,
        label=label,
        field_type=field_type,
        required=dom["required"],
        category=classify_category(label, description, declared),
        options=tuple(Option(o["label"], o["label"]) for o in dom["options"]),
        description=description,
        section="demographic" if dom["demographic"] else dom["section"] or "questions",
    )


def read_fields(frame: Any, known: dict[str, Question]) -> list[Field]:
    """The one DOM-to-Question function: every question the open form shows.

    ``known`` holds questions read from this posting before. If not a single question
    carries a required mark that is recognised, all of them count as required: an
    unrecognised marker must never make a form look complete."""
    found: list[dict[str, Any]] = frame.evaluate(_SCAN_JS)
    if found and not any(dom["required"] for dom in found):
        logger.warning("No required mark recognised on the form; treating all as required")
        for dom in found:
            dom["required"] = True
    return [Field(dom, _question(dom, known)) for dom in found]


def _is_resume(item: Field) -> bool:
    if item.dom["id"] == _RESUME:
        return True
    asked = set(normalise_question(item.dom["label"]).split())
    return bool(asked & {"resume", "résumé", "cv"}) and "cover" not in asked


class AshbyPreparer(BasePreparer):
    platform = "ashby"
    form_selector = FORM_SELECTOR
    option_timeout_ms = 5_000      # a combobox looks its choices up

    def form_urls(self, item: QueueItem) -> list[str]:
        """https://jobs.ashbyhq.com/{board_id}/{external_id}/application, then
        item.apply_url (the feed's applyUrl)."""
        urls = []
        if item.board_id and item.external_id:
            urls.append(
                "https://jobs.ashbyhq.com/"
                f"{quote(item.board_id, safe='')}/{quote(item.external_id, safe='')}/application"
            )
        urls.append(item.apply_url)
        return [u for u in dict.fromkeys(urls) if u.startswith(("https://", "http://"))]

    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult:
        try:
            page.goto(request.url, wait_until="domcontentloaded", timeout=self.nav_timeout_ms)
        except PlaywrightError as e:
            if page.is_closed():
                raise
            logger.warning("Item %s: navigation failed: %s", request.item.id, type(e).__name__)
            return self._failed("prepare_failed", "navigation_failed")
        self._settle(page)
        if not request.is_allowed(page.url):
            return self._failed("disallowed_by_rules", "redirected")
        if not is_employer_page(page.url, request.item):
            return self._failed("prepare_failed", "unexpected_page")

        frame = page.main_frame
        appeared = self._wait_for_form(page)
        check = self._check(frame)
        if check["blocking"]:
            return self._human_check(check["name"])
        if not appeared:
            return self._no_form(page, check["name"])

        known = {q.field_name: q for q in request.questions.questions} if request.questions else {}
        fields = self._fill(frame, request, known)
        if not fields:
            # A form with no readable question is never "ready".
            return self._failed("prepare_failed", "no_questions")
        mismatched = self._read_back(frame, request, known, fields)

        after = self._check(frame)
        result = self._result(
            fields, known, mismatched,
            after["name"] or check["name"] or _ALWAYS_PRESENT_CHECK, after["blocking"],
        )
        logger.info(
            "Item %s: %s, filled %d, required unfilled %d, read-back mismatches %d",
            request.item.id, result.outcome.value, len(result.filled),
            len(result.unfilled_required), len(mismatched),
        )
        return result

    def _wait_for_form(self, page: Page) -> bool:
        """The form is built by the page's own scripts."""
        try:
            page.wait_for_selector(
                f"{FORM_SELECTOR} .ashby-application-form-field-entry",
                state="attached", timeout=self.form_timeout_ms,
            )
        except PlaywrightError as e:
            if page.is_closed():
                raise
            logger.debug("No application form: %s", type(e).__name__)
            return False
        return True

    # -- filling --------------------------------------------------------------

    def _fill(self, frame: Any, request: PrepareRequest,
              known: dict[str, Question]) -> dict[str, Field]:
        fields: dict[str, Field] = {}
        for _ in range(_MAX_PASSES):
            new = [f for f in read_fields(frame, known) if f.question.field_name not in fields]
            if not new:
                break
            for item in new:
                fields[item.question.field_name] = item
                self._guarded_fill(frame, item, request, known)
        return fields

    def _guarded_fill(self, frame: Any, item: Field, request: PrepareRequest,
                      known: dict[str, Question]) -> None:
        """One field failing must not stop the others; a closed page stops everything."""
        try:
            self._fill_one(frame, item, request, known.get(item.question.field_name))
        except PlaywrightError as e:
            if frame.page.is_closed():
                raise
            logger.warning(
                "Field %s could not be filled: %s", item.question.field_name, type(e).__name__,
            )
            item.expected = None

    def _fill_one(self, frame: Any, item: Field, request: PrepareRequest,
                  listed: Question | None) -> None:
        kind = item.dom["kind"]
        if kind == "file":
            if _is_resume(item):
                frame.locator(item.dom["selector"]).set_input_files(
                    str(request.resume_path), timeout=self.action_timeout_ms,
                )
                item.expected = request.resume_path.name
        elif kind == "checkbox":
            self._fill_checkbox(frame, item, request, listed)
        elif kind in ("radio", "checkbox_group", "select"):
            self._fill_choice(frame, item, request, listed)
        elif kind != "unsupported":
            match = request.resolve(item.question)
            value = as_text(match.value)
            if match.status != MatchStatus.FILLED or not value:
                return
            if kind == "combobox":
                self._fill_combobox(frame, item, value)
            else:
                frame.locator(item.dom["selector"]).fill(value, timeout=self.action_timeout_ms)
                item.expected = value

    def _fill_checkbox(self, frame: Any, item: Field, request: PrepareRequest,
                       listed: Question | None) -> None:
        if item.question.category == Category.LEGAL:
            tick = self._approved_legal(item, request, listed, [])
        else:
            match = request.resolve(item.question)
            tick = match.status == MatchStatus.FILLED and match.value in (True, "yes", "Yes")
        if tick:
            frame.locator(item.dom["selector"]).check(timeout=self.action_timeout_ms)
            item.expected = True

    def _fill_choice(self, frame: Any, item: Field, request: PrepareRequest,
                     listed: Question | None) -> None:
        options = item.dom["options"]
        labels = [o["label"] for o in options]
        item.question = self._with_options(item.question, labels, listed)
        if len(labels) == 1:
            # A choice with one option is an attestation, whatever its label says.
            wanted = labels if self._approved_legal(item, request, listed, labels) else []
        else:
            wanted = self._chosen(item, request, labels)
        multi = item.question.field_type == FieldType.MULTI_SELECT
        if not wanted or (len(wanted) > 1 and not multi):
            return
        if item.dom["kind"] == "select":
            frame.locator(item.dom["selector"]).select_option(
                label=wanted, timeout=self.action_timeout_ms,
            )
        else:
            for option in options:
                box = frame.locator(option["selector"])
                if option["label"] in wanted:
                    box.check(timeout=self.action_timeout_ms)
                elif item.dom["kind"] == "checkbox_group":
                    box.uncheck(timeout=self.action_timeout_ms)
        item.expected = sorted(wanted)

    def _fill_combobox(self, frame: Any, item: Field, value: str) -> None:
        """Type the stored value and take the one suggestion that matches it."""
        combobox = frame.locator(item.dom["selector"])
        combobox.fill(value, timeout=self.action_timeout_ms)
        listbox = combobox.get_attribute("aria-controls") or combobox.get_attribute("aria-owns")
        scope = frame.locator(f'[id="{listbox}"]') if listbox else frame
        options = scope.locator('[role="option"]:visible')
        try:
            options.first.wait_for(timeout=self.option_timeout_ms)
        except PlaywrightError as e:
            if frame.page.is_closed():
                raise
            logger.debug("No suggestions: %s", type(e).__name__)
        labels = [" ".join(t.split()) for t in options.all_inner_texts()]
        wanted = normalise_question(value)
        found = [x for x in labels if normalise_question(x) == wanted]
        if not found and len(labels) == 1:
            if normalise_question(labels[0]).startswith(wanted + " "):
                found = labels
        if found:
            option = options.nth(labels.index(found[0]))
            # A button in a form submits it unless it says otherwise: never click one.
            if option.evaluate("e => e.tagName !== 'BUTTON' || e.type === 'button'"):
                option.click(timeout=self.action_timeout_ms)
                item.expected = found[0]
                return
        combobox.press("Escape", timeout=self.action_timeout_ms)
        combobox.fill("", timeout=self.action_timeout_ms)

    # -- read back ------------------------------------------------------------

    def _shown(self, frame: Any, item: Field) -> Any:
        """What the page holds now, in the shape of ``item.expected``."""
        kind, timeout = item.dom["kind"], self.action_timeout_ms
        if kind in ("radio", "checkbox_group"):
            return sorted(
                o["label"] for o in item.dom["options"]
                if frame.locator(o["selector"]).is_checked(timeout=timeout)
            )
        if kind == "file":
            return frame.evaluate(_FILE_JS, [item.dom["selector"], item.expected])
        element = frame.locator(item.dom["selector"])
        if kind == "checkbox":
            return bool(element.is_checked(timeout=timeout))
        if kind == "select":
            return sorted(element.evaluate(
                "e => [...e.selectedOptions].map(o => o.textContent.replace(/\\s+/g, ' ').trim())",
                timeout=timeout,
            ))
        return element.input_value(timeout=timeout)

    def _matches(self, frame: Any, item: Field) -> bool:
        try:
            shown = self._shown(frame, item)
        except PlaywrightError as e:
            if frame.page.is_closed():
                raise
            logger.warning(
                "Field %s could not be read back: %s", item.question.field_name, type(e).__name__,
            )
            return False
        expected = item.expected
        if shown is None:
            return False
        if item.dom["type"] == "tel":
            # A phone widget may reformat the number or strip the dial code.
            a, b = re.sub(r"\D", "", expected), re.sub(r"\D", "", shown)
            return a == b or (len(b) >= 7 and a.endswith(b)) or (len(a) >= 7 and b.endswith(a))
        if isinstance(expected, str):
            actual = str(shown).replace("\r\n", "\n").strip()
            return actual == expected.replace("\r\n", "\n").strip()
        return bool(shown == expected)

    def _wrong(self, frame: Any, fields: dict[str, Field]) -> list[Field]:
        return [
            item for item in fields.values()
            if item.expected is not None and not self._matches(frame, item)
        ]

    def _read_back(self, frame: Any, request: PrepareRequest, known: dict[str, Question],
                   fields: dict[str, Field]) -> list[str]:
        """Check every filled field, refill a wrong one once, and report what still differs."""
        for item in self._wrong(frame, fields):
            self._guarded_fill(frame, item, request, known)
        mismatched = []
        for item in self._wrong(frame, fields):
            logger.warning("Read-back mismatch in field %s", item.question.field_name)
            mismatched.append(item.question.field_name)
            item.expected = None
        return mismatched

    # -- result ---------------------------------------------------------------

    def _result(self, fields: dict[str, Field], known: dict[str, Question],
                mismatched: list[str], check_name: str, blocked: bool) -> PrepareResult:
        filled = tuple(name for name, item in fields.items() if item.expected is not None)
        missing = tuple(
            item.question for item in fields.values()
            if item.expected is None and item.question.required
        )
        # Kept for coverage and the next preparation: there is no other source.
        discovered = tuple(
            replace(item.question, label=item.dom["label"])
            for name, item in fields.items() if name not in known
        )
        if blocked:
            outcome, code = PrepareOutcome.HUMAN_CHECK, "human_check"
        elif missing:
            outcome, code = PrepareOutcome.INCOMPLETE, "incomplete"
        else:
            outcome, code = PrepareOutcome.READY, None
        return PrepareResult(
            outcome=outcome,
            filled=filled,
            unfilled_required=missing,
            discovered=discovered,
            submit_selector=None,
            human_check=check_name,
            reason_code=code,
            reason_detail=f"readback_mismatch: {', '.join(mismatched)}" if mismatched else None,
        )


def create_preparer() -> AshbyPreparer:
    return AshbyPreparer()
