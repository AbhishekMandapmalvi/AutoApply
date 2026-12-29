"""Account-portal sign-in endpoints (SAD 13.5). Auth and rate limits are app-wide.

Handlers only read and write the local database; opening a portal is handed to the
session service, which works on its own thread.
"""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify

from applyflow.browser_session import BrowserError
from applyflow.models import SessionStatus
from core.i18n import t
from core.request_guard import DisallowedByRules
from db.errors import NotFound
from routes.common import api_error, page_args, services
from routes.queue import _item as queue_item

logger = logging.getLogger(__name__)

signin_bp = Blueprint("signin", __name__)


@signin_bp.errorhandler(NotFound)
def _not_found(error: NotFound):
    return api_error("not_found", 404)


def _row(status: SessionStatus) -> dict:
    company = services().watchlist.get(status.company_id)
    code = company.reason_code
    return {
        "company_id": company.id,
        "name": company.name,
        "platform": str(company.platform) if company.platform else None,
        "status": str(status.state),
        "first_seen_at": status.first_seen_at,
        "expired_at": status.expired_at,
        "checked_at": status.checked_at,
        "available": company.status != "not_monitored_rules",
        "careers_url": company.careers_url,
        "reason": t(f"common.reason.{code}") if code else None,
    }


@signin_bp.route("/api/signin", methods=["GET"])
def list_sessions():
    statuses = services().sessions.list_all()
    limit, offset = page_args()
    items = []
    for status in statuses[offset:offset + limit]:
        try:
            items.append(_row(status))
        except NotFound:
            logger.debug("Company %s was removed while listing", status.company_id)
    return jsonify({"items": items, "total": len(statuses)})


@signin_bp.route("/api/signin/<int:company_id>/open", methods=["POST"])
def open_sign_in(company_id: int):
    try:
        services().sessions.open_sign_in(company_id)
    except DisallowedByRules:
        return api_error("disallowed_by_rules", 409)
    except BrowserError as e:
        logger.warning("Could not open a sign-in page: %s", e)
        return api_error("browser_unavailable", 409)
    return jsonify({"success": True}), 202


@signin_bp.route("/api/signin/<int:company_id>/resume", methods=["POST"])
def resume(company_id: int):
    services().watchlist.get(company_id)                # NotFound -> 404
    services().sessions.end_sign_in(company_id)         # lets the queue go on
    return jsonify({"resumed": services().needs_signin.resume(company_id)})


@signin_bp.route("/api/signin/waiting", methods=["GET"])
def waiting_items():
    items = services().needs_signin.waiting()
    limit, offset = page_args()
    return jsonify({
        "items": [queue_item(i) for i in items[offset:offset + limit]],
        "total": len(items),
    })


@signin_bp.route("/api/signin/report", methods=["GET"])
def session_report():
    return jsonify({"items": services().session_report.report()})
