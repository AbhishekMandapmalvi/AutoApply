"""Apply-queue endpoints (SAD 6.2). Auth and rate limits are applied app-wide.

Handlers only read and write the local database and hand work to the queue thread.
"""

from __future__ import annotations

import logging
from dataclasses import asdict

from flask import Blueprint, jsonify, request, send_file

from answers.resume_file import ResumeError
from applyflow.limits import Hold, stated_limit
from applyflow.models import Evidence, ItemState, QueueItem
from applyflow.queue_service import QueueError
from applyflow.states import EvidenceRequired, InvalidTransition
from config.settings import APP_FILLED_PLATFORM, app_can_fill, helper_can_fill
from core.i18n import t
from core.resume_fit import Fit
from db.errors import NotFound
from routes.common import api_error, json_body, page_args, services

logger = logging.getLogger(__name__)

queue_bp = Blueprint("queue", __name__)

_OUTCOMES = ("applied", "failed", "unknown")
_NOTE_LIMIT = 10_000


@queue_bp.errorhandler(NotFound)
def _not_found(error: NotFound):
    return api_error("not_found", 404)


@queue_bp.errorhandler(QueueError)
@queue_bp.errorhandler(ResumeError)
@queue_bp.errorhandler(InvalidTransition)
@queue_bp.errorhandler(EvidenceRequired)
def _conflict(error):
    return api_error(error.code, 409)


def _limit_statement(item: QueueItem) -> str | None:
    """The posting's own sentence about an application limit, if it has one."""
    if item.posting_id is None or item.state == ItemState.APPLIED:
        return None
    try:
        posting = services().queue.postings.get(item.posting_id)
    except NotFound:
        logger.debug("Posting of queue item %s no longer exists", item.id)
        return None
    return stated_limit(getattr(posting.record, "description_text", ""))


def _holds() -> dict[int, Hold]:
    limits = services().queue.limits
    return limits.holds() if limits is not None else {}


def _hold(hold: Hold | None) -> dict | None:
    return None if hold is None else {**asdict(hold), "reached": hold.reached}


def _item(item: QueueItem, holds: dict[int, Hold] | None = None,
          notes: dict[int, dict] | None = None, fits: dict[int, Fit] | None = None) -> dict:
    """`fits` is worked out for the list only; without it "fit" is null."""
    code = item.reason_code
    hosted = app_can_fill(item.platform, item.apply_url)
    referral = (services().referrals.notes() if notes is None else notes).get(item.id)
    # A referral only counts when the owner applies through its link.
    fillable = hosted and not (referral and referral["link"])
    found = (fits or {}).get(item.id)
    return {
        "id": item.id,
        "posting_id": item.posting_id,
        "company_id": item.company_id,
        "company": item.company,
        "title": item.title,
        "platform": item.platform,
        "apply_url": item.apply_url,
        "app_can_fill": fillable,
        "helper_can_fill": helper_can_fill(item.platform, item.apply_url)
        and not (referral and referral["link"]),
        # A Greenhouse posting whose form is on the employer's own site.
        "employer_hosted": item.platform == APP_FILLED_PLATFORM and not hosted,
        # The app window could not use this page: offer the owner's browser (#203).
        "own_browser_suggested": item.state == ItemState.FAILED and (
            code == "disallowed_by_rules" or item.reason_detail == "form_not_found"),
        "state": str(item.state),
        "reason_code": code,
        "reason": t(f"common.reason.{code}") if code else None,
        "unfilled": list(item.unfilled),
        "human_check": item.human_check,
        "submitted_by": item.submitted_by,
        "application_id": item.application_id,
        "attempts": item.attempts,
        "hold": _hold((_holds() if holds is None else holds).get(item.id)),
        "limit_override": bool(item.limit_override),
        "limit_statement": _limit_statement(item),
        "fit": asdict(found) if found else None,
        "referral": referral,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def _evidence(proof: Evidence) -> dict:
    return {
        "id": proof.id,
        "kind": str(proof.kind),
        "confirmation_text": proof.confirmation_text,
        "url": proof.url,
        "note": proof.note,
        "captured_at": proof.captured_at,
        "has_screenshot": bool(proof.screenshot_path),
    }


def _auto_advance() -> bool | tuple:
    """The optional {"auto_advance": bool} body: its value, or an error response."""
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400) if request.get_data() else True
    value = body.get("auto_advance", True)
    return value if isinstance(value, bool) else api_error("invalid_value", 400)


