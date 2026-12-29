"""Scaffold stub (#130); implemented by #154. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

legal_bp = Blueprint("legal", __name__)


@legal_bp.route("/api/legal", methods=["GET"])
def list_legal():
    raise NotImplementedError


@legal_bp.route("/api/legal/<int:approval_id>/approve", methods=["POST"])
def approve_legal(approval_id: int):
    raise NotImplementedError


@legal_bp.route("/api/legal/<int:approval_id>/withdraw", methods=["POST"])
def withdraw_legal(approval_id: int):
    raise NotImplementedError
