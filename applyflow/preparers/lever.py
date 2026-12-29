"""Lever form preparer (#179, #180): fill the hosted form and stop before Submit.

UNVERIFIED. No real Lever application page has been saved, and none was fetched
(``.claude/docs/SPIKE-TASK-032-lever.md``). Field names, labels and layout follow
Lever's public documentation; the tests run on pages written for them, which is
no evidence that a real form is read or filled correctly.

Limits from that spike: nothing clicks a button, presses Enter or submits, and no
``submit_selector`` is ever returned, so the app never submits on Lever. hCaptcha
is reported and never touched. Fields are found by their visible label and control
type; name attributes are only a fallback. What is not recognised stays empty.

There is no question reader: ``page_questions`` turns the open form into questions,
and ``prepare`` returns the ones not known before in ``PrepareResult.discovered``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError

from answers.coverage import LOCATION_QUALIFIER
from answers.matching import classify_category
from answers.models import (
    Category,
    FieldType,
    MatchResult,
    MatchStatus,
    Option,
    Question,
    normalise_question,
)
from applyflow.employer_page import is_employer_page
from applyflow.models import Page, PrepareOutcome, PrepareRequest, PrepareResult, QueueItem

logger = logging.getLogger(__name__)

HOST = "jobs.lever.co"
# Tried in this order; the first that matches is the application form.
FORM_SELECTORS = (
    "form#application-form",
    'form:has(input[type="file"])',
    'form:has(input[name="email"])',
    'form:has(input[type="email"])',
)
_MAX_PASSES = 3  # an answer can reveal further questions

# Normalised labels of the standard fields. Their field names are the ones the
# matcher and stored answers know.
_STANDARD_LABELS = {
    "full name": "name", "name": "name",
    "email": "email", "email address": "email",
    "phone": "phone", "phone number": "phone",
    "current location": "location", "location": "location",
    "current company": "org",
    "linkedin": "linkedin_url", "linkedin url": "linkedin_url",
    "linkedin profile": "linkedin_url",
    "github url": "github_url", "portfolio url": "portfolio_url",
}
# Used only for a control with no visible label.
_NAME_FALLBACK = {
    "resume": "Resume/CV", "name": "Full name", "email": "Email", "phone": "Phone",
    "location": "Current location", "org": "Current company",
    "comments": "Additional information", "urls[LinkedIn]": "LinkedIn URL",
    "urls[GitHub]": "GitHub URL", "urls[Portfolio]": "Portfolio URL",
}
# The wording under which the answers import stores these profile values.
_STORED_AS = {"linkedin_url": "LinkedIn Profile", "portfolio_url": "Portfolio URL"}
_DEMOGRAPHIC = re.compile(
    r"\b(?:gender|race|ethnicity|hispanic|latino|veteran|disability)\b"
)
_KINDS = {
    "text": FieldType.TEXT, "long_text": FieldType.LONG_TEXT,
    "select": FieldType.SINGLE_SELECT, "radio": FieldType.SINGLE_SELECT,
    "multi_select": FieldType.MULTI_SELECT, "checkbox_group": FieldType.MULTI_SELECT,
    "checkbox": FieldType.BOOLEAN, "file": FieldType.FILE,
    "number": FieldType.NUMBER, "date": FieldType.DATE,
}

# A CSS selector for one element. Shared by the scripts below.
_PATH_JS = r"""
  const path = el => {
    const one = s => document.querySelectorAll(s).length === 1 ? s : null;
    const byId = el.id && one(`[id="${CSS.escape(el.id)}"]`);
    if (byId) return byId;
    const name = el.getAttribute('name');
    if (name) {
      const value = ['radio', 'checkbox'].includes(el.type)
        ? `[value="${CSS.escape(el.value)}"]` : '';
      const byName = one(`${el.tagName.toLowerCase()}[name="${CSS.escape(name)}"]${value}`);
      if (byName) return byName;
    }
    const steps = [];
    for (let node = el; node && node !== document.documentElement; node = node.parentElement) {
      const same = [...node.parentElement.children].filter(n => n.tagName === node.tagName);
      steps.unshift(`${node.tagName.toLowerCase()}:nth-of-type(${same.indexOf(node) + 1})`);
    }
    return `html > ${steps.join(' > ')}`;
  };
