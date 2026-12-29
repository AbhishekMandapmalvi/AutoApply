"""Login handoff routes: the user signs in themselves in the bot's browser.

Implements: FR-089 (browser handoff login decision).
"""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request

from core.i18n import t

logger = logging.getLogger(__name__)

portal_auth_bp = Blueprint("portal_auth", __name__)


# ---------------------------------------------------------------------------
# Login decision (browser handoff)
# ---------------------------------------------------------------------------


@portal_auth_bp.route("/api/portal-auth/login-decision", methods=["POST"])
def login_decision():
    """Set the user's login decision when the bot is waiting at a login gate.

    Body: {"decision": "done" | "skip"}
    """
    import app_state

    data = request.get_json(silent=True) or {}
    decision = (data.get("decision") or "").strip().lower()

    if decision not in ("done", "skip"):
        return jsonify({"error": t("portal_auth.invalid_decision")}), 400

    state = app_state.bot_state
    if not state.awaiting_login:
        return jsonify({"error": t("portal_auth.not_awaiting_login")}), 409

    state.set_login_decision(decision)
    return jsonify({"message": t("portal_auth.decision_set")})


@portal_auth_bp.route("/api/portal-auth/login-status", methods=["GET"])
def login_status():
    """Get the current login gate status."""
    import app_state

    state = app_state.bot_state
    return jsonify({
        "awaiting_login": state.awaiting_login,
        "login_context": state.login_context,
    })
