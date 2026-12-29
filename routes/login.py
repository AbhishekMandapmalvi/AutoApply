"""Sign-in browser routes: open the app's browser profile so the user can sign in.

Implements: FR-068 (platform login browser).
"""

from __future__ import annotations

import logging
import subprocess
from urllib.parse import urlparse

from flask import Blueprint, jsonify, request

import app_state
from config.settings import get_data_dir
from core.chrome import find_browser
from core.i18n import t

logger = logging.getLogger(__name__)

login_bp = Blueprint("login", __name__)


@login_bp.route("/api/login/open", methods=["POST"])
def login_open():
    """Open a browser on the app's own profile at a web address."""
    data = request.get_json()
    if not data or "url" not in data:
        return jsonify({"error": t("errors.url_required")}), 400

    url = data["url"]
    try:
        parsed = urlparse(url)
        scheme, host = parsed.scheme.lower(), parsed.hostname
    except (ValueError, TypeError, AttributeError):
        return jsonify({"error": t("errors.invalid_url")}), 400
    # Only web pages: never file:, javascript: or a browser command-line switch.
    if scheme not in ("http", "https") or not host:
        return jsonify({"error": t("errors.invalid_url")}), 400

    browser_path = find_browser()
    if not browser_path:
        return jsonify({
            "error": t("errors.chrome_not_found"),
        }), 500

    profile_dir = str(get_data_dir() / "browser_profile")

    with app_state.login_lock:
        if app_state.login_proc is not None:
            try:
                app_state.login_proc.terminate()
            except Exception as e:
                logger.debug("Failed to terminate previous login browser: %s", e)
            app_state.login_proc = None

        try:
            proc = subprocess.Popen(
                [
                    browser_path,
                    f"--user-data-dir={profile_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-default-apps",
                    "--new-window",
                    url,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            app_state.login_proc = proc
            logger.info("Login browser opened (PID %d): %s", proc.pid, host)
        except Exception as e:
            logger.error("Failed to open login browser: %s", e)
            return jsonify({"error": t("errors.chrome_failed", error=str(e))}), 500

    return jsonify({"status": "opening"})


@login_bp.route("/api/login/close", methods=["POST"])
def login_close():
    """Close the login browser."""
    with app_state.login_lock:
        if app_state.login_proc is None:
            return jsonify({"status": "already_closed"})
        proc = app_state.login_proc
        app_state.login_proc = None

    try:
        proc.terminate()
    except Exception as e:
        logger.debug("Failed to terminate login browser: %s", e)
    return jsonify({"status": "closed"})


@login_bp.route("/api/login/status", methods=["GET"])
def login_status():
    """Check if a login browser is currently open."""
    with app_state.login_lock:
        if app_state.login_proc is None:
            return jsonify({"open": False})
        if app_state.login_proc.poll() is not None:
            app_state.login_proc = None
            return jsonify({"open": False})
        return jsonify({"open": True})
