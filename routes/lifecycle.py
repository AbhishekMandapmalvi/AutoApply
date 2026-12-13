"""Página inicial e verificação de disponibilidade."""

from flask import Blueprint, jsonify, render_template

import app_state

lifecycle_bp = Blueprint("lifecycle", __name__)


@lifecycle_bp.get("/")
def index():
    return render_template("index.html", api_token=app_state.api_token)


@lifecycle_bp.get("/api/health")
def health_check():
    return jsonify(status="ok")
