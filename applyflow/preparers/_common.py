"""What a form preparer needs whatever the platform: the human-check probe, small value
helpers, page checks and answer rules.

Nothing here clicks, presses a key or submits.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, replace
from typing import Any

from playwright.sync_api import Error as PlaywrightError

from answers.models import (
    Category,
    FieldType,
    MatchStatus,
    Option,
    Question,
    normalise_question,
)
from applyflow.models import Page, PrepareOutcome, PrepareRequest, PrepareResult

logger = logging.getLogger(__name__)

# Which human check is on the page, and whether it stands in the way of the form.
CHECK_JS = r"""
formSelector => {
  const kinds = [['recaptcha', /recaptcha/i], ['hcaptcha', /hcaptcha/i],
                 ['turnstile', /turnstile|challenges\.cloudflare/i],
                 ['arkose', /arkoselabs|funcaptcha/i]];
  const widgets = '.g-recaptcha, .h-captcha, .cf-turnstile, [id^="cf-chl"], #challenge-form';
  const frameKind = f => (kinds.find(k => k[1].test(f.src)) || [null])[0];
  let name = null, blocking = false;
  for (const frame of document.querySelectorAll('iframe')) {
    const kind = frameKind(frame);
    if (!kind) continue;
    name = name || kind;
    const box = frame.getBoundingClientRect();
    if (frame.checkVisibility({visibilityProperty: true, opacityProperty: true})
        && box.width >= 250 && box.height >= 250 && box.bottom > 0 && box.right > 0) {
      blocking = true;
    }
  }
  const widget = document.querySelector(widgets);
  if (widget) {
    const cls = `${widget.className} ${widget.id}`;
    name = name || (/g-recaptcha/.test(cls) ? 'recaptcha'
      : /h-captcha/.test(cls) ? 'hcaptcha' : 'turnstile');
  }
  if (/just a moment|verify you are (a )?human/i.test(document.title)) {
    name = name || 'challenge';
  }
  const form = document.querySelector(formSelector);
  const input = form && [...form.querySelectorAll('input[type="text"], input:not([type])')]
    .find(el => el.checkVisibility());
  if (input) {
    input.scrollIntoView({block: 'center'});
    const box = input.getBoundingClientRect();
    let top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    for (; top && top !== document.body && !top.contains(input); top = top.parentElement) {
      const inside = top.matches('iframe') ? [top] : [...top.querySelectorAll('iframe')];
      const kind = inside.map(frameKind).find(Boolean);
      if (kind || top.matches(widgets)) {
        blocking = true;
        name = name || kind || 'challenge';
      }
    }
  }
  return {name, blocking};
}
"""

@dataclass
class Field:
    """One question found on the form, and what was put into it."""

    dom: dict[str, Any]
    question: Question
    expected: Any = None          # what the page must show; None = nothing was filled
    prefilled: bool = False       # the page chose a value itself


def words(text: str) -> str:
    """Compare option texts. Keeps punctuation: "C++" is not "C"."""
    return " ".join(str(text).casefold().split())


def plain(markup: str) -> str:
    return normalise_question(html.unescape(re.sub(r"<[^>]+>", " ", markup)))


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list | tuple):
        return ", ".join(as_text(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


class BasePreparer:
    form_selector: str

    nav_timeout_ms = 30_000
    form_timeout_ms = 10_000
    settle_timeout_ms = 3_000
    action_timeout_ms = 3_000

    def _settle(self, page: Page) -> None:
        """Let the page's scripts take over, or they would wipe what we type."""
        for state in ("load", "networkidle"):
            try:
                page.wait_for_load_state(state, timeout=self.settle_timeout_ms)
            except PlaywrightError as e:
                if page.is_closed():
                    raise
                logger.debug("Page did not reach %s: %s", state, type(e).__name__)

    def _check(self, frame: Any) -> dict[str, Any]:
        check: dict[str, Any] = frame.evaluate(CHECK_JS, self.form_selector)
        return check

    def _no_form(self, check_name: str | None) -> PrepareResult:
        if check_name:
            return self._human_check(check_name)
        return self._failed("prepare_failed", "form_not_found")

    @staticmethod
    def _failed(code: str, detail: str) -> PrepareResult:
        return PrepareResult(outcome=PrepareOutcome.FAILED, reason_code=code, reason_detail=detail)

    @staticmethod
    def _human_check(name: str | None) -> PrepareResult:
        return PrepareResult(
            outcome=PrepareOutcome.HUMAN_CHECK, human_check=name, reason_code="human_check",
        )

    def _approved_legal(self, item: Field, request: PrepareRequest,
                        listed: Question | None, option_labels: list[str]) -> bool:
        """Whether the exact legal text is approved. Only required ones are asked about."""
        item.question = replace(item.question, category=Category.LEGAL)
        if not item.question.required:
            return False
        label, description = item.question.label, item.question.description
        labels = option_labels
        # The question list's wording is what the owner approves ahead of time; use it
        # only when the page says the same thing.
        if listed is not None:
            listed_labels = [o.label for o in listed.options]
            if (
                normalise_question(listed.label) == normalise_question(label)
                and (not listed_labels
                     or list(map(words, listed_labels)) == list(map(words, labels)))
                and (not description
                     or plain(listed.description) == normalise_question(description))
            ):
                label, description = listed.label, listed.description
                labels = listed_labels or labels
        return request.is_approved("\n".join(p for p in (label, description, *labels) if p))

    # -- decisions, shared with the helper extension (applyflow/helper.py) --------

    @staticmethod
    def wanted_text(item: Field, request: PrepareRequest) -> str:
        if item.question.field_type not in (FieldType.TEXT, FieldType.LONG_TEXT):
            item.question = replace(item.question, field_type=FieldType.TEXT)
        match = request.resolve(item.question)
        return as_text(match.value) if match.status == MatchStatus.FILLED else ""

    def wanted_tick(self, item: Field, request: PrepareRequest,
                    listed: Question | None) -> bool:
        if item.question.category == Category.LEGAL:
            return self._approved_legal(item, request, listed, [])
        match = request.resolve(item.question)
        return match.status == MatchStatus.FILLED and match.value in (True, "yes", "Yes")

    def wanted_boxes(self, item: Field, request: PrepareRequest, listed: Question | None,
                     labels: list[str]) -> list[str]:
        item.question = self._with_options(item.question, labels, listed)
        if len(labels) == 1 and item.question.category == Category.LEGAL:
            return labels if self._approved_legal(item, request, listed, labels) else []
        return self._chosen(item, request, labels)

    def wanted_options(self, item: Field, request: PrepareRequest, listed: Question | None,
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

    @staticmethod
    def _with_options(question: Question, labels: list[str],
                      listed: Question | None) -> Question:
        """The page's options, with the question list's values where the texts agree."""
        values = {words(o.label): o.value for o in listed.options} if listed else {}
        options = tuple(Option(text, values.get(words(text), text)) for text in labels)
        return replace(question, options=options)

    @staticmethod
    def _chosen(item: Field, request: PrepareRequest, labels: list[str]) -> list[str]:
        """Option labels the stored answer selects; empty unless every value is offered."""
        match = request.resolve(item.question)
        if match.status != MatchStatus.FILLED or match.value is None:
            return []
        values = match.value if isinstance(match.value, list | tuple) else [match.value]
        chosen = []
        for value in values:
            text = words(as_text(value))
            found = [
                label for label, option in zip(labels, item.question.options, strict=True)
                if option.value == value or words(label) == text
            ]
            if not found:
                return []
            chosen.append(found[0])
        return chosen
