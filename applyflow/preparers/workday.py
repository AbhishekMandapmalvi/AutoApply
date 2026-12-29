"""Workday preparer (#184, SAD-TASK-032 13.8): fill the wizard and stop before Submit.

UNVERIFIED. No signed-in Workday page has ever been saved. Every selector, label and
layout below is an assumption, and the tests run on synthetic pages written for
them, which is no evidence that a real application is read or filled correctly.

Workday's next-step button is also its Submit button. It is therefore clicked only
when its visible text is exactly ``next``, ``save and continue`` or ``continue``
and the page is recognised as a step before the review step. The check and the
click are one script in the page, so nothing can change between them. Anything
unknown, translated or still loading stops the run and leaves the rest to the
owner. The app never signs in, never creates an account, never types on a sign-in
page and never presses Enter.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from answers.matching import classify_category
from answers.models import Category, FieldType, MatchStatus, Question, normalise_question
from applyflow.employer_page import is_employer_page
from applyflow.models import Page, PrepareOutcome, PrepareRequest, PrepareResult, QueueItem
from applyflow.preparers._common import BasePreparer, Field, as_text, words

logger = logging.getLogger(__name__)

NEXT_LABELS = ("next", "save and continue", "continue")
_STEP = re.compile(
    r"my information|my experience|application questions(?: \d+ of \d+)?"
    r"|voluntary disclosures|self identify|self identification"
)
_REVIEW = "review"
_SIGN_IN_STEP = re.compile(r"sign in|create account")
_ATTESTATION = re.compile(
    r"\b(?:consent|agree|acknowledge|certify|attest|declare|terms|understand|confirm)\b"
)
_DEMOGRAPHIC_STEPS = ("voluntary disclosures", "self identify", "self identification")
_STANDARD_LABELS = {
    "first name": "first_name", "legal first name": "first_name", "given name s": "first_name",
    "last name": "last_name", "legal last name": "last_name", "family name": "last_name",
    "preferred name": "preferred_name", "email": "email", "email address": "email",
    "phone": "phone", "phone number": "phone",
}
_EMPTY_CHOICE = ("", "select one")

# Visibility, the visible text of a control, and whether a sign-in control shows.
_HELPERS_JS = r"""
  const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const shown = el => el.checkVisibility({visibilityProperty: true, opacityProperty: true})
    && el.getBoundingClientRect().width > 1 && el.getBoundingClientRect().height > 1;
  const all = (selector, root) => [...(root || document).querySelectorAll(selector)].filter(shown);
  // The text a person reads on a control. '' when that cannot be told for certain:
  // icon only, hidden or generated text, or another accessible name.
  const label = el => {
    const text = norm(el.tagName === 'INPUT' ? el.value : el.innerText);
    if (!text || (el.tagName !== 'INPUT' && norm(el.textContent) !== text)) return '';
    if (el.querySelector('img, canvas, input')) return '';
    for (const node of [el, ...el.querySelectorAll('*')]) {
      for (const pseudo of ['::before', '::after']) {
        const content = getComputedStyle(node, pseudo).content;
        if (!['none', 'normal', '""'].includes(content)) return '';
      }
    }
    const box = el.getBoundingClientRect();
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent.trim()) continue;
      const style = getComputedStyle(node.parentElement);
      const range = document.createRange();
      range.selectNodeContents(node);
      const r = range.getBoundingClientRect();
      if (!shown(node.parentElement) || parseFloat(style.fontSize) < 6
          || /rgba\([^)]*,\s*0\)|transparent/.test(style.color)
          || r.width <= 1 || r.left < box.left - 2 || r.right > box.right + 2
          || r.top < box.top - 4 || r.bottom > box.bottom + 4) return '';
    }
    const by = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
      .map(id => id && document.getElementById(id)).filter(Boolean)
      .map(n => n.textContent).join(' ');
    for (const other of [el.getAttribute('aria-label'), el.getAttribute('title'), by]) {
      if (other && norm(other) !== text) return '';
    }
    return text;
  };
  const uncovered = el => {
    el.scrollIntoView({block: 'center', inline: 'center'});
    const box = el.getBoundingClientRect();
    const top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    return !!top && el.contains(top);
  };
  const enabled = el => !el.disabled && !el.closest('[aria-disabled="true"], [inert]')
    && getComputedStyle(el).pointerEvents !== 'none';
  const signInControls = () => all('input[type="password"], [data-automation-id="password"],'
    + ' [data-automation-id="verifyPassword"], [data-automation-id="signInContent"],'
    + ' [data-automation-id="signInSubmitButton"], [data-automation-id="signInLink"],'
    + ' [data-automation-id="createAccountSubmitButton"],'
    + ' [data-automation-id="createAccountLink"]').length > 0
    || all('h1, h2, h3').some(h => ['sign in', 'create account'].includes(norm(h.innerText)));
