"""Answers for a form the helper extension reads in the owner's own browser (#254).

The extension only reports what is on the form and does what it is told. Every decision
is made here, with the rules of the Greenhouse preparer, so the two cannot drift apart.
What the extension sends comes from a web page: it is checked, never trusted, and values
are never logged.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from answers.models import Question
from applyflow.employer_page import is_employer_page
from applyflow.evidence import MAX_TEXT, PATTERNS_FILE
from applyflow.models import ItemState, PrepareRequest, QueueItem
from applyflow.preparers._common import Field
from applyflow.preparers.greenhouse import GreenhousePreparer, _option_label
from applyflow.queue_service import QueueError, QueueService
from applyflow.states import InvalidTransition
from core.filter import same_place

logger = logging.getLogger(__name__)

EXTENSION_DIR = Path(__file__).resolve().parent.parent / "extension"
_KINDS = ("text", "long_text", "select", "checkbox", "checkbox_group", "file", "unsupported")
_MAX_FIELDS = 200
_MAX_OPTIONS = 1000
_MAX_LABEL = 20_000


def _text(value: Any, limit: int = _MAX_LABEL) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("text")
    return value


def clean_field(raw: Any) -> dict[str, Any]:
    """One field as greenhouse._SCAN_JS describes it. ValueError."""
    if not isinstance(raw, dict) or raw.get("kind") not in _KINDS:
        raise ValueError("field")
    options = raw.get("options") or []
    if not isinstance(options, list) or len(options) > _MAX_OPTIONS:
        raise ValueError("options")
    name = _text(raw.get("id"), 300)
    if not name:
        raise ValueError("id")
    return {
        "id": name, "kind": raw["kind"], "label": _text(raw.get("label") or ""),
        "description": _text(raw.get("description") or ""), "type": _text(raw.get("type") or "", 50),
        "required": raw.get("required") is True, "demographic": raw.get("demographic") is True,
        "multi": raw.get("multi") is True,
        "options": [{"label": _text(o, 2000), "selector": ""} for o in options],
    }


def clean_fields(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > _MAX_FIELDS:
        raise ValueError("fields")
    return [clean_field(field) for field in raw]


class HelperService:
    def __init__(self, queue: QueueService,
                 learn: Callable[[str, Sequence], int] | None = None) -> None:
        self.queue = queue
        self.learn = learn
        self.preparer = GreenhousePreparer()

    def start(self, item_id: int) -> dict[str, Any]:
        """Where the form is. NotFound, QueueError, ResumeError, InvalidTransition."""
        item = self._item(item_id)
        self.queue.check_limit(item_id)
        resume = self.queue.resume.path()
        return {"item_id": item.id, "url": self.preparer.form_urls(item)[0],
                "title": item.title, "company": item.company, "resume": resume.name}

    def answers(self, item_id: int, url: str, fields: list[dict[str, Any]]) -> dict[str, Any]:
        """What to put into these fields: `actions`; the required ones `left` to the owner;
        and `keep`, the ids of fields whose entry serves the company's other jobs. The
        extension reads back only those, so never a one-time code."""
        item = self._item(item_id)
        self._own_page(url, item)
        request, known = self._request(item, url)
        actions, left, keep = [], [], []
        for dom in fields:
            field = Field(dom, self.preparer._question(dom, known))
            action = self._action(field, request, known.get(field.question.field_name))
            if action is not None:
                actions.append({"id": dom["id"], **action})
                if action["do"] == "resume":
                    self.queue.attached(item_id, request.resume_path)
                continue
            if self.preparer._is_own(field, known):
                keep.append(dom["id"])
            if field.question.required:
                left.append({"id": dom["id"], "label": field.question.label})
        logger.info("Helper: item %s, %d of %d fields answered, %d required left",
                    item_id, len(actions), len(fields), len(left))
        return {"actions": actions, "left": left, "keep": keep}

    def _request(self, item: QueueItem, url: str) -> tuple[PrepareRequest, dict[str, Question]]:
        questions = self.queue._questions(item)
        form = questions.questions if questions else ()
        request = PrepareRequest(
            item=item, url=url, resume_path=self.queue.resume.path(),
            resolve=lambda q: self.queue.resolve(item, q, form),
            is_approved=lambda text: (
                self.queue.legal.require(item.company, text).status == "approved"),
            is_allowed=lambda address: True, questions=questions,
        )
        return request, {q.field_name: q for q in form}

    def _action(self, field: Field, request: PrepareRequest,
                listed: Question | None) -> dict[str, Any] | None:
        kind, dom = field.dom["kind"], field.dom
        shown = [o["label"] for o in dom["options"]]
        labels = [_option_label(dom["id"], text) for text in shown]
        if kind == "file":
            return {"do": "resume"} if field.question.field_name == "resume" else None
        if dom["id"] == "candidate-location":
            place = self.preparer.wanted_text(field, request)
            # The lookup knows full names only: "Austin, TX" finds nothing, "Austin" does.
            return {"do": "place", "terms": list(dict.fromkeys(
                (place.split(",")[0].strip(), place)))} if place else None
        if kind in ("text", "long_text"):
            text = self.preparer.wanted_text(field, request)
            return {"do": "text", "value": text} if text else None
        if kind == "checkbox":
            return {"do": "tick"} if self.preparer.wanted_tick(field, request, listed) else None
        if kind == "checkbox_group":
            wanted = self.preparer.wanted_boxes(field, request, listed, labels)
            return {"do": "boxes", "labels": wanted} if wanted else None
        if kind == "select" and labels:
            wanted = self.preparer.wanted_options(field, request, listed, labels, dom["multi"])
            return {"do": "choose", "multi": dom["multi"],
                    "labels": [shown[labels.index(w)] for w in wanted]} if wanted else None
        return None

    def place(self, item_id: int, field: dict[str, Any], labels: list[str]) -> str | None:
        """The one suggestion of the form's place list that is where the owner lives."""
        item = self._item(item_id)
        request, known = self._request(item, item.apply_url)
        value = self.preparer.wanted_text(Field(field, self.preparer._question(field, known)),
                                          request)
        if not value:
            return None
        found = [label for label in labels if same_place(value, label)]
        return found[0] if len(found) == 1 else None

    def finished(self, item_id: int, url: str, text: str,
                 typed: list[tuple[dict[str, Any], Any]]) -> bool:
        """The owner sent the form and this page took its place. True: it confirms the
        application, which is now recorded."""
        item = self.queue.store.get(item_id)
        self._own_page(url, item)
        patterns = json.loads(PATTERNS_FILE.read_text(encoding="utf-8"))["greenhouse"]
        text = text.strip()
        if not text or not (
                any(re.search(p, url) for p in patterns.get("confirm_url", ()))
                or any(re.search(p, text, re.IGNORECASE | re.MULTILINE)
                       for p in patterns.get("confirm_text", ()))):
            logger.info("Helper: the page after the form of item %s is not a confirmation", item_id)
            return False
        self.queue.confirmed_in_own_browser(item_id, text[:MAX_TEXT], url)
        self._keep(item, typed)
        return True

    def _keep(self, item: QueueItem, typed: list[tuple[dict[str, Any], Any]]) -> None:
        """What the owner filled in serves the company's other jobs (#236)."""
        if self.learn is None or not typed:
            return
        questions = self.queue._questions(item)
        known = {q.field_name: q for q in questions.questions} if questions else {}
        entries = []
        for dom, value in typed:
            field = Field(dom, self.preparer._question(dom, known))
            if self.preparer._is_own(field, known) and value:
                labels = [o["label"] for o in dom["options"]]
                if labels:
                    field.question = self.preparer._with_options(
                        field.question, labels, known.get(field.question.field_name))
                entries.append((field.question, value))
        try:
            self.learn(item.company, entries)
        except Exception as e:
            # The application is recorded; losing the answers must not undo that.
            logger.error("Entries of queue item %s not kept: %s", item.id, type(e).__name__)

    def _item(self, item_id: int) -> QueueItem:
        item = self.queue.store.get(item_id)
        if not self.queue.app_can_fill(item.platform, item.apply_url):
            raise QueueError("employer_hosted")
        if self.queue.referrals is not None and self.queue.referrals.link(item_id):
            raise QueueError("referral_link")
        if (item.state != ItemState.PREPARED
                or self.queue.applications.is_applied(item.platform, item.external_id)):
            raise InvalidTransition(f"{item.state}: nothing to apply to")
        return item

    @staticmethod
    def _own_page(url: str, item: QueueItem) -> None:
        """Answers are personal data: only for this posting's own form."""
        if not is_employer_page(url, item):
            raise ValueError("url")
