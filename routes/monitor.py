"""Monitor status, pause, resume and run-now (SAD 6.2, #146)."""

from __future__ import annotations

from dataclasses import asdict

from flask import Blueprint, jsonify

from routes.common import api_error, services

monitor_bp = Blueprint("monitor", __name__)


def _status(code: int = 200):
    return jsonify(asdict(services().monitor.status())), code


@monitor_bp.route("/api/monitor/status", methods=["GET"])
def monitor_status():
    return _status()


@monitor_bp.route("/api/monitor/pause", methods=["POST"])
def pause_monitor():
    services().monitor.pause()
    return _status()


@monitor_bp.route("/api/monitor/resume", methods=["POST"])
def resume_monitor():
    services().monitor.resume()
    return _status()


@monitor_bp.route("/api/monitor/run-now", methods=["POST"])
def run_now():
    monitor = services().monitor
    if monitor.status().paused:
        return api_error("monitor_paused", 409)
    monitor.run_now()
    return _status(202)
