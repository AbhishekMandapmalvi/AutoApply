"""Scaffold stub (#130); implemented by #160. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

queue_bp = Blueprint("queue", __name__)


@queue_bp.route("/api/queue", methods=["GET"])
def list_queue():
    raise NotImplementedError


@queue_bp.route("/api/queue/refresh", methods=["POST"])
def refresh_queue():
    raise NotImplementedError


@queue_bp.route("/api/queue/open-next", methods=["POST"])
def open_next():
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/open", methods=["POST"])
def open_item(item_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/release", methods=["POST"])
def release_item(item_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/submitted", methods=["POST"])
def mark_submitted(item_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/retry", methods=["POST"])
def retry_item(item_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/dismiss", methods=["POST"])
def dismiss_item(item_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/outcome", methods=["POST"])
def record_outcome(item_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/evidence", methods=["GET"])
def list_evidence(item_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/<int:item_id>/evidence/<int:evidence_id>/screenshot", methods=["GET"])
def get_screenshot(item_id: int, evidence_id: int):
    raise NotImplementedError


@queue_bp.route("/api/queue/approval-preview", methods=["GET"])
def approval_preview():
    raise NotImplementedError


@queue_bp.route("/api/queue/approve-all", methods=["POST"])
def approve_all():
    raise NotImplementedError
