"""Scaffold stub (#130); implemented by #147. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

reports_bp = Blueprint("reports", __name__)


@reports_bp.route("/api/reports/platform-split", methods=["GET"])
def platform_split():
    raise NotImplementedError