"""

# Lists the form's fields in page order. Read only.
_SCAN_JS = "form => {" + _PATH_JS + r"""
  const CONTROLS = 'input, textarea, select';
  const raw = el => {
    if (!el) return '';
    const copy = el.cloneNode(true);
    copy.querySelectorAll(`${CONTROLS}, option, button, script, style`).forEach(n => n.remove());
    return copy.textContent.replace(/\s+/g, ' ').trim();
  };
  const MARK = /\s*[*\u2217\u2731]+$/;
  const clean = text => text.replace(MARK, '').trim();
  const skipped = el => {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(type)) return true;
    if (el.getAttribute('aria-hidden') === 'true') return true;
    if (/captcha/i.test(`${el.name} ${el.id}`) || el.closest('.h-captcha')) return true;
    return !['file', 'radio', 'checkbox'].includes(type) && !el.checkVisibility();
  };
  const ownLabelNode = el => (el.id && form.querySelector(`label[for="${CSS.escape(el.id)}"]`))
    || el.closest('label');
  const ownLabel = el => {
    const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/);
    const by = ids.map(id => raw(id && document.getElementById(id))).join(' ').trim();
    if (by) return by;
    const node = ownLabelNode(el);
    const inner = node && node.querySelector('legend, [class*="label" i]');
    return raw(inner && !inner.querySelector(CONTROLS) ? inner : node)
      || el.getAttribute('aria-label') || '';
  };
  // The question text around a field or a group: the nearest wrapper that holds no
  // other field. Without ``loose`` only an element marked as a label counts.
  const heading = (inputs, loose) => {
    const options = inputs.map(ownLabelNode).filter(Boolean);
    for (let node = inputs[0].parentElement; node && node !== form; node = node.parentElement) {
      const controls = [...node.querySelectorAll(CONTROLS)].filter(c => !skipped(c));
      if (controls.some(c => !inputs.includes(c))) return '';
      if (controls.length < inputs.length) continue;
      const marked = [...node.querySelectorAll('legend, [class*="label" i]')].find(
        n => !n.querySelector(CONTROLS) && !options.some(o => o.contains(n)) && raw(n));
      if (marked) return raw(marked);
      if (loose) {
        const copy = node.cloneNode(true);
        copy.querySelectorAll('label, ul, ol, a, [class*="description" i]')
          .forEach(n => n.remove());
        const text = raw(copy);
        if (text) return text;
      }
    }
    return '';
  };
  const description = el => {
    const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/);
    const by = ids.map(id => raw(id && document.getElementById(id))).join(' ').trim();
    if (by) return by;
    for (let node = el.parentElement; node && node !== form; node = node.parentElement) {
      if ([...node.querySelectorAll(CONTROLS)].some(c => c.name !== el.name && !skipped(c))) break;
      const found = node.querySelector('[class*="description" i]');
      if (found) return raw(found);
    }
    return '';
  };
  const marked = el => el.required || el.getAttribute('aria-required') === 'true'
    || !!el.closest('[aria-required="true"]');

  const all = [...form.querySelectorAll(CONTROLS)].filter(el => !skipped(el));
  const done = new Set(), out = [];
  for (const el of all) {
    if (done.has(el)) continue;
    const type = (el.getAttribute('type') || '').toLowerCase();
    const group = ['radio', 'checkbox'].includes(type) && el.name
      ? all.filter(o => o.type === el.type && o.name === el.name) : [el];
    group.forEach(o => done.add(o));
    const own = ownLabel(el);
    let label = own, kind = 'unsupported', options = [];
    if (type === 'radio' || type === 'checkbox') {
      const around = heading(group, type === 'radio' || group.length > 1);
      const alone = type === 'checkbox' && group.length === 1
        && (!around || clean(around) === clean(own));
      if (alone) {
        kind = 'checkbox';
        label = own || around;
      } else {
        kind = type === 'radio' ? 'radio' : 'checkbox_group';
        label = around;
        options = group.map(o => ({label: clean(ownLabel(o) || o.value), selector: path(o)}));
      }
    } else {
      if (!label) label = heading([el], true);
      if (el.tagName === 'SELECT') {
        kind = el.multiple ? 'multi_select' : 'select';
        options = [...el.options].filter(o => o.value !== '' && !o.disabled)
          .map(o => ({label: o.textContent.replace(/\s+/g, ' ').trim()}));
      } else if (el.tagName === 'TEXTAREA') kind = 'long_text';
      else if (type === 'file') kind = 'file';
      else if (['', 'text', 'email', 'tel', 'url'].includes(type)) kind = 'text';
      else if (type === 'number' || type === 'date') kind = type;
    }
    out.push({
      key: path(el), selector: path(el), kind, type, options,
      name: el.getAttribute('name') || '', id: el.id || '', disabled: el.disabled,
      label: clean(label), description: description(el),
      required: group.some(marked) || MARK.test(label),
      demographic: !!el.closest('[class*="eeo" i], [id*="eeo" i], [class*="demographic" i]'),
    });
  }
  return out;
}
"""

# Which human check is on the page, and whether it stands in the way of the form.
_CHECK_JS = r"""
formSelector => {
  const widgets = '.h-captcha, [data-hcaptcha-widget-id], .g-recaptcha, .cf-turnstile,'
    + ' #challenge-form';
  const kindOf = text => /hcaptcha|h-captcha/i.test(text) ? 'hcaptcha'
    : /recaptcha/i.test(text) ? 'recaptcha'
    : /turnstile|challenges\.cloudflare/i.test(text) ? 'turnstile' : null;
  let name = null, blocking = false;
  for (const frame of document.querySelectorAll('iframe')) {
    const kind = kindOf(frame.src);
    if (!kind) continue;
    name = name || kind;
    const box = frame.getBoundingClientRect();
    if (frame.checkVisibility({visibilityProperty: true, opacityProperty: true})
        && box.width >= 250 && box.height >= 250 && box.bottom > 0 && box.right > 0) {
      blocking = true;
    }
  }
  const widget = document.querySelector(widgets);
  if (widget) name = name || kindOf(`${widget.className} ${widget.outerHTML}`) || 'challenge';
  if (/just a moment|verify you are (a )?human/i.test(document.title)) {
    name = name || 'challenge';
    blocking = true;
  }
  const form = formSelector && document.querySelector(formSelector);
  const input = form && [...form.querySelectorAll('input[type="text"], input:not([type])')]
    .find(el => el.checkVisibility());
  if (input) {
    input.scrollIntoView({block: 'center'});
    const box = input.getBoundingClientRect();
    let top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    for (; top && top !== document.body && !top.contains(input); top = top.parentElement) {
      const inside = top.matches('iframe') ? [top] : [...top.querySelectorAll('iframe')];
      const kind = inside.map(f => kindOf(f.src)).find(Boolean);
      if (kind || top.matches(widgets)) {
        blocking = true;
        name = name || kind || 'challenge';
      }
    }
  }
  return {name, blocking};
}
"""

# Visible entries of a suggestion list. Nothing that is or holds a link or a button.
_SUGGESTIONS_JS = "() => {" + _PATH_JS + r"""
  const lists = '[role="option"], [role="listbox"] li, [class*="dropdown-results" i] > *,'
    + ' [class*="suggestion" i], [class*="autocomplete" i] li, .pac-item';
  const active = 'a[href], button, input, select, textarea';
  return [...document.querySelectorAll(lists)]
    .filter(el => el.checkVisibility({visibilityProperty: true})
      && !el.closest('a[href], button') && !el.querySelector(active) && !el.matches(active))
    .map(el => ({selector: path(el), text: el.textContent.replace(/\s+/g, ' ').trim()}))
    .filter(el => el.text);
}
"""


@dataclass
class _Field:
    """One question found on the form, and what was put into it."""

    dom: dict[str, Any]
    question: Question
    expected: Any = None          # what the page must show; None = nothing was filled


def _words(text: str) -> str:
    """Compare option texts. Keeps punctuation: "C++" is not "C"."""
    return " ".join(str(text).casefold().split())


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list | tuple):
        return ", ".join(_as_text(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _field_name(dom: dict[str, Any], label: str) -> str:
    text = normalise_question(label)
    if dom["kind"] == "file":
        if "cover" not in text.split() and {"resume", "résumé", "cv"} & set(text.split()):
            return "resume"
    elif dom["kind"] == "text" and text in _STANDARD_LABELS:
        return _STANDARD_LABELS[text]
    return str(dom["name"] or dom["id"] or text)


def _question(dom: dict[str, Any]) -> Question:
    """The one mapping from a form field on the page to the question contract."""
    label = dom["label"] or _NAME_FALLBACK.get(dom["name"], "")
    field_type = _KINDS.get(dom["kind"], FieldType.UNSUPPORTED)
    if not label:
        label, field_type = dom["name"] or dom["id"], FieldType.UNSUPPORTED
    name = _field_name(dom, label)
    demographic = dom["demographic"] or bool(_DEMOGRAPHIC.search(normalise_question(label)))
    declared = Category.GENERAL
    if dom["name"].startswith("consent["):
        declared = Category.LEGAL
    elif demographic:
        declared = Category.DEMOGRAPHIC
    return Question(
        field_name=name,
        label=label,
        field_type=field_type,
        required=bool(dom["required"]),
        category=classify_category(label, dom["description"], declared),
        options=tuple(Option(o["label"], o["label"]) for o in dom["options"]),
        description=dom["description"],
        section="demographic" if demographic else "questions",
    )


def page_questions(form: Any) -> list[tuple[dict[str, Any], Question]]:
    """Every field of an open application form (a locator) with its question, in page
    order. Read only. Field names are unique."""
    found, seen = [], set()
    for dom in form.evaluate(_SCAN_JS):
        question = _question(dom)
        name, number = question.field_name, 1
        while name in seen:
            number += 1
            name = f"{question.field_name}#{number}"
        seen.add(name)
        found.append((dom, replace(question, field_name=name)))
    return found


class LeverPreparer:
    platform = "lever"

    nav_timeout_ms = 30_000
    form_timeout_ms = 10_000
    settle_timeout_ms = 3_000
    action_timeout_ms = 3_000
    option_timeout_ms = 5_000      # the location suggestions are looked up
    resume_wait_ms = 2_000         # the page reads the resume and fills fields from it

    def form_urls(self, item: QueueItem) -> list[str]:
        """item.apply_url as the /apply page on jobs.lever.co; nothing for other hosts
        (the EU instance is not supported)."""
        parts = urlsplit(item.apply_url)
        path = parts.path.rstrip("/")
        if parts.scheme != "https" or parts.netloc != HOST or not path:
            return []
        if not path.endswith("/apply"):
            path += "/apply"
        return [urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))]

    def prepare(self, page: Page, request: PrepareRequest) -> PrepareResult:
        try:
            page.goto(request.url, wait_until="domcontentloaded", timeout=self.nav_timeout_ms)
        except PlaywrightError as e:
            if page.is_closed():
                raise
            logger.warning("Item %s: navigation failed: %s", request.item.id, type(e).__name__)
            return self._failed("prepare_failed", "navigation_failed")
        self._settle(page)
        if urlsplit(page.url).netloc != HOST or not request.is_allowed(page.url):
            return self._failed("disallowed_by_rules", "redirected")
        if not is_employer_page(page.url, request.item):
            return self._failed("prepare_failed", "unexpected_page")

        selector = self._find_form(page)
        check = self._check(page, selector)
        if check["blocking"]:
            return self._human_check(check["name"])
        if selector is None:
            return self._no_form(page, check["name"])

        known = {q.field_name: q for q in request.questions.questions} if request.questions else {}
        fields: dict[str, _Field] = {}
        check = self._fill(page, selector, request, known, fields, check)
        mismatched = self._read_back(page, request, fields, refill=not check["blocking"])
        check = self._merge(check, self._check(page, selector))

        result = self._result(request, fields, mismatched, check)
        logger.info(
            "Item %s: %s, filled %d, required unfilled %d, read-back mismatches %d",
            request.item.id, result.outcome.value, len(result.filled),
            len(result.unfilled_required), len(mismatched),
        )
        return result

    # -- page -----------------------------------------------------------------

    def _settle(self, page: Page) -> None:
        for state in ("load", "networkidle"):
            try:
                page.wait_for_load_state(state, timeout=self.settle_timeout_ms)
            except PlaywrightError as e:
                if page.is_closed():
                    raise
                logger.debug("Page did not reach %s: %s", state, type(e).__name__)

    def _find_form(self, page: Page) -> str | None:
        """The selector that matches the application form, or None."""
        waited = 0
        while True:
            for selector in FORM_SELECTORS:
                if page.query_selector(selector):
                    return selector
            if waited >= self.form_timeout_ms:
                return None
            page.wait_for_timeout(200)
            waited += 200

    def _check(self, page: Page, selector: str | None) -> dict[str, Any]:
        check: dict[str, Any] = page.evaluate(_CHECK_JS, selector)
        return check

    @staticmethod
    def _merge(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": first["name"] or second["name"],
            "blocking": first["blocking"] or second["blocking"],
        }

    def _no_form(self, page: Page, check_name: str | None) -> PrepareResult:
        if check_name:
            return self._human_check(check_name)
        if page.locator('input[type="password"]:visible').count():
            return PrepareResult(
                outcome=PrepareOutcome.SIGN_IN_REQUIRED, reason_code="sign_in_required",
            )
        return self._failed("prepare_failed", "form_not_found")

    @staticmethod
    def _failed(code: str, detail: str) -> PrepareResult:
        return PrepareResult(outcome=PrepareOutcome.FAILED, reason_code=code, reason_detail=detail)

    @staticmethod
    def _human_check(name: str | None) -> PrepareResult:
        return PrepareResult(
            outcome=PrepareOutcome.HUMAN_CHECK, human_check=name, reason_code="human_check",
        )

    # -- filling --------------------------------------------------------------

    def _fill(self, page: Page, selector: str, request: PrepareRequest,
              known: dict[str, Question], fields: dict[str, _Field],
              check: dict[str, Any]) -> dict[str, Any]:
        """Fill into ``fields``; stop as soon as a human check blocks the form."""
        form = page.locator(selector).first
        for _ in range(_MAX_PASSES):
            new = [
                (dom, question) for dom, question in page_questions(form)
                if dom["key"] not in fields
            ]
            if not new:
                break
            # The resume first: the page may fill other fields from it.
            new.sort(key=lambda pair: pair[1].field_name != "resume")
            for dom, question in new:
                fields[dom["key"]] = _Field(dom, self._listed(question, known))
            for item in [fields[dom["key"]] for dom, _ in new]:
                if check["blocking"]:
                    continue
                if item.dom["disabled"]:
                    # A check that keeps a control blocked stands in the way.
                    check["blocking"] = bool(check["name"]) and item.question.required
                    continue
                self._guarded_fill(page, item, request)
                if item.question.field_name == "resume" and item.expected is not None:
                    page.wait_for_timeout(self.resume_wait_ms)
                    self._settle(page)
                check = self._merge(check, self._check(page, selector))
        # Report in page order, whatever order they were filled in.
        order = {dom["key"]: i for i, (dom, _) in enumerate(page_questions(form))}
        for key in sorted(fields, key=lambda k: order.get(k, len(order))):
            fields[key] = fields.pop(key)
        return check

    @staticmethod
    def _listed(question: Question, known: dict[str, Question]) -> Question:
        """What was saved about this question from an earlier visit."""
        listed = known.get(question.field_name)
        if listed is None:
            return question
        label = question.label
        # Coverage adds the job's location to questions such as "authorized to work in
        # the country of this role?"; only that wording may be answered.
        if _words(listed.label).startswith(_words(label) + LOCATION_QUALIFIER):
            label = listed.label
        return replace(
            question, label=label, required=question.required or listed.required,
            category=classify_category(label, question.description, listed.category),
        )

    def _guarded_fill(self, page: Page, item: _Field, request: PrepareRequest) -> None:
        """One field failing must not stop the others; a closed page stops everything."""
        try:
            self._fill_one(page, item, request)
        except PlaywrightError as e:
            if page.is_closed():
                raise
            logger.warning(
                "Field %s could not be filled: %s", item.question.field_name, type(e).__name__,
            )
            item.expected = None

    def _fill_one(self, page: Page, item: _Field, request: PrepareRequest) -> None:
        kind, question = item.dom["kind"], item.question
        element = page.locator(item.dom["selector"]).first
        if question.field_type == FieldType.UNSUPPORTED:
            return
        if kind == "file":
            if question.field_name == "resume":
                element.set_input_files(
                    str(request.resume_path), timeout=self.action_timeout_ms,
                )
                item.expected = request.resume_path.name
        elif kind == "checkbox":
            if self._tick(item, request):
                element.check(timeout=self.action_timeout_ms)
                item.expected = True
        elif kind in ("radio", "checkbox_group"):
            self._fill_choices(page, item, request)
        elif kind in ("select", "multi_select"):
            wanted = self._wanted(item, request)
            if wanted and (kind == "multi_select" or len(wanted) == 1):
                element.select_option(label=wanted, timeout=self.action_timeout_ms)
                item.expected = sorted(wanted)
        else:
            value = _as_text(self._value(question, request))
            if not value:
                return
            if question.field_name == "location":
                self._fill_location(page, item, value)
            else:
                element.fill(value, timeout=self.action_timeout_ms)
                item.expected = value

    def _value(self, question: Question, request: PrepareRequest) -> Any:
        """The stored value for a text field, or None."""
        match = request.resolve(question)
        if match.status == MatchStatus.FILLED:
            return match.value
        if question.category != Category.GENERAL:
            return None
        if question.field_name == "name":
            # No "full name" is stored; both halves of it are.
            parts = [
                self._filled(request.resolve(replace(question, field_name=name, label=label)))
                for name, label in (("first_name", "First Name"), ("last_name", "Last Name"))
            ]
            return " ".join(map(str, parts)) if all(parts) else None
        stored_as = _STORED_AS.get(question.field_name)
        if stored_as:
            return self._filled(request.resolve(replace(question, label=stored_as)))
        return None

    @staticmethod
    def _filled(match: MatchResult) -> Any:
        return match.value if match.status == MatchStatus.FILLED else None

    def _approved(self, item: _Field, request: PrepareRequest) -> bool:
        """Whether the exact legal text is approved. Only required ones are asked about."""
        question = item.question
        item.question = replace(question, category=Category.LEGAL)
        if not question.required:
            return False
        parts = (question.label, question.description, *(o.label for o in question.options))
        return request.is_approved("\n".join(p for p in parts if p))

    def _tick(self, item: _Field, request: PrepareRequest) -> bool:
        if item.question.category == Category.LEGAL:
            return self._approved(item, request)
        match = request.resolve(item.question)
        return match.status == MatchStatus.FILLED and match.value in (True, "yes", "Yes")

    def _wanted(self, item: _Field, request: PrepareRequest) -> list[str]:
        """Option labels to choose; empty unless every stored value is offered."""
        labels = [o.label for o in item.question.options]
        if len(labels) == 1:
            # A single choice is an attestation, whatever its label says.
            return labels if self._approved(item, request) else []
        match = request.resolve(item.question)
        if match.status != MatchStatus.FILLED or match.value is None:
            return []
        values = match.value if isinstance(match.value, list | tuple) else [match.value]
        chosen = []
        for value in values:
            found = [label for label in labels if _words(label) == _words(_as_text(value))]
            if not found:
                return []
            chosen.append(found[0])
        return chosen

    def _fill_choices(self, page: Page, item: _Field, request: PrepareRequest) -> None:
        wanted = self._wanted(item, request)
        if not wanted or (item.dom["kind"] == "radio" and len(wanted) > 1):
            return
        for option in item.dom["options"]:
            box = page.locator(option["selector"]).first
            if option["label"] in wanted:
                box.check(timeout=self.action_timeout_ms)
            elif item.dom["kind"] == "checkbox_group":
                box.uncheck(timeout=self.action_timeout_ms)
        item.expected = sorted(wanted)

    def _fill_location(self, page: Page, item: _Field, value: str) -> None:
        """Type the stored place and take the one suggestion that matches it."""
        value = " ".join(value.split())  # typing a newline would press Enter
        element = page.locator(item.dom["selector"]).first
        before = {s["selector"] for s in page.evaluate(_SUGGESTIONS_JS)}
        element.fill("", timeout=self.action_timeout_ms)
        element.press_sequentially(value, timeout=self.action_timeout_ms + 100 * len(value))
        wanted = normalise_question(value)
        waited = 0
        while True:
            shown = [s for s in page.evaluate(_SUGGESTIONS_JS) if s["selector"] not in before]
            found = [s for s in shown if normalise_question(s["text"]) == wanted]
            if found or waited >= self.option_timeout_ms:
                break
            page.wait_for_timeout(200)
            waited += 200
        if not found and len(shown) == 1:
            if normalise_question(shown[0]["text"]).startswith(wanted + " "):
                found = shown
        if found:
            page.locator(found[0]["selector"]).click(timeout=self.action_timeout_ms)
            item.expected = found[0]["text"]
        else:
            element.fill("", timeout=self.action_timeout_ms)

    # -- read back ------------------------------------------------------------

    def _shown(self, page: Page, item: _Field) -> Any:
        """What the page holds now, in the shape of ``item.expected``."""
        kind = item.dom["kind"]
        if kind in ("radio", "checkbox_group"):
            return sorted(
                o["label"] for o in item.dom["options"]
                if page.locator(o["selector"]).first.is_checked(timeout=self.action_timeout_ms)
            )
        if kind == "file":
            # The page may replace the input once it has the file.
            return page.evaluate(
                "([selector, name]) => { const input = document.querySelector(selector);"
                " if (input && input.files.length) return input.files[0].name;"
                " return document.body.innerText.includes(name) ? name : null; }",
                [item.dom["selector"], item.expected],
            )
        element = page.locator(item.dom["selector"]).first
        if kind == "checkbox":
            return bool(element.is_checked(timeout=self.action_timeout_ms))
        if kind in ("select", "multi_select"):
            return sorted(element.evaluate(
                "e => [...e.selectedOptions].map(o => o.textContent.replace(/\\s+/g, ' ')"
                ".trim())", timeout=self.action_timeout_ms,
            ))
        return element.input_value(timeout=self.action_timeout_ms)

    @staticmethod
    def _matches(item: _Field, shown: Any) -> bool:
        expected = item.expected
        if shown is None:
            return False
        if item.dom["type"] == "tel":
            # A phone widget may reformat the number or strip the dial code.
            a, b = re.sub(r"\D", "", expected), re.sub(r"\D", "", shown)
            return a == b or (len(b) >= 7 and a.endswith(b)) or (len(a) >= 7 and b.endswith(a))
        if item.question.field_name == "location":
            # The box may show a shorter or longer form of the chosen suggestion.
            a, b = normalise_question(expected), normalise_question(shown)
            return bool(b) and (a.startswith(b) or b.startswith(a))
        if isinstance(expected, str):
            actual = str(shown).replace("\r\n", "\n").strip()
            return actual == expected.replace("\r\n", "\n").strip()
        return bool(shown == expected)

    def _wrong(self, page: Page, fields: dict[str, _Field]) -> list[_Field]:
        wrong = []
        for item in fields.values():
            if item.expected is None:
                continue
            try:
                shown = self._shown(page, item)
            except PlaywrightError as e:
                if page.is_closed():
                    raise
                logger.warning(
                    "Field %s could not be read back: %s",
                    item.question.field_name, type(e).__name__,
                )
                shown = None
            if not self._matches(item, shown):
                wrong.append(item)
        return wrong

    def _read_back(self, page: Page, request: PrepareRequest, fields: dict[str, _Field],
                   *, refill: bool) -> list[str]:
        """Check every filled field, refill a wrong one once, and report what still differs."""
        if refill:
            for item in self._wrong(page, fields):
                self._guarded_fill(page, item, request)
        mismatched = []
        for item in self._wrong(page, fields):
            logger.warning("Read-back mismatch in field %s", item.question.field_name)
            mismatched.append(item.question.field_name)
            item.expected = None
        return mismatched

    # -- result ---------------------------------------------------------------

    def _result(self, request: PrepareRequest, fields: dict[str, _Field],
                mismatched: list[str], check: dict[str, Any]) -> PrepareResult:
        listed = request.questions.questions if request.questions else ()
        seen = {item.question.field_name for item in fields.values()}
        missing = [
            item.question for item in fields.values()
            if item.expected is None and item.question.required
        ]
        missing += [q for q in listed if q.required and q.field_name not in seen]
        known = {q.field_name for q in listed}
        if check["blocking"]:
            outcome, code = PrepareOutcome.HUMAN_CHECK, "human_check"
        elif missing:
            outcome, code = PrepareOutcome.INCOMPLETE, "incomplete"
        else:
            outcome, code = PrepareOutcome.READY, None
        return PrepareResult(
            outcome=outcome,
            filled=tuple(i.question.field_name for i in fields.values() if i.expected is not None),
            unfilled_required=tuple(missing),
            discovered=tuple(
                i.question for i in fields.values() if i.question.field_name not in known
            ),
            submit_selector=None,  # the app never submits on Lever
            human_check=check["name"],
            reason_code=code,
            reason_detail=f"readback_mismatch: {', '.join(mismatched)}" if mismatched else None,
        )


def create_preparer() -> LeverPreparer:
    return LeverPreparer()
