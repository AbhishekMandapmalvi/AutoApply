"""Local, authenticated controls for signing in with ChatGPT."""

from flask import Blueprint, jsonify, request

from core import chatgpt_auth
from core.ai_engine import AIError
from core.chatgpt_transport import list_models

chatgpt_bp = Blueprint("chatgpt", __name__, url_prefix="/api/chatgpt")


@chatgpt_bp.get("/status")
def status():
    return jsonify(chatgpt_auth.status())


@chatgpt_bp.post("/sign-in")
def sign_in():
    data = request.get_json(silent=True)
    if data is None and not request.data:
        data = {}
    if not isinstance(data, dict):
        return jsonify(error="Envie uma solicitação JSON."), 400
    account_id = data.get("account_id")
    if account_id is not None and (
        not isinstance(account_id, str) or not account_id or len(account_id) > 200
    ):
        return jsonify(error="Selecione uma conta do ChatGPT válida."), 400
    try:
        result = chatgpt_auth.start_sign_in(account_id)
    except chatgpt_auth.ChatGPTAuthError as error:
        return jsonify(error=error.message, code=error.code), error.status_code or 400
    return jsonify(result)


@chatgpt_bp.post("/sign-out")
def sign_out():
    try:
        return jsonify(chatgpt_auth.sign_out())
    except chatgpt_auth.ChatGPTAuthError as error:
        return jsonify(error=error.message, code=error.code), error.status_code or 400


@chatgpt_bp.post("/cancel-sign-in")
def cancel_sign_in():
    try:
        return jsonify(chatgpt_auth.cancel_sign_in())
    except chatgpt_auth.ChatGPTAuthError as error:
        return jsonify(error=error.message, code=error.code), error.status_code or 400


@chatgpt_bp.get("/models")
def models():
    try:
        return jsonify(models=list_models())
    except AIError as error:
        return jsonify(error=str(error), details=error.as_dict()), error.details["http_status"] or 502
