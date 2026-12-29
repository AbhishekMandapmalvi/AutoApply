"""Legal-text approvals (SAD-TASK-032 6.2). One text is approved per request."""

from __future__ import annotations

from dataclasses import asdict

from flask import Blueprint, jsonify, request

from answers.legal import STATUSES, TextChanged
from db.errors import NotFound
from routes.common import api_error, json_body, services

legal_bp = Blueprint("legal", __name__)


@legal_bp.route("/api/legal", methods=["GET"])
def list_legal():
    status = request.args.get("status") or None
    if status is not None and status not in STATUSES:
        return api_error("invalid_filter", 400)
    return jsonify([asdict(a) for a in services().legal.list_needed(status)])


@legal_bp.route("/api/legal/<int:approval_id>/approve", methods=["POST"])
def approve_legal(approval_id: int):
    data = json_body()
    if data is None:
        return api_error("request_body_json", 400)
    shown_hash = data.get("text_hash")
    if not isinstance(shown_hash, str) or not shown_hash:
        return api_error("missing_fields", 400)
    try:
        approval = services().legal.approve(approval_id, shown_hash)
    except NotFound:
        return api_error("not_found", 404)
    except TextChanged:
        return api_error("text_changed", 409)
    return jsonify(asdict(approval))


@legal_bp.route("/api/legal/<int:approval_id>/withdraw", methods=["POST"])
def withdraw_legal(approval_id: int):
    try:
        approval = services().legal.withdraw(approval_id)
    except NotFound:
        return api_error("not_found", 404)
    return jsonify(asdict(approval))
