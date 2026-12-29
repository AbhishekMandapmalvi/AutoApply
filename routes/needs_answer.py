"""Needs-your-answer endpoints (SAD-TASK-032 6.2).

Every handler only reads and writes the local database: after an answer is stored the
affected postings are re-checked from their stored gaps, so no request fetches anything.
The coverage worker (woken by ``answers_changed``) does the full refresh afterwards.
"""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from datetime import date
from functools import wraps
from typing import Any

from flask import Blueprint, jsonify

from answers import shared
from answers.coverage import COVERAGE_LOCK
from answers.models import (
    FIELD_KEY_MAP,
    SENSITIVE_CATEGORIES,
    SENSITIVE_KEYS,
    Category,
    FieldType,
    NewAnswer,
    Option,
    Question,
    normalise_question,
)
from db.errors import Duplicate, NotFound
from routes.common import api_error, json_body, page_args, services

logger = logging.getLogger(__name__)

needs_answer_bp = Blueprint("needs_answer", __name__)

MAX_ANSWER_CHARS = 10_000
MAX_COMPANY_CHARS = 200
# A near match is never offered for these; the owner answers them directly.
PROTECTED = frozenset({Category.ELIGIBILITY.value, Category.LEGAL.value})
# Coverage appends this to labels whose answer depends on the job's country.
PLACE_MARKER = "(job location:"
STORE_CODES = frozenset({"invalid_category", "invalid_value_type", "invalid_value"})


def _suggestion(item: dict) -> dict | None:
    answer_id = item.get("suggestion_answer_id")
    if answer_id is None or item["category"] in PROTECTED:
        return None
    try:
        answer = services().answers.get(answer_id)
    except NotFound:
        logger.info("Suggested answer %s no longer exists", answer_id)
        return None
    norm = normalise_question(item["question"])
    if norm in answer.aliases or norm in answer.rejected:
        return None  # already decided; coverage has not been recomputed yet
    return {
        "answer_id": answer.id,
        "question": answer.question,
        "value": answer.value,
        "confidence": item.get("suggestion_confidence"),
    }


def _find(question_key: object) -> dict | None:
    return next(
        (i for i in services().coverage_store.open_gaps() if i["question_key"] == question_key),
        None,
    )


@needs_answer_bp.route("/api/needs-answer", methods=["GET"])
def list_needs_answer():
    store = services().coverage_store
    gaps = sorted(store.open_gaps(), key=lambda i: -i["posting_count"])
    limit, offset = page_args()
    items = []
    for gap in gaps[offset:offset + limit]:
        item = {k: gap[k] for k in (
            "question_key", "question", "field_type", "category", "options",
            "postings", "posting_count")}
        item["suggestion"] = _suggestion(gap)
        # An answer that suits every company; others are saved for the one that asks.
        item["common"] = _shared_key(gap) is not None or len(
            {p["company_name"] for p in gap["postings"]}) > 1
        items.append(item)
    return jsonify({"items": items, "total": len(gaps), "coverage": store.summary()})


@needs_answer_bp.route("/api/needs-answer/saved", methods=["GET"])
def list_saved():
    """Answers that belong to one company: saved for it, or in the words of a question
    that only its forms ask. With the form's choices, so that they can be changed."""
    asked: dict[str, dict[str, dict]] = {}         # question -> company -> the form's field
    for company, questions in services().coverage_store.asked_by_company().items():
        for question in questions:
            asked.setdefault(normalise_question(question["label"]), {})[company] = question
    companies: dict[str, list[dict]] = {}
    for answer in services().answers.list_all():
        fields = asked.get(normalise_question(answer.question), {})
        company = answer.company
        if company is None and answer.key is None and len(fields) == 1:
            company = next(iter(fields))
        if company is None:
            continue
        field = next((f for name, f in fields.items()
                      if normalise_question(name) == normalise_question(company)), None)
        companies.setdefault(company, []).append({
            "id": answer.id, "question": answer.question, "value": answer.value,
            "value_type": answer.value_type, "category": str(answer.category),
            "sensitive": answer.category in SENSITIVE_CATEGORIES or answer.key in SENSITIVE_KEYS,
            "field_type": field["field_type"] if field else None,
            "options": [o["label"] for o in field["options"]] if field else [],
        })
    return jsonify({"companies": [
        {"company": name, "answers": sorted(found, key=lambda a: a["question"].casefold())}
        for name, found in sorted(companies.items(), key=lambda c: c[0].casefold())]})


def _option_label(value: object, options: list[dict]) -> str:
    """The label of the option with this value. Labels, not values, are stored: values
    differ from posting to posting, labels are what the matcher compares."""
    for option in options:
        if option["value"] == value:
            return str(option["label"])
    raise ValueError("invalid_value")


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ANSWER_CHARS:
        raise ValueError("invalid_value")
    return value.strip()


