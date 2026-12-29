"""Own-browser apply endpoints (#203). Auth and rate limits are applied app-wide.

The page to open and the file to show are taken from the database and the config,
never from the request.
"""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify

from answers.models import FieldType, Question
from answers.resume_file import ResumeError
from applyflow.answer_sheet import SheetError
from applyflow.queue_service import QueueError
from applyflow.states import InvalidTransition
from config.settings import apply_method, load_config, save_config
from db.errors import NotFound
from monitor.models import Platform
from routes.common import api_error, json_body, services
from routes.needs_answer import _stored_value

logger = logging.getLogger(__name__)

answer_sheet_bp = Blueprint("answer_sheet", __name__)

_METHODS = ("own_browser", "app_browser")


@answer_sheet_bp.errorhandler(NotFound)
def _not_found(error: NotFound):
    return api_error("not_found", 404)


@answer_sheet_bp.errorhandler(SheetError)
@answer_sheet_bp.errorhandler(QueueError)
@answer_sheet_bp.errorhandler(ResumeError)
@answer_sheet_bp.errorhandler(InvalidTransition)
def _conflict(error):
    return api_error(error.code, 409)


def _platforms() -> dict:
    config = load_config()
    explained = config.app_browser_explained if config else []
    preparers = services().queue.preparers
    return {"platforms": [{
        "platform": p.value,
        "method": apply_method(config, p.value),
        "app_available": p.value in preparers,
        "explained": p.value in explained,
    } for p in Platform]}


def _known(platform: str) -> bool:
    return platform in {p.value for p in Platform}


@answer_sheet_bp.route("/api/apply-methods", methods=["GET"])
def list_methods():
    return jsonify(_platforms())


@answer_sheet_bp.route("/api/apply-methods/<platform>", methods=["PUT"])
def set_method(platform: str):
    body = json_body()
    if not _known(platform):
        return api_error("not_found", 404)
    if body is None or body.get("method") not in _METHODS:
        return api_error("invalid_value", 400)
    config = load_config()
    if config is None:
        return api_error("config_not_found", 409)
    config.apply_methods[platform] = body["method"]
    save_config(config)
    services().queue.refresh()      # postings that only now qualify
    return jsonify(_platforms())


@answer_sheet_bp.route("/api/apply-methods/<platform>/explained", methods=["POST"])
def mark_explained(platform: str):
    """The owner has read the risk of the app's browser for this platform."""
    if not _known(platform):
        return api_error("not_found", 404)
    config = load_config()
    if config is None:
        return api_error("config_not_found", 409)
    if platform not in config.app_browser_explained:
        config.app_browser_explained.append(platform)
        save_config(config)
    return jsonify(_platforms())


@answer_sheet_bp.route("/api/queue/<int:item_id>/answer-sheet", methods=["GET"])
def get_sheet(item_id: int):
    return jsonify(services().answer_sheet.build(item_id))


@answer_sheet_bp.route("/api/queue/<int:item_id>/answer-sheet/open", methods=["POST"])
def open_in_browser(item_id: int):
    services().queue.check_limit(item_id)
    services().answer_sheet.open_in_browser(item_id)
    return jsonify({"opened": True})


@answer_sheet_bp.route("/api/queue/<int:item_id>/answer-sheet/applied", methods=["POST"])
def applied(item_id: int):
    item = services().queue.applied_in_own_browser(item_id)
    return jsonify({"id": item.id, "state": str(item.state)})


@answer_sheet_bp.route("/api/queue/<int:item_id>/answer-sheet/answer", methods=["POST"])
def remember_answer(item_id: int):
    """Store an answer for the item's company: to a question of its form ("field_name"),
    or to one the owner copied from a form that could not be read ("question")."""
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    sheet = services().answer_sheet
    name, text = body.get("field_name"), body.get("question")
    if name is not None:
        question = sheet.question(item_id, name)
    elif isinstance(text, str) and text.strip():
        question = Question("", text.strip(), FieldType.TEXT, False)
    else:
        question = None
    if question is None:
        return api_error("invalid_value", 400)
    try:
        value, value_type = _stored_value({
            "field_type": question.field_type,
            "options": [{"label": o.label, "value": o.value} for o in question.options],
        }, body.get("value"))
        entry = sheet.remember(item_id, question, value, value_type)
    except (ValueError, OverflowError):
        return api_error("invalid_value", 400)
    services().bus.publish("answers_changed", {})
    return jsonify(entry)


@answer_sheet_bp.route("/api/answer-sheet/resume/show", methods=["POST"])
def show_resume():
    services().answer_sheet.show_resume()
    return jsonify({"shown": True})
