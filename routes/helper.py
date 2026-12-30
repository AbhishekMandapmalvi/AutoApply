"""Endpoints for the helper extension's work on the Apply page (#254).

They are called by the AutoApply page with its token. The extension itself has none.
"""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify

from answers.resume_file import ResumeError
from applyflow.helper import EXTENSION_DIR, clean_field, clean_fields
from applyflow.queue_service import QueueError
from applyflow.states import InvalidTransition
from db.errors import NotFound
from routes.common import api_error, json_body, services

logger = logging.getLogger(__name__)

helper_bp = Blueprint("helper", __name__)

_MAX_URL = 2000


@helper_bp.errorhandler(NotFound)
def _not_found(error: NotFound):
    return api_error("not_found", 404)


@helper_bp.errorhandler(QueueError)
@helper_bp.errorhandler(ResumeError)
@helper_bp.errorhandler(InvalidTransition)
def _conflict(error):
    return api_error(error.code, 409)


@helper_bp.errorhandler(ValueError)
def _invalid(error: ValueError):
    logger.info("Helper: invalid request (%s)", error)
    return api_error("invalid_value", 400)


def _url(body: dict) -> str:
    url = body.get("url")
    if not isinstance(url, str) or len(url) > _MAX_URL:
        raise ValueError("url")
    return url


@helper_bp.route("/api/helper", methods=["GET"])
def about():
    """The folder to load in the browser."""
    return jsonify({"folder": str(EXTENSION_DIR)})


@helper_bp.route("/api/queue/<int:item_id>/helper/start", methods=["POST"])
def start(item_id: int):
    return jsonify(services().helper.start(item_id))


@helper_bp.route("/api/queue/<int:item_id>/helper/answers", methods=["POST"])
def answers(item_id: int):
    body = json_body() or {}
    return jsonify(services().helper.answers(
        item_id, _url(body), clean_fields(body.get("fields"))))


@helper_bp.route("/api/queue/<int:item_id>/helper/place", methods=["POST"])
def place(item_id: int):
    body = json_body() or {}
    labels = body.get("labels")
    if (not isinstance(labels, list) or len(labels) > 100
            or not all(isinstance(x, str) and len(x) <= 500 for x in labels)):
        raise ValueError("labels")
    return jsonify({"label": services().helper.place(
        item_id, clean_field(body.get("field")), labels)})


@helper_bp.route("/api/queue/<int:item_id>/helper/finished", methods=["POST"])
def finished(item_id: int):
    """The form has gone. Records the application if the page confirms it."""
    body = json_body() or {}
    text, typed = body.get("text"), body.get("typed") or []
    if not isinstance(text, str) or not isinstance(typed, list) or len(typed) > 200:
        raise ValueError("page")
    entries = []
    for entry in typed:
        if not isinstance(entry, dict):
            raise ValueError("typed")
        value = entry.get("value")
        plain = isinstance(value, str) or (
            isinstance(value, list) and all(isinstance(v, str) for v in value))
        if not plain:
            raise ValueError("typed")
        entries.append((clean_field(entry.get("field")), value))
    applied = services().helper.finished(
        item_id, _url(body), text[:20_000], entries, body.get("confirmed") is True)
    return jsonify({"applied": applied})