@queue_bp.route("/api/queue", methods=["GET"])
def list_queue():
    try:
        states = [ItemState(s) for s in request.args.getlist("state")]
    except ValueError:
        return api_error("invalid_filter", 400)
    store = services().queue_store
    items = store.list_items(states or None)
    fits = services().ranking.fits()
    # The best fit first; the others keep their order.
    items.sort(key=lambda i: -fits[i.id].score if i.id in fits else 0)
    active = store.active()
    limit, offset = page_args()
    holds, notes = _holds(), services().referrals.notes()
    return jsonify({
        "items": [_item(i, holds, notes, fits) for i in items[offset:offset + limit]],
        "total": len(items),
        "counts": store.counts(),
        "active_id": active.id if active else None,
    })


@queue_bp.route("/api/queue/refresh", methods=["POST"])
def refresh_queue():
    return jsonify({"added": services().queue.refresh()})


@queue_bp.route("/api/queue/first-application", methods=["POST"])
def first_application():
    """Queue one job of a company whose questions are still open (#236)."""
    company = (json_body() or {}).get("company")
    if not isinstance(company, str) or not company.strip():
        return api_error("invalid_value", 400)
    return jsonify(_item(services().queue.add_first(company)))


@queue_bp.route("/api/queue/open-next", methods=["POST"])
def open_next():
    auto = _auto_advance()
    if not isinstance(auto, bool):
        return auto
    return jsonify(_item(services().queue.open_next(auto_advance=auto))), 202


@queue_bp.route("/api/queue/<int:item_id>/open", methods=["POST"])
def open_item(item_id: int):
    auto = _auto_advance()
    if not isinstance(auto, bool):
        return auto
    return jsonify(_item(services().queue.open(item_id, auto_advance=auto))), 202


@queue_bp.route("/api/queue/<int:item_id>/override-limit", methods=["POST"])
def override_limit(item_id: int):
    body = json_body()
    if body is None or body.get("confirm") is not True:
        return api_error("confirm_required", 400)
    return jsonify(_item(services().queue.override_limit(item_id)))


@queue_bp.route("/api/queue/<int:item_id>/release", methods=["POST"])
def release_item(item_id: int):
    return jsonify(_item(services().queue.release(item_id)))


@queue_bp.route("/api/queue/<int:item_id>/submitted", methods=["POST"])
def mark_submitted(item_id: int):
    return jsonify(_item(services().queue.mark_submitted(item_id)))


@queue_bp.route("/api/queue/<int:item_id>/retry", methods=["POST"])
def retry_item(item_id: int):
    return jsonify(_item(services().queue.retry(item_id)))


@queue_bp.route("/api/queue/<int:item_id>/dismiss", methods=["POST"])
def dismiss_item(item_id: int):
    return jsonify(_item(services().queue.dismiss(item_id)))


@queue_bp.route("/api/queue/<int:item_id>/outcome", methods=["POST"])
def record_outcome(item_id: int):
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    outcome = body.get("outcome")
    if outcome not in _OUTCOMES:
        return api_error("invalid_outcome", 400)
    note = body.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > _NOTE_LIMIT):
        return api_error("invalid_value", 400)
    return jsonify(_item(services().queue.record_outcome(item_id, outcome, note)))


@queue_bp.route("/api/queue/<int:item_id>/evidence", methods=["GET"])
def list_evidence(item_id: int):
    return jsonify({"items": [_evidence(e) for e in services().queue.evidence_for(item_id)]})


@queue_bp.route("/api/queue/<int:item_id>/evidence/<int:evidence_id>/screenshot", methods=["GET"])
def get_screenshot(item_id: int, evidence_id: int):
    path = services().queue.screenshot_path(item_id, evidence_id)
    return send_file(path, mimetype="image/png")


@queue_bp.route("/api/queue/window", methods=["POST"])
def show_window():
    """Bring the app's browser window onto the screen, or put it out of sight again."""
    shown = (json_body() or {}).get("shown")
    if not isinstance(shown, bool):
        return api_error("invalid_value", 400)
    services().browser.live.show_window(shown)
    return jsonify({"shown": shown})


@queue_bp.route("/api/queue/approval-preview", methods=["GET"])
def approval_preview():
    unattended, one_click = services().queue.approval_preview()
    return jsonify({"unattended": unattended, "one_click": one_click})


@queue_bp.route("/api/queue/approve-all", methods=["POST"])
def approve_all():
    body = json_body()
    if body is None or body.get("confirm") is not True:
        return api_error("confirm_required", 400)
    unattended, one_click = services().queue.approve_all()
    return jsonify({"unattended": unattended, "one_click": one_click}), 202
