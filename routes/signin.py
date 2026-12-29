"""Scaffold stub (#130); implemented by #183. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

signin_bp = Blueprint("signin", __name__)


@signin_bp.route("/api/signin", methods=["GET"])
def list_sessions():
    raise NotImplementedError


@signin_bp.route("/api/signin/<int:company_id>/open", methods=["POST"])
def open_sign_in(company_id: int):
    raise NotImplementedError


@signin_bp.route("/api/signin/waiting", methods=["GET"])
def waiting_items():
    raise NotImplementedError


@signin_bp.route("/api/signin/report", methods=["GET"])
def session_report():
    raise NotImplementedError
