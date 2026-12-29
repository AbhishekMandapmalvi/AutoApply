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

from answers.coverage import COVERAGE_LOCK
from answers.models import (
    FIELD_KEY_MAP,
    Category,
    FieldType,
    Gap,
    MatchStatus,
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
        items.append(item)
    return jsonify({"items": items, "total": len(gaps), "coverage": store.summary()})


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


def _recheck_gap(gap: Gap, company: str) -> Gap | None:
    """None if the stored answers now fill the gap, else the gap with its current
    near-match suggestion."""
    question = Question(
        field_name=gap.field_name, label=gap.question, field_type=gap.field_type,
        required=True, category=gap.category,
        options=tuple(Option(o.label, o.value) for o in gap.options),
    )
    result = services().coverage.resolve(question, company)
    if result.status == MatchStatus.FILLED:
        return None
    near = result.status == MatchStatus.CONFIRM
    return replace(
        gap,
        suggestion_answer_id=result.answer_id if near else None,
        suggestion_confidence=result.confidence if near else None,
    )


def _recheck(item: dict) -> int:
    """Re-match this question for every posting that needs it, using stored data only.
    Returns how many postings no longer need it."""
    svc = services()
    store = svc.coverage_store
    key = item["question_key"]
    companies = {p["id"]: p["company_name"] for p in item["postings"]}
    cleared = 0
    for posting_id in store.postings_for(key):
        coverage = store.get(posting_id)
        if coverage is None:
            continue
        company = companies.get(posting_id, "")
        gaps: list[Gap] = []
        filled = waiting = 0
        for gap in coverage.gaps:
            if gap.question_key != key:
                gaps.append(gap)
            elif (still := _recheck_gap(gap, company)) is None:
                filled += 1
            else:
                gaps.append(still)
                waiting += 1
        store.save(replace(
            coverage,
            status="gaps" if gaps or coverage.legal_pending else "complete",
            required_filled=coverage.required_filled + filled,
            gaps=tuple(gaps),
        ))
        cleared += bool(filled) and not waiting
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
    key = None if PLACE_MARKER in item["question"] else _profile_key(item["question_key"])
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
