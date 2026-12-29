"""Scaffold stub (#130); implemented by #146. Endpoints: SAD-TASK-032 6.2."""

from __future__ import annotations

from flask import Blueprint

monitor_bp = Blueprint("monitor", __name__)


@monitor_bp.route("/api/monitor/status", methods=["GET"])
def monitor_status():
    raise NotImplementedError


@monitor_bp.route("/api/monitor/pause", methods=["POST"])
def pause_monitor():
    raise NotImplementedError


@monitor_bp.route("/api/monitor/resume", methods=["POST"])
def resume_monitor():
    raise NotImplementedError


@monitor_bp.route("/api/monitor/run-now", methods=["POST"])
def run_now():
    raise NotImplementedError
