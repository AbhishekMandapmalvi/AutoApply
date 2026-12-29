"""Scaffold stub (#130); implemented by #152. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

needs_answer_bp = Blueprint("needs_answer", __name__)


@needs_answer_bp.route("/api/needs-answer", methods=["GET"])
def list_needs_answer():
    raise NotImplementedError


@needs_answer_bp.route("/api/needs-answer/answer", methods=["POST"])
def answer_question():
    raise NotImplementedError


@needs_answer_bp.route("/api/needs-answer/confirm", methods=["POST"])
def confirm_suggestion():
    raise NotImplementedError
