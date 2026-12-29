"""Watchlist endpoints (SAD-TASK-032 6.2). No network work happens here: a new or
changed company is stored as 'resolving' and the resolve worker does the rest."""

from __future__ import annotations

import logging
from dataclasses import asdict
from urllib.parse import quote, urlsplit

from flask import Blueprint, jsonify

from applyflow.limits import DEFAULT_COUNT, DEFAULT_DAYS, MAX_COUNT, MAX_DAYS
from core.i18n import t
from db.errors import Duplicate, NotFound
from db.watchlist_store import BoardChanged, InvalidUrl
from monitor.models import Company, Platform
from monitor.resolver import InvalidTarget
from routes.common import api_error, json_body, services

logger = logging.getLogger(__name__)

watchlist_bp = Blueprint("watchlist", __name__)

_INTERNAL_FIELDS = ("etag", "last_modified", "lookup_attempts")

# Public pages a person can open to check a board.
_BOARD_PAGES = {
    Platform.GREENHOUSE: "https://boards.greenhouse.io/{}",
    Platform.ASHBY: "https://jobs.ashbyhq.com/{}",
    Platform.LEVER: "https://jobs.lever.co/{}",
}


def _board_url(company: Company) -> str | None:
    page = _BOARD_PAGES.get(company.platform) if company.platform else None
    if page is None or company.board_id is None:
        return None
    return page.format(quote(company.board_id, safe=""))


def _to_json(company: Company) -> dict:
    data = asdict(company)
    for name in _INTERNAL_FIELDS:
        del data[name]
    code = company.reason_code
    data["reason"] = t(f"common.reason.{code}") if code else None
    data["board_unconfirmed"] = company.board_unconfirmed
    data["board_url"] = _board_url(company)
    data["limit_count"] = company.limit_count or DEFAULT_COUNT
    data["limit_days"] = company.limit_days or DEFAULT_DAYS
    return data


def _publish(company_id: int, status: str) -> None:
    services().bus.publish("watchlist_updated", {"company_id": company_id, "status": status})


def _queue_changed() -> None:
    services().bus.publish("queue_updated", {"id": None, "state": None, "reason_code": None})


def _wake_monitor() -> None:
    """A company may have become pollable; let the poller look now."""
    try:
        services().monitor.wake()
    except NotImplementedError:
        logger.debug("Monitor not built yet")


def _checked_url(value: object) -> str:
    """Trimmed address ('' if none). Raises InvalidTarget."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidTarget("careers URL must be text")
    value = value.strip()
    return services().resolver.validate(value) if value else ""


def _error(error: Exception):
    if isinstance(error, NotFound):
        return api_error("not_found", 404)
    if isinstance(error, Duplicate):
        return api_error("duplicate_company", 409)
    if isinstance(error, (InvalidUrl, InvalidTarget)):
        return api_error("invalid_url", 400)
    return api_error("invalid_value", 400)


@watchlist_bp.route("/api/watchlist", methods=["GET"])
def list_companies():
    return jsonify([_to_json(c) for c in services().watchlist.list_all()])


@watchlist_bp.route("/api/watchlist", methods=["POST"])
def add_company():
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    name = body.get("name")
    unattended = body.get("unattended_submit", False)
    if not (name is None or isinstance(name, str)) or not isinstance(unattended, bool):
        return api_error("invalid_value", 400)
    name = (name or "").strip()
    try:
        url = _checked_url(body.get("careers_url"))
        if not name and not url:
            return api_error("name_or_url_required", 400)
        if not name:
            name = urlsplit(url).hostname or url
        company = services().watchlist.add(name, url or None, unattended)
    except (Duplicate, ValueError) as e:
        return _error(e)
    _publish(company.id, company.status)
    return jsonify(_to_json(company)), 201


@watchlist_bp.route("/api/watchlist/<int:company_id>", methods=["PATCH"])
def update_company(company_id: int):
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    name = body.get("name")
    url = body.get("careers_url")
    enabled = body.get("enabled")
    unattended = body.get("unattended_submit")
    if not (name is None or isinstance(name, str)) or not all(
            v is None or isinstance(v, bool) for v in (enabled, unattended)):
        return api_error("invalid_value", 400)
    limits = {key: body.get(key) for key in ("limit_count", "limit_days")}
    for key, most in (("limit_count", MAX_COUNT), ("limit_days", MAX_DAYS)):
        value = limits[key]
        # type(): true is not a number here.
        if value is not None and not (type(value) is int and 1 <= value <= most):
            return api_error("invalid_value", 400)
    if name is not None and not name.strip():
        return api_error("name_or_url_required", 400)
    try:
        company = services().watchlist.update(
            company_id, name=name,
            careers_url=None if url is None else _checked_url(url),
            enabled=enabled, unattended_submit=unattended, **limits)
    except (NotFound, Duplicate, ValueError) as e:
        return _error(e)
    _publish(company.id, company.status)
    if any(v is not None for v in limits.values()):
        _queue_changed()        # holds may have changed
    if company.enabled and company.status == "supported":
        _wake_monitor()
    return jsonify(_to_json(company))


@watchlist_bp.route("/api/watchlist/<int:company_id>/confirm-board", methods=["POST"])
def confirm_board(company_id: int):
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    board_id = body.get("board_id")
    if not isinstance(board_id, str) or not board_id:
        return api_error("invalid_value", 400)
    try:
        company = services().watchlist.confirm_board(company_id, board_id)
    except NotFound as e:
        return _error(e)
    except BoardChanged:
        logger.info("Company %d: the board to confirm has changed", company_id)
        return api_error("board_changed", 409)
    _publish(company.id, company.status)
    services().queue.refresh()      # its postings may be ready to apply now
    return jsonify(_to_json(company))


@watchlist_bp.route("/api/watchlist/<int:company_id>", methods=["DELETE"])
def delete_company(company_id: int):
    try:
        services().watchlist.delete(company_id)
    except NotFound as e:
        return _error(e)
    _publish(company_id, "deleted")
    return jsonify({"success": True})


@watchlist_bp.route("/api/watchlist/load-starting", methods=["POST"])
def load_starting_list():
    store = services().watchlist
    known = {c.id for c in store.list_all()}
    try:
        added, skipped = store.load_starting_file()
    except ValueError as e:
        logger.error("Starting list is invalid: %s", e)
        return api_error("starting_file_invalid", 500)
    if added:
        for company in store.list_all():
            if company.id not in known:
                _publish(company.id, company.status)
        _wake_monitor()
    return jsonify({"added": added, "skipped": skipped})
