"""Configuration and setup status routes.

Implements: FR-009 (configuration API), FR-010 (setup status).
"""

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request
from pydantic import ValidationError

from config.settings import (
    RETIRED_PLATFORMS,
    AppConfig,
    is_first_run,
    load_config,
    retired_platforms,
    save_config,
)
from core.i18n import t
from routes.common import services

logger = logging.getLogger(__name__)

config_bp = Blueprint("config", __name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@config_bp.route("/api/config", methods=["GET"])
def get_config():
    config = load_config()
    if config is None:
        return jsonify({})
    return jsonify(config.model_dump())


@config_bp.route("/api/config", methods=["PUT"])
def update_config():
    data = request.get_json()
    if data is None:
        return jsonify({"error": t("errors.request_body_json")}), 400
    bot = data.get("bot") if isinstance(data, dict) else None
    retired = retired_platforms(bot.get("enabled_platforms")) if isinstance(bot, dict) else []
    if retired:
        names = ", ".join(dict.fromkeys(RETIRED_PLATFORMS[p.strip().lower()] for p in retired))
        return jsonify({"error": t("errors.platform_retired", platforms=names)}), 400
    try:
        existing = load_config()
        if existing:
            merged = existing.model_dump()
            for key, value in data.items():
                if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                    merged[key].update(value)
                else:
                    merged[key] = value
            config = AppConfig(**merged)
        else:
            config = AppConfig(**data)
    except ValidationError as e:
        return jsonify({"error": t("errors.invalid_config", count=e.error_count())}), 400
    if not 0 <= config.bot.min_match_score <= 100:
        return jsonify({"error": t("errors.min_score_range")}), 400
    save_config(config)
    _apply_changes(existing, config)
    return jsonify({"success": True})


def _apply_changes(old: AppConfig | None, new: AppConfig) -> None:
    """Let running services act on saved settings without waiting for a poll."""
    if old is None or old.profile != new.profile:
        services().import_profile()

    def matching(c: AppConfig) -> tuple:
        return (c.search_criteria, c.bot.min_match_score, c.company_blacklist)

    if old is None or matching(old) != matching(new):
        services().rescorer.request()
    if old is None or old.monitor != new.monitor:
        services().monitor.wake()


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

@config_bp.route("/api/setup/status", methods=["GET"])
def setup_status():
    return jsonify({"is_first_run": is_first_run()})
