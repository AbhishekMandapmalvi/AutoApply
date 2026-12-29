"""Scaffold stub (#130); implemented by #135. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

watchlist_bp = Blueprint("watchlist", __name__)


@watchlist_bp.route("/api/watchlist", methods=["GET"])
def list_companies():
    raise NotImplementedError


@watchlist_bp.route("/api/watchlist", methods=["POST"])
def add_company():
    raise NotImplementedError


@watchlist_bp.route("/api/watchlist/<int:company_id>", methods=["PATCH"])
def update_company(company_id: int):
    raise NotImplementedError


@watchlist_bp.route("/api/watchlist/<int:company_id>", methods=["DELETE"])
def delete_company(company_id: int):
    raise NotImplementedError


@watchlist_bp.route("/api/watchlist/load-starting", methods=["POST"])
def load_starting_list():
    raise NotImplementedError
