"""Endpoints for asking someone for a referral before applying (#256)."""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify

from applyflow.queue_service import QueueError
from applyflow.referrals import TEXTS, ReferralError
from applyflow.states import InvalidTransition
from core.i18n import t
from db.errors import NotFound
from routes.common import api_error, json_body, services

logger = logging.getLogger(__name__)

referrals_bp = Blueprint("referrals", __name__)


@referrals_bp.errorhandler(NotFound)
def _not_found(error: NotFound):
    return api_error("not_found", 404)


@referrals_bp.errorhandler(ReferralError)
@referrals_bp.errorhandler(QueueError)
@referrals_bp.errorhandler(InvalidTransition)
def _conflict(error):
    return api_error(error.code, 409)


@referrals_bp.errorhandler(ValueError)
def _invalid(error: ValueError):
    logger.info("Referral: invalid request (%s)", error)
    return api_error("invalid_value", 400)


def _person_id(body: dict) -> int:
    value = body.get("person_id")
    if not isinstance(value, int) or isinstance(value, bool) or not 0 < value < 2**63:
        raise ValueError("person_id")
    return value


def _overview():
    return jsonify(services().referrals.overview())


@referrals_bp.route("/api/referrals", methods=["GET"])
def overview():
    return _overview()


@referrals_bp.route("/api/referrals/texts", methods=["PUT"])
def save_texts():
    body = json_body() or {}
    if not body or not set(body) <= set(TEXTS):
        raise ValueError("texts")
    return jsonify(services().referrals.save_texts(body))


@referrals_bp.route("/api/queue/<int:item_id>/referral", methods=["POST"])
def start(item_id: int):
    """The owner wants to ask about this job."""
    services().referrals.start(item_id)
    return _overview()


@referrals_bp.route("/api/referrals/<int:referral_id>/people", methods=["POST"])
def add_person(referral_id: int):
    body = json_body() or {}
    services().referrals.add_person(referral_id, body.get("name"), body.get("profile_url"),
                                    body.get("relation"))
    return _overview()


@referrals_bp.route("/api/referrals/people/<int:person_id>", methods=["DELETE"])
def forget_person(person_id: int):
    services().referrals.forget_person(person_id)
    return _overview()


@referrals_bp.route("/api/referrals/<int:referral_id>/asked", methods=["POST"])
def asked(referral_id: int):
    services().referrals.asked(referral_id, _person_id(json_body() or {}))
    return _overview()


@referrals_bp.route("/api/referrals/<int:referral_id>/reminded", methods=["POST"])
def reminded(referral_id: int):
    services().referrals.reminded(referral_id)
    return _overview()


@referrals_bp.route("/api/referrals/<int:referral_id>/wait", methods=["POST"])
def wait_longer(referral_id: int):
    services().referrals.wait_longer(referral_id)
    return _overview()


@referrals_bp.route("/api/referrals/<int:referral_id>/end", methods=["POST"])
def end(referral_id: int):
    services().referrals.end(referral_id, (json_body() or {}).get("reason"))
    return _overview()


@referrals_bp.route("/api/referrals/<int:referral_id>/reply", methods=["POST"])
def reply(referral_id: int):
    """What the person answered: referred (a link, their name, or both), no, or submitted."""
    svc, body = services(), json_body() or {}
    kind, person_id = body.get("kind"), _person_id(body)
    if kind == "referred":
        svc.referrals.referred(referral_id, person_id, body.get("link"),
                               body.get("name_agreed", False))
    elif kind == "no":
        svc.referrals.declined(referral_id, person_id)
    elif kind == "submitted":
        entry = svc.referrals.can_be_submitted(referral_id, person_id)
        svc.queue.applied_in_own_browser(entry.queue_id, t("referrals.submitted_note"))
        svc.referrals.submitted(referral_id, person_id)
    else:
        raise ValueError("kind")
    return _overview()
