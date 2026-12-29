"""Scaffold stub (#130); implemented by #148. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

answers_bp = Blueprint("answers", __name__)


@answers_bp.route("/api/answers", methods=["GET"])
def list_answers():
    raise NotImplementedError


@answers_bp.route("/api/answers", methods=["POST"])
def add_answer():
    raise NotImplementedError


@answers_bp.route("/api/answers", methods=["DELETE"])
def delete_all_answers():
    raise NotImplementedError


@answers_bp.route("/api/answers/<int:answer_id>", methods=["PATCH"])
def update_answer(answer_id: int):
    raise NotImplementedError


@answers_bp.route("/api/answers/<int:answer_id>", methods=["DELETE"])
def delete_answer(answer_id: int):
    raise NotImplementedError


@answers_bp.route("/api/answers/export", methods=["GET"])
def export_answers():
    raise NotImplementedError


@answers_bp.route("/api/answers/import", methods=["POST"])
def import_answers():
    raise NotImplementedError
