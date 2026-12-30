"""Stored-information endpoints (SAD 6.2).

Answers are personal data: nothing here logs request bodies, values or exception
messages, and error responses carry only a code and its translation.
"""

from __future__ import annotations

import logging
import traceback
from dataclasses import asdict

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

from answers import derived, shared
from answers.countries import COUNTRIES
from answers.models import (
    SENSITIVE_CATEGORIES,
    SENSITIVE_KEYS,
    Answer,
    Category,
    NewAnswer,
)
from config import settings
from core.job_facets import COUNTRY_CODES
from db.answers_store import KINDS
from db.errors import Duplicate, NotFound, StoreError
from db.postings_search import JobFilter
from routes.common import api_error, json_body, not_implemented, services

logger = logging.getLogger(__name__)

answers_bp = Blueprint("answers", __name__)


def _answer_json(answer: Answer) -> dict:
    data = asdict(answer)
    del data["rejected"]
    data["sensitive"] = (
        answer.category in SENSITIVE_CATEGORIES or answer.key in SENSITIVE_KEYS
    )
    return data


def _changed(answer: Answer | None = None) -> None:
    services().bus.publish("answers_changed", {})
    if answer is not None and (answer.key or "").startswith("profile."):
        services().import_profile()


@answers_bp.errorhandler(Exception)
def _handle_error(error: Exception):
    """Keeps exception messages, which may quote personal data, out of logs and replies."""
    if isinstance(error, HTTPException):
        return error
    if isinstance(error, NotImplementedError):
        return not_implemented(error)
    if isinstance(error, NotFound):
        return api_error("not_found", 404)
    if isinstance(error, Duplicate):
        return api_error("duplicate_answer", 409)
    if isinstance(error, ValueError) and str(error) in (
        "invalid_category", "invalid_value_type", "invalid_value"
    ):
        return api_error(str(error), 400)
    # Stack frames only: no message and no chained exceptions.
    logger.error(
        "%s %s failed: %s\n%s", request.method, request.path, type(error).__name__,
        "".join(traceback.format_tb(error.__traceback__)),
    )
    return api_error("store_error" if isinstance(error, StoreError) else "internal_error", 500)


@answers_bp.after_request
def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@answers_bp.route("/api/answers", methods=["GET"])
def list_answers():
    kind = request.args.get("kind")
    category = request.args.get("category")
    if (kind is not None and kind not in KINDS) or (
        category is not None and category not in tuple(Category)
    ):
        return api_error("invalid_filter", 400)
    answers = services().answers.list_all(kind=kind, category=category)
    return jsonify([_answer_json(a) for a in answers])


@answers_bp.route("/api/answers/standard", methods=["GET"])
def standard_answers():
    """The questions with one answer for every form, and the choices for each (#222)."""
    stored = {a.key: a for a in services().answers.list_all() if a.key and a.company is None}
    home = shared.home_country(stored)
    wanted: JobFilter | None = services().postings.saved_filter()
    # A region or a city is a path that starts with its country.
    places = wanted.countries | wanted.regions | wanted.cities if wanted else ()
    chosen = sorted({place.split("/")[0] for place in places})
    answered = [key.rsplit(".", 1)[1] for key in stored
                if key.startswith(("shared.work_authorization.", "shared.requires_sponsorship."))]
    countries = dict.fromkeys(
        c for c in (home, *chosen, *answered) if c in COUNTRY_CODES)
    core = shared.core_questions("US" in countries)
    asked = {q.key for q in core}
    known = derived.derive(shared.with_home(dict(stored)))
    questions = []
    for question in shared.standard_questions(countries):
        if question.key not in asked:
            follows = known.get(question.key)
            questions.append({**asdict(question), "derived": follows.value if follows else None})
    return jsonify({
        "home": home, "countries": COUNTRIES, "core": [asdict(q) for q in core],
        "questions": questions,
        # Keys that have their own row already, and "worked here", which differs by company.
        "derived": {k: a.value for k, a in known.items() if k.startswith("standing.")},
        "per_company": ["shared.worked_before"] if derived.COMPANIES in stored else [],
    })


@answers_bp.route("/api/answers", methods=["POST"])
def add_answer():
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    for name in ("kind", "value_type", "category"):
        if not isinstance(body.get(name, ""), str):
            return api_error("invalid_value", 400)
    answer = services().answers.add(NewAnswer(
        kind=body.get("kind", ""),
        question=body.get("question", ""),
        value=body.get("value"),
        value_type=body.get("value_type", ""),
        category=body.get("category", ""),
        key=body.get("key"),
        company=body.get("company"),
    ))
    _changed(answer)
    return jsonify(_answer_json(answer)), 201


@answers_bp.route("/api/answers", methods=["DELETE"])
def delete_all_answers():
    body = json_body()
    if body is None or body.get("confirm") != "DELETE":
        return api_error("confirm_required", 400)
    deleted = services().legal.delete_all()
    deleted += services().answers.delete_all()
    _changed()
    return jsonify({"deleted": deleted})


@answers_bp.route("/api/answers/<int:answer_id>", methods=["PATCH"])
def update_answer(answer_id: int):
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    changes = {
        name: body[name]
        for name in ("question", "value", "value_type", "category", "company")
        if name in body
    }
    # An explicit null company means "every company"; other fields cannot be null.
    if "company" in changes and changes["company"] is None:
        changes["company"] = ""
    if any(value is None for value in changes.values()) or not all(
        isinstance(changes.get(name, ""), str) for name in ("value_type", "category")
    ):
        return api_error("invalid_value", 400)
    answer = services().answers.update(answer_id, **changes)
    _changed(answer)
    return jsonify(_answer_json(answer))


@answers_bp.route("/api/answers/<int:answer_id>", methods=["DELETE"])
def delete_answer(answer_id: int):
    services().answers.delete(answer_id)
    _changed()
    return jsonify({"success": True})


@answers_bp.route("/api/answers/export", methods=["GET"])
def export_answers():
    response = jsonify({
        "version": 1,
        "answers": [_answer_json(a) for a in services().answers.list_all()],
        "legal_approvals": [asdict(a) for a in services().legal.list_all()],
    })
    response.headers["Content-Disposition"] = 'attachment; filename="stored-answers.json"'
    return response


@answers_bp.route("/api/answers/import", methods=["POST"])
def import_answers():
    if settings.load_config() is None:
        return api_error("config_not_found", 409)
    report = services().importer.run()
    _changed()
    return jsonify({
        "imported": list(report.imported),
        "skipped": [{"question": q, "reason": r} for q, r in report.skipped],
    })