"""

# The state of the wizard. With ``expect`` it also clicks the next-step button, but only
# if everything still is what was recognised: read and click cannot be separated.
_STEP_JS = "([nextLabels, expect, url]) => {" + _HELPERS_JS + r"""
  const flows = all('[data-automation-id="applyFlowPage"]');
  const flow = flows[0];
  const stepSelector = '[data-automation-id="progressBarActiveStep"],'
    + ' [data-automation-id="progressBarInactiveStep"],'
    + ' [data-automation-id="progressBarCompletedStep"]';
  const steps = all(stepSelector).map(el => norm(el.innerText));
  const active = all('[data-automation-id="progressBarActiveStep"]').map(el => norm(el.innerText));
  const headings = flow ? all('h2', flow).map(el => norm(el.innerText)) : [];
  const busy = document.readyState !== 'complete' || all('[aria-busy="true"],'
    + ' [data-automation-id*="loading" i], [data-automation-id*="spinner" i],'
    + ' .wd-LoadingPanel').length > 0;
  const next = all('[data-automation-id="bottom-navigation-next-button"]');
  const controls = all('button, a, [role="button"], input[type="submit"], input[type="button"]');
  const rivals = controls.filter(el => !next.includes(el)
    && (nextLabels.includes(label(el)) || /\bsubmit\b/.test(norm(el.innerText || el.value))));
  const state = {
    flows: flows.length, steps, active, headings, busy, signIn: signInControls(),
    buttons: next.length, rivals: rivals.length,
    label: next.length === 1 ? label(next[0]) : '',
    signature: JSON.stringify([active, steps, headings]),
  };
  if (expect === null) return state;
  const button = next[0];
  state.clicked = location.href === url && !busy && !state.signIn && flows.length === 1 && state.signature === expect
    && next.length === 1 && rivals.length === 0 && nextLabels.includes(state.label)
    && ['BUTTON', 'INPUT', 'DIV'].includes(button.tagName) && enabled(button) && uncovered(button)
    && nextLabels.includes(label(button));
  if (state.clicked) button.click();
  return state;
}
"""

# Click the one "Apply" or "Apply Manually" control; never anything inside the wizard.
_ENTRY_JS = "([text, id]) => {" + _HELPERS_JS + r"""
  if (all('[data-automation-id="applyFlowPage"],'
      + ' [data-automation-id="bottom-navigation-next-button"]').length || signInControls()) {
    return 'none';
  }
  const matching = all('a, button, [role="button"]').filter(el => label(el) === text);
  const marked = matching.filter(el => el.getAttribute('data-automation-id') === id);
  const found = marked.length ? marked : matching;
  if (!found.length) return 'none';
  if (found.length > 1) return 'ambiguous';
  if (!enabled(found[0]) || !uncovered(found[0])) return 'none';
  found[0].click();
  return 'clicked';
}
"""

_SIGN_IN_JS = "() => {" + _HELPERS_JS + "return signInControls(); }"

# Lists the fields of the step in page order. Read only.
_SCAN_JS = "flow => {" + _HELPERS_JS + r"""
  const CONTROLS = 'input:not([type="hidden"]):not([type="submit"]):not([type="button"])'
    + ':not([type="password"]):not([type="search"]):not([type="reset"]):not([type="image"]),'
    + ' textarea, select, button[aria-haspopup="listbox"]';
  const path = el => {
    const steps = [];
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      const same = [...n.parentElement.children].filter(c => c.tagName === n.tagName);
      steps.unshift(`${n.tagName.toLowerCase()}:nth-of-type(${same.indexOf(n) + 1})`);
    }
    return `html > ${steps.join(' > ')}`;
  };
  const text = el => el ? el.innerText.replace(/\s+/g, ' ').trim() : '';
  const MARK = /\s*[*\u2217\u2731]+$/;
  const box = el => el.closest('[data-automation-id^="formField"]');
  const own = el => (el.id && flow.querySelector(`label[for="${CSS.escape(el.id)}"]`))
    || el.closest('label');
  const question = (el, group) => {
    const fieldset = el.closest('fieldset');
    const legend = fieldset && fieldset.querySelector('legend');
    const holder = box(el);
    const held = holder && [...holder.querySelectorAll('legend, label')]
      .find(n => !group.some(o => own(o) === n));
    const labelled = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
      .map(id => text(id && document.getElementById(id))).join(' ').trim();
    if (el.type === 'radio' || group.length > 1) return text(legend) || text(held) || labelled;
    return text(own(el)) || labelled || text(held) || text(legend)
      || el.getAttribute('aria-label') || '';
  };
  const described = el => (el.getAttribute('aria-describedby') || '').split(/\s+/)
    .map(id => text(id && document.getElementById(id))).join(' ').trim();
  // Text on the step that belongs to no field: the terms a checkbox refers to.
  const prose = [...flow.querySelectorAll('p, li, [data-automation-id*="richText" i]')]
    .filter(n => shown(n) && !box(n) && !n.querySelector(CONTROLS)
      && !n.closest('[data-automation-id^="progressBar"], label, legend, [role="listbox"]')
      && !(n.parentElement.closest('p, li, [data-automation-id*="richText" i]')))
    .map(text).filter(Boolean).join('\n');
  const usable = el => {
    if (el.getAttribute('aria-hidden') === 'true') return false;
    if (/captcha/i.test(`${el.name} ${el.id}`)) return false;
    if (el.type === 'file') return true;
    if (el.type === 'radio' || el.type === 'checkbox') {
      return el.checkVisibility() || !!(own(el) && shown(own(el)));
    }
    return shown(el);
  };
  const controls = [...flow.querySelectorAll(CONTROLS)].filter(usable);
  const done = new Set(), out = [], holders = new Set();
  for (const el of controls) {
    if (done.has(el)) continue;
    const type = (el.getAttribute('type') || '').toLowerCase();
    const group = (type === 'radio' || type === 'checkbox') && el.name
      ? controls.filter(o => o.type === el.type && o.name === el.name) : [el];
    group.forEach(o => done.add(o));
    if (box(el)) holders.add(box(el));
    let raw = question(el, group);
    let kind = 'unsupported', options = [], filled = false;
    const search = el.getAttribute('role') === 'combobox'
      || el.closest('[data-automation-id*="multiSelect" i], [data-automation-id*="dateSection" i]');
    if (search && el.tagName !== 'BUTTON') {
      const holder = box(el);
      filled = !!el.value || !!(holder && holder.querySelector(
        '[data-automation-id="selectedItem"]'));
    } else if (el.tagName === 'BUTTON') {
      kind = 'dropdown';
    } else if (type === 'radio' || (type === 'checkbox' && group.length > 1)) {
      kind = type === 'radio' ? 'radio' : 'checkbox_group';
      options = group.map(o => ({label: text(own(o)).replace(MARK, '') || o.value,
                                 selector: path(o)}));
      filled = group.some(o => o.checked);
    } else if (type === 'checkbox') {
      kind = 'checkbox';
      filled = el.checked;
    } else if (el.tagName === 'SELECT') {
      kind = 'select';
      options = [...el.options].filter(o => o.value !== '' && !o.disabled)
        .map(o => ({label: o.textContent.replace(/\s+/g, ' ').trim()}));
      filled = el.value !== '';
    } else if (type === 'file') {
      kind = 'file';
      const holder = box(el) || el.parentElement.parentElement;
      filled = el.files.length > 0 || !!holder.querySelector(
        '[data-automation-id^="file-upload-item"], [data-automation-id="delete-file"]');
    } else if (el.tagName === 'TEXTAREA' || ['', 'text', 'email', 'tel', 'url', 'number']
        .includes(type)) {
      kind = el.tagName === 'TEXTAREA' ? 'long_text' : type === 'number' ? 'number' : 'text';
      filled = el.value.trim() !== '';
    }
    const holder = box(el);
    const heading = holder && holder.querySelector('legend, label');
    const required = group.some(o => o.required || o.getAttribute('aria-required') === 'true')
      || !!el.closest('[aria-required="true"]') || MARK.test(raw)
      || (!!heading && MARK.test(text(heading)));
    if (kind === 'file' && holder) raw = `${raw} ${text(heading)}`.trim();
    out.push({
      selector: path(el), kind, type, options, filled, required,
      name: el.getAttribute('name') || el.id
        || (holder && holder.getAttribute('data-automation-id')) || '',
      label: raw.replace(MARK, '').trim(),
      description: [described(el), type === 'checkbox' ? prose : ''].filter(Boolean).join('\n'),
      shown: el.tagName === 'BUTTON' ? text(el) : '',
    });
  }
  // A required question with no control this can read is still a gap.
  for (const holder of flow.querySelectorAll('[data-automation-id^="formField"]')) {
    if (!shown(holder) || [...holders].some(h => holder.contains(h) || h.contains(holder))) continue;
    const head = text(holder.querySelector('legend, label'));
    if (MARK.test(head) || holder.querySelector('[aria-required="true"]')) {
      out.push({selector: path(holder), kind: 'unsupported', type: '', options: [],
                filled: false, required: true, name: holder.getAttribute('data-automation-id'),
                label: head.replace(MARK, '').trim(), description: '', shown: ''});
    }
  }
  return out;
}
"""

_KINDS = {
    "text": FieldType.TEXT, "long_text": FieldType.LONG_TEXT, "number": FieldType.NUMBER,
    "dropdown": FieldType.SINGLE_SELECT, "select": FieldType.SINGLE_SELECT,
    "radio": FieldType.SINGLE_SELECT, "checkbox_group": FieldType.MULTI_SELECT,
    "checkbox": FieldType.BOOLEAN, "file": FieldType.FILE,
}
_FLOW = '[data-automation-id="applyFlowPage"]'


class _Stop(Exception):
    """End the run with this result."""

    def __init__(self, result: PrepareResult) -> None:
        super().__init__(result.outcome.value)
        self.result = result


@dataclass
class _Run:
    deadline: float
    steps: int = 0
    in_wizard: bool = False
    check: str | None = None
    filled: list[str] = field(default_factory=list)
    missing: list[Question] = field(default_factory=list)
    found: list[Question] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)


def step_name(text: str) -> str:
    """The progress bar's text for a step, without its "current step 2 of 6" prefix."""
    return re.sub(r"^(?:current |completed )?step \d+ of \d+ ?", "", normalise_question(text))


