"""Helpers shared by the JSON blueprints (SAD 6)."""

from __future__ import annotations

import logging

from flask import current_app, jsonify, request

from core.i18n import t

logger = logging.getLogger(__name__)


def services():
    return current_app.extensions["autoapply"]


def api_error(code: str, status: int, **params: object):
    return jsonify({"error": t(f"common.errors.{code}", **params), "code": code}), status


def json_body() -> dict | None:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def page_args() -> tuple[int, int]:
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    return max(1, min(limit, 200)), max(0, offset)


def not_implemented(error: NotImplementedError):
    """Error handler: an endpoint or service that is not built yet answers 501."""
    logger.info("Not built yet: %s %s", request.method, request.path)
    return api_error("not_implemented", 501)
