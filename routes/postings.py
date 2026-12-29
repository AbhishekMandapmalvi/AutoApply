"""Postings endpoints (SAD-TASK-032 6.1 and 6.2)."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from flask import Blueprint, jsonify, request

from core.job_facets import (
    COUNTRY_CODES,
    LEVELS,
    LIMITS,
    SPONSORSHIP,
    read_limits,
    read_sponsorship,
)
from db.errors import NotFound
from db.postings_search import UNSTATED, JobFilter
from db.postings_store import DECISIONS, STATES
from monitor.models import Posting
from routes.common import api_error, json_body, page_args, services

logger = logging.getLogger(__name__)

postings_bp = Blueprint("postings", __name__)

MAX_SEEN_IDS = 200
MAX_FILTER_TEXT = 100
MAX_FILTER_VALUES = 100        # of one filter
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
        only = read_limits(posting.record.title, posting.record.description_text)
        if only:
            data["limited_to"] = [v for v in LIMITS if v in only]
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


def _checked(wanted: JobFilter) -> JobFilter | None:
    """None if a value is not one the filters know. A region or city brings its country."""
    places = wanted.regions | wanted.cities
    if (any(len(group) > MAX_FILTER_VALUES for group in (
                wanted.texts, wanted.countries, wanted.regions, wanted.cities, wanted.companies))
            or any(len(text) > MAX_FILTER_TEXT for text in wanted.texts | places)
            or not wanted.countries <= {UNSTATED, *COUNTRY_CODES}
            or any(not all(path.split("/")) or path.count("/") != 1 for path in wanted.regions)
            or any(path.count("/") != 2 or path.endswith("/") for path in wanted.cities)
            or not {path.split("/")[0] for path in places} <= COUNTRY_CODES
            or not wanted.levels <= set(LEVELS)
            or not wanted.hidden <= set(LIMITS)
            or wanted.sponsorship not in {"", "not_refused", *SPONSORSHIP}):
        return None
    return replace(wanted, countries=wanted.countries | {p.split("/")[0] for p in places})


def _several(name: str) -> frozenset[str]:
    return frozenset(v.strip() for v in request.args.getlist(name) if v.strip())


def _listed(name: str) -> frozenset[str]:
    return frozenset(v for raw in _several(name) for v in raw.split(",") if v)


def _job_filter() -> JobFilter | None:
    """The content filters of the request; None if one is unusable."""
    remote = request.args.get("remote", "")
    companies = [_number(raw) for raw in _several("company_id")]
    if remote not in {"", "true"} or None in companies:
        return None
    return _checked(JobFilter(
        texts=_several("q"), countries=_several("country"), regions=_several("region"),
        cities=_several("city"), sponsorship=request.args.get("sponsorship", "").strip(),
        levels=_listed("level"), hidden=_listed("hide"),
        remote=remote == "true", companies=frozenset(c for c in companies if c is not None),
    ))


def _body_filter(body: dict) -> JobFilter | None:
    """The filter of a JSON body; a missing field does not filter. A page opened before an
    update may still send one value where there is a list now."""
    empty = JobFilter().as_json()
    if not set(body) <= set(empty):
        return None
    data = {**empty, **body}

    def texts(value: Any) -> bool:
        return isinstance(value, str) or (
            isinstance(value, list) and all(isinstance(v, str) for v in value))

    companies = data["company_id"]
    if companies is not None and not isinstance(companies, list):
        companies = [companies]
    if (not all(texts(data[n]) for n in ("q", "country", "region", "city"))
            or not isinstance(data["sponsorship"], str)
            or not isinstance(data["remote"], bool)
            or not all(isinstance(data[n], list) and texts(data[n]) for n in ("level", "hide"))
            # type(): true is not an id.
            or not all(type(c) is int and 0 < c < 2**63 for c in companies or ())):
        return None
    wanted = JobFilter.from_json({**data, "company_id": companies})
    return _checked(replace(
        wanted, texts=frozenset(v.strip() for v in wanted.texts if v.strip())))


def _filters() -> dict[str, Any] | None:
    """The arguments of PostingsStore.list_page; None if one is unusable."""
    filters: dict[str, Any] = {}
    for name, allowed in _FILTERS.items():
        raw = request.args.get(name)
        if raw:
            if raw not in allowed:
                return None
            filters[name] = allowed[raw]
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
    """Same query as the list."""
    filters = _filters()
    if filters is None:
        return api_error("invalid_filter", 400)
    return jsonify(services().postings.filter_options(**filters))


@postings_bp.route("/api/postings/saved-filter", methods=["GET"])
def get_saved_filter():
    saved = services().postings.saved_filter()
    return jsonify({"filter": saved.as_json() if saved else None})


@postings_bp.route("/api/postings/saved-filter", methods=["PUT"])
def save_filter():
    """Decides which matching postings get questions and a place in the queue (#212)."""
    body = json_body()
    if body is None:
        return api_error("request_body_json", 400)
    wanted = _body_filter(body)
    if wanted is None:
        return api_error("invalid_filter", 400)
    changed = services().postings.save_filter(wanted)
    if changed:
        logger.info("Filter saved: %d postings went in or out", changed)
        _publish(None, changed)
        # The queue follows at once; reading new questions may take a while.
        services().bus.publish("coverage_updated", {"postings": 0})
    return jsonify({"filter": wanted.as_json()})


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
