"""Greenhouse form preparer (SAD-TASK-032 5.7): fill the hosted form and stop before Submit.

What it may touch: form inputs, a select's own control and options, and the file
input. It never clicks a button, never presses Enter (which would submit a form)
and never touches a human check. Every value is read back after filling.
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any
from urllib.parse import quote, urlsplit

from playwright.sync_api import Error as PlaywrightError

from answers.coverage import LOCATION_QUALIFIER
from answers.matching import classify_category
from answers.models import (
    FIELD_KEY_MAP,
    Category,
    FieldType,
    MatchStatus,
    Option,
    Question,
)
from applyflow.employer_page import is_employer_page
from applyflow.models import Page, PrepareOutcome, PrepareRequest, PrepareResult, QueueItem
from applyflow.preparers._common import BasePreparer, as_text, words
from applyflow.preparers._common import Field as _Field
from core.filter import same_place

logger = logging.getLogger(__name__)

FORM_SELECTOR = "form#application-form, form:has(#first_name)"
SUBMIT_SELECTOR = 'form#application-form button[type="submit"]'

# Page ids whose question has another name in the job board's question list.
_API_NAMES = {"candidate-location": "location"}
_DEMOGRAPHIC_IDS = frozenset(
    {"gender", "hispanic_ethnicity", "race", "veteran_status", "disability_status"}
)
# Alternatives to a file upload that the hosted page hides behind "Enter manually".
_ALTERNATIVES = frozenset({"resume_text", "cover_letter_text"})
_MAX_PASSES = 3  # an answer can reveal further questions

# Lists the form's fields in page order. Read only.
_SCAN_JS = r"""
form => {
  const text = el => {
    if (!el) return '';
    const copy = el.cloneNode(true);
    copy.querySelectorAll('[aria-hidden="true"], .required').forEach(n => n.remove());
    return copy.textContent.replace(/\s+/g, ' ').trim().replace(/\s*\*$/, '');
  };
  const byId = id => id ? document.getElementById(id) : null;
  const sel = el => el.id ? `[id="${CSS.escape(el.id)}"]`
    : `[name="${CSS.escape(el.name)}"][value="${CSS.escape(el.value)}"]`;
  const labelFor = el => text(
    (el.id && form.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || el.closest('label')
  ) || el.getAttribute('aria-label') || '';
  const out = [], groups = new Map();
  for (const el of form.querySelectorAll('input, textarea, select')) {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(type)) continue;
    if (el.getAttribute('aria-hidden') === 'true' || el.disabled) continue;
    if (/captcha|turnstile/i.test(`${el.name} ${el.id}`)) continue;
    if (el.closest('.select__menu, .g-recaptcha, .h-captcha, .cf-turnstile')) continue;
    if (type !== 'file' && type !== 'checkbox' && !el.checkVisibility()) continue;
    const demographic = !!el.closest('[class*="eeoc"], [class*="demographic"]');
    let required = el.required || el.getAttribute('aria-required') === 'true';
    if (type === 'checkbox') {
      const set = el.closest('fieldset');
      if (set) {
        const id = set.id || el.name;
        let group = groups.get(set);
        if (!group) {
          const legend = set.querySelector('legend');
          group = {id, kind: 'checkbox_group', label: text(legend), demographic,
                   description: text(byId(`${id}-description`)), options: [],
                   required: set.getAttribute('aria-required') === 'true'
                     || !!(legend && /\*\s*$/.test(legend.textContent))};
          groups.set(set, group);
          out.push(group);
        }
        group.required = group.required || required;
        group.options.push({label: labelFor(el), selector: sel(el)});
        continue;
      }
    }
    const id = el.id || el.name;
    if (!id) continue;
    let kind = 'unsupported', label = labelFor(el);
    if (el.getAttribute('role') === 'combobox') kind = 'select';
    else if (el.tagName === 'TEXTAREA') kind = 'long_text';
    else if (type === 'checkbox') kind = 'checkbox';
    else if (type === 'file') {
      kind = 'file';
      const group = el.closest('[role="group"]');
      if (group) {
        label = text(byId(group.getAttribute('aria-labelledby'))) || label;
        required = required || group.getAttribute('aria-required') === 'true';
      }
    } else if (el.tagName === 'INPUT' && ['', 'text', 'email', 'tel', 'url'].includes(type)) {
      kind = 'text';
    }
    out.push({id, kind, label, required, demographic, type,
              selector: el.id ? `[id="${CSS.escape(el.id)}"]` : `[name="${CSS.escape(el.name)}"]`,
              description: text(byId(`${el.id}-description`)), options: []});
  }
  return out;
}
"""

# The value a select shows: one label, or the sorted labels of a multi-select.
_SELECTED_JS = r"""
(input, multi) => {
  const box = input.closest('.select__value-container');
  if (!box) return null;
  const texts = [...box.querySelectorAll(
    multi ? '.select__multi-value__label' : '.select__single-value'
  )].map(n => n.textContent.replace(/\s+/g, ' ').trim());
  return multi ? texts.sort() : (texts[0] || null);
}
"""

# The attached file's name. The page may replace the input once it has the file.
_FILE_JS = r"""
([selector, name]) => {
  const input = document.querySelector(selector);
  const error = input && document.getElementById(`${input.id}-error`);
  if (error && error.textContent.trim()) return null;
  if (input && input.files.length) return input.files[0].name;
  return [...document.querySelectorAll('[role="group"]')]
    .some(g => g.textContent.includes(name)) ? name : null;
}
"""


def _option_label(field_id: str, label: str) -> str:
    """The phone country list appends the dial code to each name."""
    label = " ".join(label.split())
    return re.sub(r"\s*\+\d+$", "", label) if field_id == "country" else label


class GreenhousePreparer(BasePreparer):
    platform = "greenhouse"
    form_selector = FORM_SELECTOR

    option_timeout_ms = 5_000      # a select's choices; location ones are looked up

    def form_urls(self, item: QueueItem) -> list[str]:
        """https://job-boards.greenhouse.io/{board_id}/jobs/{external_id}, then
        item.apply_url. Never an /embed/ URL: all Greenhouse hosts disallow it."""
        urls = []
        if item.board_id and item.external_id:
            urls.append(
                "https://job-boards.greenhouse.io/"
                f"{quote(item.board_id, safe='')}/jobs/{quote(item.external_id, safe='')}"
            )
        urls.append(item.apply_url)
        return [
            url for url in dict.fromkeys(urls)
            if url.startswith(("https://", "http://")) and "/embed/" not in urlsplit(url).path
        ]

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

        frame = self._find_form(page)
        check = self._check(page.main_frame)
        if frame is None:
            return self._no_form(check["name"])
        if not is_employer_page(frame.url, request.item):
            return self._failed("prepare_failed", "unexpected_page")
        if frame != page.main_frame:
            if not request.is_allowed(frame.url):
                return self._failed("disallowed_by_rules", "framed_form")
            inner = self._check(frame)
            check = {
                "name": check["name"] or inner["name"],
                "blocking": check["blocking"] or inner["blocking"],
            }
        if check["blocking"]:
            return self._human_check(check["name"])

        known = {q.field_name: q for q in request.questions.questions} if request.questions else {}
        fields = self._fill(frame, request, known)
        mismatched = self._read_back(frame, request, known, fields)

        after = self._check(frame)
        result = self._result(
            request, fields, mismatched, after["name"] or check["name"], after["blocking"],
        )
        if (
            frame == page.main_frame
            and result.outcome != PrepareOutcome.HUMAN_CHECK
            and frame.locator(SUBMIT_SELECTOR).count() == 1
        ):
            result = replace(result, submit_selector=SUBMIT_SELECTOR)
        if result.outcome != PrepareOutcome.HUMAN_CHECK:
            result = replace(result, typed=self._typed_reader(frame, known, fields))
        logger.info(
            "Item %s: %s, filled %d, required unfilled %d, read-back mismatches %d",
            request.item.id, result.outcome.value, len(result.filled),
            len(result.unfilled_required), len(mismatched),
        )
        return result

    # -- page -----------------------------------------------------------------

    def _find_form(self, page: Page) -> Any:
        """The frame holding the application form, or None."""
        waited = 0
        while True:
            for frame in page.frames:
                try:
                    if frame.query_selector(FORM_SELECTOR):
                        return frame
                except PlaywrightError as e:
                    if page.is_closed():
                        raise
                    logger.debug("Frame not readable: %s", type(e).__name__)
            if waited >= self.form_timeout_ms:
                return None
            page.wait_for_timeout(200)
            waited += 200

    # -- filling --------------------------------------------------------------

    def _fill(self, frame: Any, request: PrepareRequest,
              known: dict[str, Question]) -> dict[str, _Field]:
        form = frame.locator(FORM_SELECTOR).first
        fields: dict[str, _Field] = {}
        for _ in range(_MAX_PASSES):
            new = [d for d in form.evaluate(_SCAN_JS) if d["id"] not in fields]
            if not new:
                break
            for dom in new:
                item = _Field(dom, self._question(dom, known))
                fields[dom["id"]] = item
                self._guarded_fill(frame, item, request, known)
        return fields

    def _guarded_fill(self, frame: Any, item: _Field, request: PrepareRequest,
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

    def _question(self, dom: dict[str, Any], known: dict[str, Question]) -> Question:
        name = _API_NAMES.get(dom["id"], dom["id"])
        listed = known.get(name)
        kind = dom["kind"]
        if kind == "select":
            multi = listed is not None and listed.field_type == FieldType.MULTI_SELECT
            field_type = FieldType.MULTI_SELECT if multi else FieldType.SINGLE_SELECT
        else:
            field_type = {
                "text": FieldType.TEXT, "long_text": FieldType.LONG_TEXT,
                "checkbox": FieldType.BOOLEAN, "checkbox_group": FieldType.MULTI_SELECT,
                "file": FieldType.FILE,
            }.get(kind, FieldType.UNSUPPORTED)
        demographic = dom["demographic"] or dom["id"] in _DEMOGRAPHIC_IDS
        declared = listed.category if listed else (
            Category.DEMOGRAPHIC if demographic else Category.GENERAL
        )
        label = dom["label"] or (listed.label if listed else name)
        # Coverage adds the job's location to questions such as "authorized to work
        # in the country of this role?". Ask with that wording: the page's own would
        # be refused, because an answer for one place must not fill another.
        if listed and words(listed.label).startswith(words(label) + LOCATION_QUALIFIER):
            label = listed.label
        return Question(
            field_name=name,
            label=label,
            field_type=field_type,
            required=bool(dom["required"] or (listed and listed.required)),
            category=classify_category(label, dom["description"], declared),
            options=tuple(Option(o["label"], o["label"]) for o in dom["options"]),
            description=dom["description"],
            section=listed.section if listed else (
                "demographic" if demographic else "questions"
            ),
        )

    def _fill_one(self, frame: Any, item: _Field, request: PrepareRequest,
                  listed: Question | None) -> None:
        kind = item.dom["kind"]
        if kind == "file":
            if item.question.field_name == "resume":
                self._upload(frame, item, request)
        elif kind == "select":
            if item.dom["id"] == "candidate-location":
                self._fill_location(frame, item, request)
            else:
                self._fill_select(frame, item, request, listed)
        elif kind == "checkbox_group":
            self._fill_checkbox_group(frame, item, request, listed)
        elif kind == "checkbox":
            self._fill_checkbox(frame, item, request, listed)
        elif kind in ("text", "long_text"):
            value = self.wanted_text(item, request)
            if value:
                frame.locator(item.dom["selector"]).first.fill(
                    value, timeout=self.action_timeout_ms,
                )
                item.expected = value

    # -- decisions, shared with the helper extension (applyflow/helper.py) --------

    @staticmethod
    def wanted_text(item: _Field, request: PrepareRequest) -> str:
        if item.question.field_type not in (FieldType.TEXT, FieldType.LONG_TEXT):
            item.question = replace(item.question, field_type=FieldType.TEXT)
        match = request.resolve(item.question)
        return as_text(match.value) if match.status == MatchStatus.FILLED else ""

    def wanted_tick(self, item: _Field, request: PrepareRequest,
                    listed: Question | None) -> bool:
        if item.question.category == Category.LEGAL:
            return self._approved_legal(item, request, listed, [])
        match = request.resolve(item.question)
        return match.status == MatchStatus.FILLED and match.value in (True, "yes", "Yes")

    def wanted_boxes(self, item: _Field, request: PrepareRequest, listed: Question | None,
                     labels: list[str]) -> list[str]:
        item.question = self._with_options(item.question, labels, listed)
        if len(labels) == 1 and item.question.category == Category.LEGAL:
            return labels if self._approved_legal(item, request, listed, labels) else []
        return self._chosen(item, request, labels)

    def wanted_options(self, item: _Field, request: PrepareRequest, listed: Question | None,
                       labels: list[str], multi: bool) -> list[str]:
        item.question = self._with_options(item.question, labels, listed)
        if multi:
            item.question = replace(item.question, field_type=FieldType.MULTI_SELECT)
        if len(labels) == 1:
            # A select with one option is an attestation, whatever its label says.
            wanted = labels if self._approved_legal(item, request, listed, labels) else []
        else:
            wanted = self._chosen(item, request, labels)
        return wanted if multi or len(wanted) < 2 else []

    # -- acting on the page ---------------------------------------------------

    def _upload(self, frame: Any, item: _Field, request: PrepareRequest) -> None:
        frame.locator(item.dom["selector"]).first.set_input_files(
            str(request.resume_path), timeout=self.action_timeout_ms,
        )
        item.expected = request.resume_path.name

    def _fill_checkbox(self, frame: Any, item: _Field, request: PrepareRequest,
                       listed: Question | None) -> None:
        if self.wanted_tick(item, request, listed):
            frame.locator(item.dom["selector"]).first.check(timeout=self.action_timeout_ms)
            item.expected = True

    def _fill_checkbox_group(self, frame: Any, item: _Field, request: PrepareRequest,
                             listed: Question | None) -> None:
        options = item.dom["options"]
        labels = [o["label"] for o in options]
        wanted = self.wanted_boxes(item, request, listed, labels)
        if not wanted:
            return
        for option in options:
            frame.locator(option["selector"]).first.set_checked(
                option["label"] in wanted, timeout=self.action_timeout_ms,
            )
        item.expected = sorted(wanted)

    # -- selects (react-select) ----------------------------------------------

    @staticmethod
    def _options(frame: Any, field_id: str) -> Any:
        return frame.locator(f'[id^="react-select-{field_id}-option-"]')

    def _wait_options(self, frame: Any, field_id: str) -> list[str]:
        options = self._options(frame, field_id)
        try:
            options.first.wait_for(state="visible", timeout=self.option_timeout_ms)
        except PlaywrightError as e:
            if frame.page.is_closed():
                raise
            logger.debug("No options for %s: %s", field_id, type(e).__name__)
            return []
        return [_option_label(field_id, text) for text in options.all_inner_texts()]

    def _open_menu(self, frame: Any, item: _Field) -> list[str]:
        combobox = frame.locator(item.dom["selector"]).first
        if combobox.get_attribute("aria-expanded") != "true":
            combobox.locator(
                "xpath=ancestor::div[contains(@class, 'select__control')][1]"
            ).click(timeout=self.action_timeout_ms)
        return self._wait_options(frame, item.dom["id"])

    def _close_menu(self, frame: Any, item: _Field) -> None:
        combobox = frame.locator(item.dom["selector"]).first
        if combobox.get_attribute("aria-expanded") == "true":
            combobox.press("Escape", timeout=self.action_timeout_ms)

    def _click_option(self, frame: Any, item: _Field, labels: list[str], label: str) -> None:
        self._options(frame, item.dom["id"]).nth(labels.index(label)).click(
            timeout=self.action_timeout_ms,
        )

    def _is_multi(self, frame: Any, item: _Field) -> bool:
        return item.question.field_type == FieldType.MULTI_SELECT or bool(
            frame.locator(item.dom["selector"]).first.locator(
                "xpath=ancestor::div[contains(@class, 'select__value-container--is-multi')]"
            ).count()
        )

    def _fill_select(self, frame: Any, item: _Field, request: PrepareRequest,
                     listed: Question | None) -> None:
        labels = self._open_menu(frame, item)
        if not labels:
            return
        multi = self._is_multi(frame, item)
        self._close_menu(frame, item)
        wanted = self.wanted_options(item, request, listed, labels, multi)
        if not wanted:
            return
        for label in wanted:
            current = self._open_menu(frame, item)
            if label in current:  # a multi-select no longer offers what is already chosen
                self._click_option(frame, item, current, label)
        self._close_menu(frame, item)
        item.expected = sorted(wanted) if multi else wanted[0]

    def _fill_location(self, frame: Any, item: _Field, request: PrepareRequest) -> None:
        """Type the stored place and take the one suggestion that matches it."""
        value = self.wanted_text(item, request)
        if not value:
            return
        combobox = frame.locator(item.dom["selector"]).first
        # The lookup knows full names only: "Austin, TX" finds nothing, "Austin" does.
        for term in dict.fromkeys((value, value.split(",")[0].strip())):
            # Seen on a real form: the first text put into the box is looked up but the
            # list stays shut. After clearing it first, the list opens.
            combobox.fill("", timeout=self.action_timeout_ms)
            combobox.fill(term, timeout=self.action_timeout_ms)
            labels = self._wait_options(frame, item.dom["id"])
            found = [x for x in labels if same_place(value, x)]
            if len(found) == 1:
                self._click_option(frame, item, labels, found[0])
                item.expected = found[0]
                return
        self._close_menu(frame, item)
        combobox.fill("", timeout=self.action_timeout_ms)

    # -- read back ------------------------------------------------------------

    def _shown(self, frame: Any, item: _Field) -> Any:
        """What the page holds now, in the shape of ``item.expected``."""
        kind = item.dom["kind"]
        if kind == "checkbox_group":
            return sorted(
                o["label"] for o in item.dom["options"]
                if frame.locator(o["selector"]).first.is_checked(timeout=self.action_timeout_ms)
            )
        if kind == "file":
            return frame.evaluate(_FILE_JS, [item.dom["selector"], item.expected])
        element = frame.locator(item.dom["selector"]).first
        if kind == "checkbox":
            return bool(element.is_checked(timeout=self.action_timeout_ms))
        if kind == "select":
            return element.evaluate(
                _SELECTED_JS, isinstance(item.expected, list), timeout=self.action_timeout_ms,
            )
        return element.input_value(timeout=self.action_timeout_ms)

    @staticmethod
    def _matches(item: _Field, shown: Any) -> bool:
        expected = item.expected
        if shown is None:
            return False
        if item.dom["id"] == "country":
            # The closed control may show the flag and dial code instead of the name.
            return bool(shown)
        if item.dom.get("type") == "tel":
            # The phone widget may reformat the number or strip the dial code.
            a, b = re.sub(r"\D", "", expected), re.sub(r"\D", "", shown)
            return a == b or (len(b) >= 7 and a.endswith(b)) or (len(a) >= 7 and b.endswith(a))
        if isinstance(expected, str):
            actual = str(shown).replace("\r\n", "\n").strip()
            return actual == expected.replace("\r\n", "\n").strip()
        return bool(shown == expected)

    def _read(self, frame: Any, item: _Field) -> Any:
        try:
            return self._shown(frame, item)
        except PlaywrightError as e:
            if frame.page.is_closed():
                raise
            logger.warning(
                "Field %s could not be read back: %s", item.question.field_name, type(e).__name__,
            )
            return None

    def _wrong(self, frame: Any, fields: dict[str, _Field]) -> list[_Field]:
        return [
            item for item in fields.values()
            if item.expected is not None and not self._matches(item, self._read(frame, item))
        ]

    def _read_back(self, frame: Any, request: PrepareRequest, known: dict[str, Question],
                   fields: dict[str, _Field]) -> list[str]:
        """Check every filled field, refill a wrong one once, and report what still differs."""
        for item in self._wrong(frame, fields):
            self._guarded_fill(frame, item, request, known)
        mismatched = []
        for item in self._wrong(frame, fields):
            logger.warning("Read-back mismatch in field %s", item.question.field_name)
            mismatched.append(item.question.field_name)
            item.expected = None
        country = fields.get("country")
        if country and country.expected is None and country.dom["kind"] == "select":
            country.prefilled = bool(self._read(frame, country))
        return mismatched

    # -- the owner's own entries ----------------------------------------------

    def _typed_reader(self, frame: Any, known: dict[str, Question], fields: dict[str, _Field]):
        """See PrepareResult.typed. A value the page put there itself does not count."""
        address = frame.url.split("#")[0]
        first: dict[str, Any] = {}

        def read() -> list[tuple[Question, Any]] | None:
            form = frame.locator(FORM_SELECTOR)
            if (frame.is_detached() or frame.url.split("#")[0] != address
                    or not form.count()):
                return None
            for dom in form.first.evaluate(_SCAN_JS):
                if dom["id"] not in fields:         # an answer revealed it
                    fields[dom["id"]] = _Field(dom, self._question(dom, known))
            # Text still being typed is unfinished.
            focused = frame.evaluate("() => document.activeElement?.id || ''")
            found = []
            for item in fields.values():
                if item.expected is not None or item.prefilled or not self._is_own(item, known):
                    continue
                value = self._entered(frame, item)
                if value == first.setdefault(item.dom["id"], value) or not value:
                    continue
                if item.dom["kind"] in ("text", "long_text") and item.dom["id"] == focused:
                    continue
                found.append((item.question, value))
            return found

        try:
            read()                                  # remember what is there now
        except PlaywrightError as e:
            if frame.page.is_closed():
                raise
            logger.debug("The empty fields could not be read: %s", type(e).__name__)
            return None
        return read

    @staticmethod
    def _is_own(item: _Field, known: dict[str, Question]) -> bool:
        """A question of the employer's, with an answer that can serve its other jobs.
        Fields the site adds itself, such as an emailed security code, are not (#250)."""
        name = item.question.field_name
        if name not in known and not name.startswith("question_"):
            return False
        if name in FIELD_KEY_MAP or name == "country" or name.startswith("cover_letter"):
            return False
        return name not in _ALTERNATIVES and item.dom["kind"] in (
            "text", "long_text", "select", "checkbox_group")

    def _entered(self, frame: Any, item: _Field) -> Any:
        if item.dom["kind"] == "select":
            multi = self._is_multi(frame, item)
            if multi and item.question.field_type != FieldType.MULTI_SELECT:
                item.question = replace(item.question, field_type=FieldType.MULTI_SELECT)
            return frame.locator(item.dom["selector"]).first.evaluate(
                _SELECTED_JS, multi, timeout=self.action_timeout_ms)
        value = self._shown(frame, item)
        return value.strip() if isinstance(value, str) else value

    # -- result ---------------------------------------------------------------

    def _result(self, request: PrepareRequest, fields: dict[str, _Field],
                mismatched: list[str], check_name: str | None,
                blocked: bool) -> PrepareResult:
        listed = request.questions.questions if request.questions else ()
        filled = []
        missing = []
        for item in fields.values():
            if item.expected is not None:
                filled.append(item.question.field_name)
            elif item.question.required and not item.prefilled:
                missing.append(item.question)
        seen = {item.question.field_name for item in fields.values()}
        missing += [
            q for q in listed
            if q.required and q.field_name not in seen and q.field_name not in _ALTERNATIVES
        ]
        if blocked:
            outcome, code = PrepareOutcome.HUMAN_CHECK, "human_check"
        elif missing:
            outcome, code = PrepareOutcome.INCOMPLETE, "incomplete"
        else:
            outcome, code = PrepareOutcome.READY, None
        return PrepareResult(
            outcome=outcome,
            filled=tuple(filled),
            unfilled_required=tuple(missing),
            human_check=check_name,
            reason_code=code,
            reason_detail=f"readback_mismatch: {', '.join(mismatched)}" if mismatched else None,
        )


def create_preparer() -> GreenhousePreparer:
    return GreenhousePreparer()
