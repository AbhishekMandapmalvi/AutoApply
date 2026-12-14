"""Aplicação Flask local para o fluxo assistido do AutoApply."""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

import app_state
from config.settings import get_data_dir
from db.database import Database
from routes.assistant import assistant_bp
from routes.chatgpt_auth import chatgpt_bp
from routes.config import config_bp
from routes.interview import interview_bp
from routes.job_sources import job_sources_bp
from routes.lifecycle import lifecycle_bp
from routes.pasted_jobs import pasted_jobs_bp

logger = logging.getLogger(__name__)


def _get_or_create_api_token() -> str:
    """Carrega ou cria a credencial local usada pelo navegador."""
    token_path = get_data_dir() / ".api_token"
    if token_path.exists():
        token = token_path.read_text(encoding="utf-8").strip()
        if token:
            return token

    token = secrets.token_hex(32)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(token, encoding="utf-8")
    try:
        token_path.chmod(0o600)
    except OSError:
        logger.debug("Não foi possível ajustar as permissões do token local.")
    return token


def _check_auth():
    if not request.path.startswith("/api/") or request.path == "/api/health":
        return None
    if os.environ.get("AUTOAPPLY_DEV"):
        return None

    received = request.headers.get("Authorization", "").encode()
    expected = f"Bearer {app_state.api_token}".encode()
    if not secrets.compare_digest(received, expected):
        return jsonify(error="Acesso não autorizado."), 401
    return None


class _RateLimiter:
    """Simple token bucket rate limiter keyed by (client_ip, bucket)."""

    # Bucket config: (max_tokens, refill_per_second)
    BUCKETS = {
        "write": (30, 30 / 60),     # 30 req/min for mutations
        "read": (60, 60 / 60),      # 60 req/min for reads
    }

    def __init__(self):
        self._state: dict[tuple[str, str], tuple[float, float]] = {}
        self._lock = threading.Lock()

    def _classify(self, path: str, method: str) -> str | None:
        """Classify a request into a rate limit bucket."""
        if not path.startswith("/api/"):
            return None
        if path == "/api/health":
            return None
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            return "write"
        return "read"

    def check(self, client_ip: str, path: str, method: str) -> int | None:
        """Check rate limit. Returns None if allowed, or seconds to retry."""
        bucket_name = self._classify(path, method)
        if bucket_name is None:
            return None

        max_tokens, refill_rate = self.BUCKETS[bucket_name]
        key = (client_ip, bucket_name)
        now = time.monotonic()

        with self._lock:
            tokens, last_time = self._state.get(key, (max_tokens, now))
            elapsed = now - last_time
            tokens = min(max_tokens, tokens + elapsed * refill_rate)

            if tokens >= 1.0:
                self._state[key] = (tokens - 1.0, now)
                return None
            else:
                self._state[key] = (tokens, now)
                wait = (1.0 - tokens) / refill_rate
                return int(wait) + 1


_rate_limiter = _RateLimiter()


def _check_rate_limit():
    """Rate limit middleware — returns 429 if limit exceeded."""
    if os.environ.get("AUTOAPPLY_DEV"):
        return None
    retry_after = _rate_limiter.check(
        request.remote_addr or "unknown", request.path, request.method
    )
    if retry_after is not None:
        resp = jsonify({"error": "Muitas solicitações. Tente novamente em instantes."})
        resp.status_code = 429
        resp.headers["Retry-After"] = str(retry_after)
        return resp


def handle_exception(error):
    if isinstance(error, HTTPException):
        messages = {
            404: "Página ou recurso não encontrado.",
            405: "Método não permitido.",
            413: "Arquivo acima do tamanho máximo permitido.",
        }
        if error.code == 400 and error.description == type(error).description:
            return jsonify(error="Solicitação inválida."), 400
        return jsonify(error=messages.get(error.code, error.description)), error.code
    logger.exception("Erro ao processar solicitação")
    return jsonify(error="Erro interno no AutoApply."), 500


def _add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.path == "/" or request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response


def create_app() -> Flask:
    app = Flask(__name__)
    app.config.update(
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
        TRUSTED_HOSTS=["127.0.0.1", "localhost"],
    )
    app_state.db = Database(get_data_dir() / "autoapply.db")
    app_state.api_token = _get_or_create_api_token()

    app.register_blueprint(lifecycle_bp)
    app.register_blueprint(assistant_bp)
    app.register_blueprint(interview_bp)
    app.register_blueprint(pasted_jobs_bp)
    app.register_blueprint(config_bp)
    app.register_blueprint(chatgpt_bp)
    app.register_blueprint(job_sources_bp)
    app.before_request(_check_auth)
    app.before_request(_check_rate_limit)
    app.after_request(_add_security_headers)
    app.register_error_handler(Exception, handle_exception)
    return app


app = create_app()