def _stored_value(item: dict, value: object) -> tuple[Any, str]:
    """(value to store, value_type) for the answer to `item`; ValueError if it does not
    fit the question's field type."""
    field_type, options = item["field_type"], item["options"]
    if field_type in (FieldType.TEXT, FieldType.LONG_TEXT):
        return _text(value), "text"
    if field_type == FieldType.SINGLE_SELECT:
        return _option_label(value, options), "choice"
    if field_type == FieldType.MULTI_SELECT:
        if not isinstance(value, list) or not 0 < len(value) <= len(options):
            raise ValueError("invalid_value")
        return [_option_label(v, options) for v in value], "multi_choice"
    if field_type == FieldType.BOOLEAN and isinstance(value, bool):
        return value, "boolean"
    if field_type == FieldType.NUMBER and isinstance(value, (int, float, str)):
        number = math.nan if isinstance(value, bool) else float(value)
        if math.isfinite(number):
            return int(number) if number.is_integer() else number, "number"
    if field_type == FieldType.DATE:
        return date.fromisoformat(_text(value)).isoformat(), "date"
    raise ValueError("invalid_value")  # file and unsupported fields take no stored answer


def _profile_key(question_key: str) -> str | None:
    """The canonical key when the question is an exact platform field (email, ...)."""
    store = services().coverage_store
    for posting_id in store.postings_for(question_key):
        coverage = store.get(posting_id)
        for gap in coverage.gaps if coverage else ():
            if gap.question_key == question_key and gap.field_name in FIELD_KEY_MAP:
                return FIELD_KEY_MAP[gap.field_name]
    return None


def _shared_key(item: dict) -> str | None:
    """The key of the shared question the owner was asked, if it was one."""
    question = Question(
        field_name="", label=item["question"], field_type=FieldType(item["field_type"]),
        required=True, category=Category(item["category"]),
        options=tuple(Option(o["label"], o["value"]) for o in item["options"]))
    same = shared.identify(question)
    if same is None or same.question != item["question"]:
        return None
    return same.keys[0]


def _recheck(item: dict) -> int:
    """Check again every posting that needs this question, using stored data only.
    Returns how many postings no longer need it."""
    svc = services()
    key = item["question_key"]
    cleared = 0
    for posting_id in svc.coverage_store.postings_for(key):
        try:
            coverage = svc.coverage.recheck(posting_id)
        except NotFound:
            logger.debug("Posting %s was removed meanwhile", posting_id)
            continue
        # None: the posting changed; the next check reads its form again.
        cleared += coverage is not None and all(g.question_key != key for g in coverage.gaps)
    svc.bus.publish("answers_changed", {})
    return cleared


def _exclusive(view):
    """No coverage check runs between storing a decision and rechecking the postings."""
    @wraps(view)
    def held():
        with COVERAGE_LOCK:
            return view()

    return held


@needs_answer_bp.route("/api/needs-answer/answer", methods=["POST"])
@_exclusive
def answer_question():
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    item = _find(body.get("question_key"))
    if item is None:
        return api_error("not_found", 404)
    company = body.get("company")
    if company is not None and (
        not isinstance(company, str) or len(company) > MAX_COMPANY_CHARS
    ):
        return api_error("invalid_value", 400)
    company = (company or "").strip() or None
    # A legal choice binds one employer: never stored for every company.
    if item["category"] == Category.LEGAL.value and company not in {
        p["company_name"] for p in item["postings"]
    }:
        return api_error("invalid_value", 400)
    try:
        value, value_type = _stored_value(item, body.get("value"))
    except (ValueError, OverflowError):
        return api_error("invalid_value", 400)

    # A place-dependent answer must not become a profile value used everywhere.
    key = _shared_key(item)
    if key is None and PLACE_MARKER not in item["question"]:
        key = _profile_key(item["question_key"])
    new = NewAnswer(
        kind="essay" if item["field_type"] == FieldType.LONG_TEXT else "standing",
        question=item["question"], value=value, value_type=value_type,
        category=Category(item["category"]), key=key,
        company=company, source="needs_answer",
    )
    answers = services().answers
    try:
        try:
            answer = answers.add(new)
        except Duplicate:
            if key is None:
                raise
            # The profile value is kept (it did not fit this form); store a separate answer.
            logger.info("A stored %s does not fit this form; adding a second answer", key)
            answer = answers.add(replace(new, key=None))
    except Duplicate:
        logger.info("Needs-answer entry duplicates a stored answer")
        return api_error("duplicate_answer", 409)
    except ValueError as e:
        code = str(e) if str(e) in STORE_CODES else "invalid_value"
        logger.info("Answer refused by the store: %s", code)
        return api_error(code, 400)
    cleared = _recheck(item)
    logger.info("Answer %s stored; %s postings cleared", answer.id, cleared)
    return jsonify({"answer_id": answer.id, "cleared_postings": cleared})


@needs_answer_bp.route("/api/needs-answer/confirm", methods=["POST"])
@_exclusive
def confirm_suggestion():
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    answer_id, accept = body.get("answer_id"), body.get("accept")
    if type(answer_id) is not int or not isinstance(accept, bool):
        return api_error("invalid_value", 400)
    item = _find(body.get("question_key"))
    if item is None:
        return api_error("not_found", 404)
    if item["category"] in PROTECTED:
        return api_error("protected_question", 409)
    # Only the pair that was actually offered can be decided.
    if answer_id != item.get("suggestion_answer_id"):
        return api_error("not_found", 404)
    try:
        services().answers.add_alias(answer_id, item["question"], accept)
    except NotFound:
        logger.info("Answer %s was deleted before it could be confirmed", answer_id)
        return api_error("not_found", 404)
    cleared = _recheck(item)
    logger.info("Near match for answer %s %s; %s postings cleared",
                answer_id, "accepted" if accept else "rejected", cleared)
    return jsonify({"accepted": accept, "cleared_postings": cleared})
