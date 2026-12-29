"""Scaffold stub (#130); implemented by #140. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

postings_bp = Blueprint("postings", __name__)


@postings_bp.route("/api/postings", methods=["GET"])
def list_postings():
    raise NotImplementedError


@postings_bp.route("/api/postings/<int:posting_id>", methods=["GET"])
def get_posting(posting_id: int):
    raise NotImplementedError


@postings_bp.route("/api/postings/seen", methods=["POST"])
def mark_seen():
    raise NotImplementedError


@postings_bp.route("/api/postings/<int:posting_id>/dismiss", methods=["POST"])
def dismiss_posting(posting_id: int):
    raise NotImplementedError


@postings_bp.route("/api/postings/<int:posting_id>/restore", methods=["POST"])
def restore_posting(posting_id: int):
    raise NotImplementedError
