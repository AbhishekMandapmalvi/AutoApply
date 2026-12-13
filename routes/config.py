"""Validação e remoção da credencial do provedor de IA."""

from flask import Blueprint, jsonify, request
from pydantic import ValidationError

from config.settings import LLMConfig, load_config, remove_credential, save_config
from core.ai_configuration import public_llm, resolve_draft
from core.ai_engine import diagnose_provider

config_bp = Blueprint("config", __name__)


@config_bp.route("/api/ai/validate", methods=["POST"])
def validate_ai_key():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Envie uma configuração JSON"), 400
    try:
        existing = load_config()
        draft = resolve_draft(data, existing.llm if existing else None)
    except ValidationError:
        return jsonify(error="Configuração de IA inválida"), 400
    except ValueError as e:
        return jsonify(valid=False, error=dict(category="configuration", message=str(e))), 400
    return jsonify(diagnose_provider(draft))


@config_bp.route("/api/ai/credential", methods=["DELETE"])
def delete_ai_credential():
    config = load_config()
    if config is None:
        return jsonify(success=True, llm=public_llm(LLMConfig()))
    if config.llm.provider == "chatgpt":
        return jsonify(error="Use Sair do ChatGPT para desconectar esta conta."), 400
    try:
        remove_credential(config.llm)
        save_config(config)
    except Exception:
        return jsonify(error="Não foi possível remover a chave do cofre do sistema."), 400
    return jsonify(success=True, llm=public_llm(config.llm))
