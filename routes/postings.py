"""Postings endpoints (SAD-TASK-032 6.1 and 6.2)."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from flask import Blueprint, jsonify, request

from core.job_facets import COUNTRY_CODES, LEVELS, SPONSORSHIP, read_sponsorship
from db.errors import NotFound
from db.postings_search import UNSTATED, JobFilter
from db.postings_store import DECISIONS, STATES
from monitor.models import Posting
from routes.common import api_error, json_body, page_args, services

logger = logging.getLogger(__name__)

postings_bp = Blueprint("postings", __name__)

MAX_SEEN_IDS = 200
MAX_FILTER_TEXT = 100
_FILTERS: dict[str, dict[str, Any]] = {
    "state": {value: value for value in (*STATES, "open")},
    "decision": {value: value for value in DECISIONS},
    "matching": {"true": True, "false": False},
}


def _posting_json(posting: Posting) -> dict[str, Any]:
    record = posting.record
    return {
        "id": posting.id,
        "company_id": posting.company_id,
        "company_name": posting.company_name,
        "platform": record.platform.value,
        "board_id": record.board_id,
        "posting_id": record.posting_id,
        "title": record.title,
        "location": record.location,
        "department": record.department,
        "url": record.url,
        "apply_url": record.apply_url,
        "published_at": record.published_at,
        "updated_at": record.updated_at,
        "first_seen_at": posting.first_seen_at,
        "last_seen_at": posting.last_seen_at,
        "closed_at": posting.closed_at,
        "state": posting.state,
        "decision": posting.decision,
        "score": posting.score,
        "matches": posting.matches,
        "skip_reason": posting.skip_reason,
    }


def _with_limits(postings: list[Posting]) -> list[dict[str, Any]]:
    """`limit_until` is added where the company's application limit is reached (#207)."""
    queue = getattr(services(), "queue", None)
    limits = queue.limits if queue is not None else None
    reached = limits.reached(p.company_name for p in postings) if limits else {}
    result = []
    for posting in postings:
        hold = reached.get(posting.company_name)
        data = _posting_json(posting)
        # Added only where the posting says something about it.
        said = read_sponsorship(posting.record.description_text)
        if said != UNSTATED:
            data["sponsorship"] = said
        if hold:
            data["limit_until"] = hold.until
        result.append(data)
    return result


def _publish(company_id: int | None, updated: int) -> None:
    services().bus.publish(
        "postings_updated",
        {"company_id": company_id, "new": 0, "updated": updated, "closed": 0},
    )


def _number(raw: str) -> int | None:
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 18 else None


def _job_filter() -> JobFilter | None:
    """The content filters of the request; None if one is unusable."""
    args = {name: request.args.get(name, "").strip()
            for name in ("q", "country", "region", "city", "level", "sponsorship", "remote")}
    levels = frozenset(v for v in args["level"].split(",") if v)
    if (any(len(value) > MAX_FILTER_TEXT for value in args.values())
            or args["country"] not in {"", UNSTATED, *COUNTRY_CODES}
            or not levels <= set(LEVELS)
            or args["sponsorship"] not in {"", "not_refused", *SPONSORSHIP}
            or args["remote"] not in {"", "true"}):
        return None
    return JobFilter(
        text=args["q"], country=args["country"], region=args["region"], city=args["city"],
        levels=levels, sponsorship=args["sponsorship"], remote=args["remote"] == "true",
    )


def _filters() -> dict[str, Any] | None:
    """The arguments of PostingsStore.list_page; None if one is unusable."""
    filters: dict[str, Any] = {}
    for name, allowed in _FILTERS.items():
        raw = request.args.get(name)
        if raw:
            if raw not in allowed:
                return None
            filters[name] = allowed[raw]
    raw = request.args.get("company_id")
    if raw:
        filters["company_id"] = _number(raw)
        if filters["company_id"] is None:
            return None
    raw = request.args.get("ids")
    if raw:
        ids = [_number(part) for part in raw.split(",")]
        if None in ids or len(ids) > MAX_SEEN_IDS:
            return None
        filters["ids"] = ids
    filters["wanted"] = _job_filter()
    return None if filters["wanted"] is None else filters


@postings_bp.route("/api/postings", methods=["GET"])
def list_postings():
    filters = _filters()
    if filters is None:
        return api_error("invalid_filter", 400)
    limit, offset = page_args()
    store = services().postings
    items, total = store.list_page(**filters, limit=limit, offset=offset)
    return jsonify({
        "items": _with_limits(items),
        "total": total,
        "new_count": store.new_count(),
    })


@postings_bp.route("/api/postings/filters", methods=["GET"])
def filter_options():
    """Same query as the list. The company is counted like the other filters."""
    filters = _filters()
    if filters is None:
        return api_error("invalid_filter", 400)
    company_id = filters.pop("company_id", None)
    filters["wanted"] = replace(filters["wanted"], company_id=company_id)
    return jsonify(services().postings.filter_options(**filters))


@postings_bp.route("/api/postings/<int:posting_id>", methods=["GET"])
def get_posting(posting_id: int):
    try:
        posting = services().postings.get(posting_id)
    except NotFound:
        return api_error("not_found", 404)
    return jsonify({
        **_posting_json(posting),
        "description_text": posting.record.description_text,
    })


@postings_bp.route("/api/postings/seen", methods=["POST"])
def mark_seen():
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    ids = body.get("ids")
    # type() rather than isinstance(): true and false are not ids.
    if (not isinstance(ids, list) or len(ids) > MAX_SEEN_IDS
            or not all(type(i) is int for i in ids)):
        return api_error("invalid_ids", 400)
    updated = services().postings.mark_seen(ids)
    if updated:
        _publish(None, updated)
    return jsonify({"updated": updated})


@postings_bp.route("/api/postings/<int:posting_id>/dismiss", methods=["POST"])
def dismiss_posting(posting_id: int):
    """A posting already applied to keeps that decision and is returned as it is."""
    try:
        posting = services().postings.set_decision(posting_id, "dismissed")
    except NotFound:
        return api_error("not_found", 404)
    if posting.decision == "dismissed":
        _publish(posting.company_id, 1)
    return jsonify(_posting_json(posting))


@postings_bp.route("/api/postings/<int:posting_id>/restore", methods=["POST"])
def restore_posting(posting_id: int):
    try:
        posting = services().postings.set_decision(posting_id, "none")
    except NotFound:
        return api_error("not_found", 404)
    if posting.decision == "applied":
        return api_error("already_applied", 409)
    _publish(posting.company_id, 1)
    return jsonify(_posting_json(posting))