def recognise(state: dict[str, Any]) -> str | None:
    """"review", the name of a step before it, or None for anything else. A step is
    recognised only when the progress bar and the one page heading agree and the
    progress bar still ends with a later review step."""
    if state["flows"] != 1 or len(state["active"]) != 1 or len(state["headings"]) != 1:
        return None
    name = step_name(state["active"][0])
    steps = [step_name(text) for text in state["steps"]]
    if normalise_question(state["headings"][0]) != name or not steps or steps[-1] != _REVIEW:
        return None
    if steps.count(name) != 1:
        return None
    if name == _REVIEW:
        return name
    return name if _STEP.fullmatch(name) else None


class WorkdayPreparer(BasePreparer):
    platform = "workday"
    needs_coverage = False
    uses_account = True
    form_selector = _FLOW

    max_steps = 12
    total_timeout_s = 150.0
    step_timeout_ms = 15_000       # for the next step to appear after the click
    stable_ms = 800                # a step must hold still this long before it is used
    poll_ms = 200

    def form_urls(self, item: QueueItem) -> list[str]:
        parts = urlsplit(item.apply_url)
        return [item.apply_url] if parts.scheme in ("http", "https") and parts.netloc else []

    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult:
        run = _Run(deadline=time.monotonic() + self.total_timeout_s)
        try:
            try:
                page.goto(request.url, wait_until="domcontentloaded",
                          timeout=self.nav_timeout_ms)
            except PlaywrightError as e:
                if page.is_closed():
                    raise
                logger.warning("Item %s: navigation failed: %s",
                               request.item.id, type(e).__name__)
                return self._failed("prepare_failed", "navigation_failed")
            self._settle(page)
            self._enter(page, request, run)
            self._walk(page, request, run)
        except _Stop as stop:
            result = stop.result
        except PlaywrightError as e:
            if page.is_closed():
                raise
            logger.warning("Item %s: the page could not be handled: %s",
                           request.item.id, type(e).__name__)
            result = (self._incomplete(run, "page_error") if run.in_wizard
                      else self._failed("prepare_failed", "page_error"))
        logger.info(
            "Item %s: %s (%s) after %d steps, filled %d, required unfilled %d",
            request.item.id, result.outcome.value, result.reason_detail, run.steps,
            len(result.filled), len(result.unfilled_required),
        )
        return result

    # -- results ----------------------------------------------------------------

    def _result(self, run: _Run, outcome: PrepareOutcome, code: str | None,
                detail: str | None) -> PrepareResult:
        return PrepareResult(
            outcome=outcome, filled=tuple(run.filled), unfilled_required=tuple(run.missing),
            discovered=tuple(run.found), submit_selector=None,  # never submitted by the app
            human_check=run.check, steps=max(run.steps, 1), reason_code=code,
            reason_detail=detail,
        )

    def _incomplete(self, run: _Run, detail: str) -> PrepareResult:
        return self._result(run, PrepareOutcome.INCOMPLETE, "incomplete", detail)

    def _stop(self, run: _Run, detail: str) -> _Stop:
        """Hand over to the owner; before the wizard there is nothing to hand over."""
        if run.in_wizard:
            return _Stop(self._incomplete(run, detail))
        return _Stop(self._failed("prepare_failed", detail))

    # -- page guards --------------------------------------------------------------

    def _guard(self, page: Page, request: PrepareRequest, run: _Run) -> None:
        """Sign-in pages, refused addresses and human checks end the run at once."""
        if any(self._asks_to_sign_in(page, frame) for frame in page.frames):
            raise _Stop(PrepareResult(
                outcome=PrepareOutcome.SIGN_IN_REQUIRED, reason_code="sign_in_required",
                steps=max(run.steps, 1),
            ))
        if not request.is_allowed(page.url):
            raise _Stop(self._failed("disallowed_by_rules", "redirected"))
        # The wizard navigates, so this is asked again before every step and field.
        if not is_employer_page(page.url, request.item):
            raise _Stop(self._failed("prepare_failed", "unexpected_page"))
        check = self._check(page)
        run.check = check["name"] or run.check
        if check["blocking"] or (check["name"] and not page.locator(_FLOW).count()):
            raise _Stop(replace(
                self._human_check(check["name"]), filled=tuple(run.filled),
                steps=max(run.steps, 1),
            ))

    @staticmethod
    def _asks_to_sign_in(page: Page, frame: Any) -> bool:
        try:
            return bool(frame.evaluate(_SIGN_IN_JS))
        except PlaywrightError as e:
            if page.is_closed() or frame is page.main_frame:
                raise
            logger.debug("A frame could not be read: %s", type(e).__name__)
            return False

    def _in_time(self, run: _Run) -> None:
        if time.monotonic() > run.deadline:
            raise self._stop(run, "time_limit")

    def _state(self, page: Page) -> dict[str, Any]:
        state: dict[str, Any] = page.evaluate(_STEP_JS, [list(NEXT_LABELS), None, None])
        return state

    def _enter(self, page: Page, request: PrepareRequest, run: _Run) -> None:
        """Press "Apply", then "Apply Manually", until the wizard shows."""
        pending = [("apply manually", "applyManually"), ("apply", "adventureButton")]
        waited = 0
        state: dict[str, Any] = {}
        while True:
            self._in_time(run)
            try:
                self._guard(page, request, run)
                state = self._state(page)
                if state["flows"] and not state["busy"]:
                    if any(_SIGN_IN_STEP.search(step_name(s)) for s in state["active"]):
                        raise _Stop(PrepareResult(
                            outcome=PrepareOutcome.SIGN_IN_REQUIRED,
                            reason_code="sign_in_required",
                        ))
                    run.in_wizard = True
                    return
                for entry in pending:
                    found = page.evaluate(_ENTRY_JS, list(entry))
                    if found == "ambiguous":
                        raise self._stop(run, "ambiguous_apply_button")
                    if found == "clicked":
                        pending.remove(entry)  # each is pressed once
                        waited = 0
                        break
            except PlaywrightError as e:
                if page.is_closed():
                    raise
                logger.debug("Page changed while opening the form: %s", type(e).__name__)
            if waited >= self.form_timeout_ms:
                if state.get("flows") and state["busy"]:
                    run.in_wizard = True  # inside it, but it never finished loading
                    raise self._stop(run, "still_loading")
                raise self._stop(run, "wizard_not_reached")
            page.wait_for_timeout(self.poll_ms)
            waited += self.poll_ms

    def _stable_step(self, page: Page, request: PrepareRequest, run: _Run,
                     previous: str | None) -> dict[str, Any]:
        """The wizard once it differs from ``previous``, is not loading and holds still."""
        waited, still, last = 0, 0, None
        while True:
            self._in_time(run)
            state = None
            try:
                self._guard(page, request, run)
                state = self._state(page)
            except PlaywrightError as e:
                if page.is_closed():
                    raise
                logger.debug("Page changed while it was read: %s", type(e).__name__)
            if state and not state["busy"] and state["signature"] != previous:
                seen = json.dumps(state, sort_keys=True)
                still = still + self.poll_ms if seen == last else 0
                last = seen
                if still >= self.stable_ms:
                    return state
            else:
                still, last = 0, None
            if waited >= self.step_timeout_ms:
                if state and state["busy"]:
                    raise self._stop(run, "still_loading")
                raise self._stop(run, "step_did_not_change" if previous else "unstable_page")
            page.wait_for_timeout(self.poll_ms)
            waited += self.poll_ms

    # -- the wizard ----------------------------------------------------------------

    def _walk(self, page: Page, request: PrepareRequest, run: _Run) -> None:
        previous: str | None = None
        visited: set[str] = set()
        while True:
            state = self._stable_step(page, request, run, previous)
            name = recognise(state)
            if name is None:
                raise self._stop(run, "unknown_step")
            if name in visited:
                raise self._stop(run, "step_repeated")
            visited.add(name)
            run.steps += 1
            if name == _REVIEW:
                # The button here is Submit. It is never touched.
                if run.missing:
                    raise _Stop(self._incomplete(run, "required_unfilled"))
                raise _Stop(self._result(run, PrepareOutcome.READY, None, None))
            if run.steps >= self.max_steps:
                raise self._stop(run, "step_limit")
            self._fill_step(page, request, run, name)
            previous = self._advance(page, request, run, name, state["signature"])

    def _advance(self, page: Page, request: PrepareRequest, run: _Run, name: str,
                 signature: str) -> str:
        """Click the next-step button, or stop. Returns the signature of the step left."""
        self._in_time(run)
        self._settle(page)
        self._guard(page, request, run)
        url = page.url  # the address the guard has just accepted
        state = self._state(page)
        if state["signature"] != signature or recognise(state) != name:
            raise self._stop(run, "step_changed_while_filling")
        if state["busy"]:
            raise self._stop(run, "still_loading")
        if state["buttons"] != 1 or state["rivals"]:
            raise self._stop(run, "ambiguous_next_button")
        if state["label"] not in NEXT_LABELS:
            raise self._stop(run, "unknown_next_button")
        # Every condition above is tested again inside the script that clicks.
        try:
            clicked = page.evaluate(_STEP_JS, [list(NEXT_LABELS), signature, url])["clicked"]
        except PlaywrightError as e:
            if page.is_closed():
                raise
            # The click may have loaded a new page; never click again, only look.
            logger.debug("Page changed during the click: %s", type(e).__name__)
            return signature
        if not clicked:
            raise self._stop(run, "next_button_not_clickable")
        return signature

    def _fill_step(self, page: Page, request: PrepareRequest, run: _Run, name: str) -> None:
        flow = page.locator(_FLOW).locator("visible=true").first
        items: list[Field] = []
        done: set[str] = set()
        for _ in range(3):  # an answer can reveal further questions
            new = [dom for dom in flow.evaluate(_SCAN_JS) if dom["selector"] not in done]
            if not new:
                break
            for dom in new:
                self._in_time(run)
                done.add(dom["selector"])
                item = Field(dom, self._question(dom, name, run), prefilled=dom["filled"])
                items.append(item)
                self._guard(page, request, run)
                try:
                    self._fill_one(page, item, request)
                except PlaywrightError as e:
                    if page.is_closed():
                        raise
                    logger.warning("Field %s could not be filled: %s",
                                   item.question.field_name, type(e).__name__)
                    item.expected = None
        self._settle(page)
        mismatched = []
        for item in items:
            if item.expected is not None and not self._holds(page, item):
                logger.warning("Read-back mismatch in field %s", item.question.field_name)
                mismatched.append(item.question.field_name)
                item.expected = None
        for item in items:
            question = item.question
            run.found.append(question)
            if item.expected is not None:
                run.filled.append(question.field_name)
            elif question.required and not item.prefilled:
                run.missing.append(question)
        if mismatched:
            raise self._stop(run, f"readback_mismatch: {', '.join(mismatched)}")
        if run.missing:
            raise self._stop(run, "required_unfilled")

    def _question(self, dom: dict[str, Any], step: str, run: _Run) -> Question:
        label = dom["label"] or dom["name"]
        kind = _KINDS.get(dom["kind"], FieldType.UNSUPPORTED) if dom["label"] \
            else FieldType.UNSUPPORTED
        text = normalise_question(label)
        name = str(dom["name"] or text)
        if kind == FieldType.FILE:
            tokens = set(text.split())
            if "cover" not in tokens and {"resume", "résumé", "cv"} & tokens:
                name = "resume"
        elif kind == FieldType.TEXT and text in _STANDARD_LABELS:
            name = _STANDARD_LABELS[text]
        base, number = name, 1
        while name in run.seen:
            number += 1
            name = f"{base}#{number}"
        run.seen.add(name)
        demographic = step in _DEMOGRAPHIC_STEPS
        if kind == FieldType.BOOLEAN and _ATTESTATION.search(
                normalise_question(f"{label} {dom['description']}")):
            category = Category.LEGAL
        else:
            category = classify_category(
                label, dom["description"],
                Category.DEMOGRAPHIC if demographic else Category.GENERAL,
            )
        question = Question(
            field_name=name, label=label, field_type=kind, required=bool(dom["required"]),
            category=category, description=dom["description"],
            section="demographic" if demographic else "questions",
        )
        return self._with_options(question, [o["label"] for o in dom["options"]], None)

    def _fill_one(self, page: Page, item: Field, request: PrepareRequest) -> None:
        kind, question, timeout = item.dom["kind"], item.question, self.action_timeout_ms
        element = page.locator(item.dom["selector"])
        if kind == "checkbox" and question.category == Category.LEGAL:
            approved = self._approved_legal(item, request, None, [])
            if item.prefilled:
                # Never unticked; but the app does not move on past an unapproved text.
                item.prefilled = approved or not question.required
                if not item.prefilled:
                    item.question = replace(item.question, required=True)
            elif approved:
                element.check(timeout=timeout)
                item.expected = True
            return
        if item.prefilled or question.field_type == FieldType.UNSUPPORTED:
            return
        if kind == "file":
            if question.field_name == "resume":
                element.set_input_files(str(request.resume_path), timeout=timeout)
                item.expected = request.resume_path.name
        elif kind == "checkbox":
            match = request.resolve(question)
            if match.status == MatchStatus.FILLED and match.value in (True, "yes", "Yes"):
                element.check(timeout=timeout)
                item.expected = True
        elif kind == "dropdown":
            self._fill_dropdown(page, item, request)
        elif kind in ("select", "radio", "checkbox_group"):
            wanted = self._wanted(item, request)
            if not wanted or (kind != "checkbox_group" and len(wanted) > 1):
                return
            if kind == "select":
                element.select_option(label=wanted, timeout=timeout)
            else:
                for option in item.dom["options"]:
                    if option["label"] in wanted:
                        page.locator(option["selector"]).check(timeout=timeout)
            item.expected = sorted(wanted)
        else:
            match = request.resolve(question)
            if match.status != MatchStatus.FILLED:
                return
            value = as_text(match.value)
            if kind != "long_text":
                value = " ".join(value.split())
            if value and element.get_attribute("type", timeout=timeout) != "password":
                element.fill(value, timeout=timeout)
                item.expected = value

    def _wanted(self, item: Field, request: PrepareRequest) -> list[str]:
        labels = [o.label for o in item.question.options]
        if len(labels) == 1:
            # A single choice is an attestation, whatever its label says.
            return labels if self._approved_legal(item, request, None, labels) else []
        if item.question.category == Category.LEGAL and not self._approved_legal(
                item, request, None, labels):
            return []
        return self._chosen(item, request, labels)

    def _fill_dropdown(self, page: Page, item: Field, request: PrepareRequest) -> None:
        """Workday's own dropdown: a button that opens a list of options."""
        timeout = self.action_timeout_ms
        button = page.locator(item.dom["selector"])
        if words(item.dom["shown"]) not in _EMPTY_CHOICE:
            item.prefilled = True
            return
        button.click(timeout=timeout)
        options = page.locator('[role="listbox"]:visible [role="option"]:visible')
        chosen: list[str] = []
        try:
            options.first.wait_for(timeout=timeout)
            labels = [" ".join(t.split()) for t in options.all_inner_texts()]
            offered = [t for t in labels if words(t) not in _EMPTY_CHOICE]
            item.question = self._with_options(item.question, offered, None)
            chosen = self._wanted(item, request)
            if len(chosen) == 1 and labels.count(chosen[0]) == 1:
                option = options.nth(labels.index(chosen[0]))
                if option.evaluate("e => !e.matches('a, button, input')", timeout=timeout):
                    option.click(timeout=timeout)
                    item.expected = chosen[0]
        finally:
            if item.expected is None and options.count():
                button.press("Escape", timeout=timeout)

    def _holds(self, page: Page, item: Field) -> bool:
        """Whether the page shows what was filled."""
        kind, expected, timeout = item.dom["kind"], item.expected, self.action_timeout_ms
        element = page.locator(item.dom["selector"])
        try:
            if kind in ("radio", "checkbox_group"):
                ticked = [o["label"] for o in item.dom["options"]
                          if page.locator(o["selector"]).is_checked(timeout=timeout)]
                return bool(sorted(ticked) == expected)
            if kind == "checkbox":
                return bool(element.is_checked(timeout=timeout))
            if kind == "dropdown":
                return bool(words(element.inner_text(timeout=timeout)) == words(expected))
            if kind == "select":
                shown = element.evaluate(
                    "e => [...e.selectedOptions].map(o => o.textContent.replace(/\\s+/g, ' ')"
                    ".trim())", timeout=timeout)
                return bool(sorted(shown) == expected)
            if kind == "file":
                # The page may replace the input once it has the file.
                return bool(page.evaluate(
                    "([s, name]) => { const i = document.querySelector(s);"
                    " return !!(i && i.files.length && i.files[0].name === name)"
                    " || document.body.innerText.includes(name); }",
                    [item.dom["selector"], expected]))
            shown = element.input_value(timeout=timeout)
            if item.dom["type"] == "tel":
                return bool(re.sub(r"\D", "", shown) == re.sub(r"\D", "", expected))
            return bool(shown.replace("\r\n", "\n").strip() == expected.replace("\r\n", "\n").strip())
        except PlaywrightError as e:
            if page.is_closed():
                raise
            logger.warning("Field %s could not be read back: %s",
                           item.question.field_name, type(e).__name__)
            return False


def create_preparer() -> WorkdayPreparer:
    return WorkdayPreparer()
