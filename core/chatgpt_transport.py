"""Bounded Responses streaming and model discovery for a ChatGPT OAuth session."""

import json
import queue
import re
import threading
import time

import requests

from config.ai_destination import API_ENDPOINTS
from core import chatgpt_auth
from core.ai_engine import AIError

MODELS_URL = "https://api.openai.com/v1/models"
MAX_STREAM_BYTES = 4 * 1024 * 1024
MAX_JSON_BYTES = 512 * 1024
# The catalog includes model configuration and prompts alongside IDs and labels.
MAX_MODEL_CATALOG_BYTES = 4 * 1024 * 1024
MAX_REQUEST_BYTES = 1024 * 1024

_ERRORS = {
    "subscription_sharing_user_not_eligible": (
        "ineligible", "A conta, o plano ou o workspace do ChatGPT não está elegível para este uso."
    ),
    "subscription_sharing_usage_limit_exceeded": (
        "rate_limit", "O limite de uso do ChatGPT foi atingido. Confira o consumo e os limites em ChatGPT → Uso."
    ),
    "subscription_sharing_usage_unavailable": (
        "provider", "O ChatGPT não conseguiu verificar o uso do plano. Tente mais tarde."
    ),
    "subscription_sharing_unsupported_capability": (
        "capability", "O ChatGPT recusou este recurso para o modelo ou a conta selecionada."
    ),
    "subscription_sharing_route_not_supported": (
        "provider", "O ChatGPT recusou a rota de inferência para este tipo de cliente."
    ),
    "subscription_sharing_invalid_user": (
        "authentication", "A sessão do ChatGPT foi recusada. Entre novamente em Configurações."
    ),
    "chatpass_v2_scope_not_authorized": (
        "permission", "O AutoApply não recebeu permissão para usar o plano do ChatGPT."
    ),
    "chatpass_v2_invalid_authorization_context": (
        "permission", "O ChatGPT recusou a permissão associada a esta sessão."
    ),
    "model_not_found": ("model_unavailable", "Escolha um modelo disponível nesta conta do ChatGPT."),
    "context_length_exceeded": ("request", "O texto excede o limite do modelo selecionado."),
    "unsupported_parameter": ("capability", "O modelo ou a conta não aceita este parâmetro."),
    "unsupported_value": ("capability", "O modelo ou a conta não aceita este recurso."),
}
_HTTP_ERRORS = {
    400: ("request", "O ChatGPT recusou os parâmetros da solicitação."),
    401: ("authentication", "A sessão do ChatGPT foi recusada. Entre novamente em Configurações."),
    403: ("permission", "O ChatGPT bloqueou o acesso nesta conta, workspace ou região."),
    404: _ERRORS["model_not_found"],
    422: ("request", "O ChatGPT recusou os parâmetros da solicitação."),
    429: ("rate_limit", "O ChatGPT limitou a chamada. Confira o uso do plano e tente mais tarde."),
}
_SAFE_PARAMS = {"text.format", "text", "tools", "tools[0]", "tools[0].type", "tool_choice", "model"}


def _api_error(data, status=None, request_id=None):
    error = data.get("error", {}) if isinstance(data, dict) else {}
    if not isinstance(error, dict):
        error = {}
    code = error.get("code")
    code = code if isinstance(code, str) and code in _ERRORS else None
    category, message = _ERRORS[code] if code else _HTTP_ERRORS.get(
        status, ("provider", "O ChatGPT encerrou a solicitação. Tente novamente mais tarde.")
    )
    param = error.get("param")
    return AIError(
        category, message, status=status, code=code,
        param=param if isinstance(param, str) and param in _SAFE_PARAMS else None,
        request_id=request_id if isinstance(request_id, str)
        and re.fullmatch(r"req_[A-Za-z0-9_-]{1,100}", request_id) else None,
    )


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise AIError("timeout", "O ChatGPT excedeu o tempo de resposta. Tente novamente.")
    return remaining


def _chunks(response, deadline, limit):
    size = 0
    for chunk in response.iter_content(chunk_size=4096):
        _remaining(deadline)
        size += len(chunk)
        if size > limit:
            raise AIError("output_limit", "A resposta do ChatGPT excedeu o limite local de tamanho.")
        yield chunk


def _decode(data):
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        raise AIError("invalid_response", "O ChatGPT retornou dados em um formato inesperado.") from None
    if not isinstance(obj, dict):
        raise AIError("invalid_response", "O ChatGPT retornou dados em um formato inesperado.")
    return obj


def _read_error(response, deadline):
    try:
        return _decode(b"".join(_chunks(response, deadline, MAX_JSON_BYTES)))
    except AIError as error:
        if error.details["category"] == "timeout":
            raise
        return {}


def _events(chunks):
    buffer = bytearray()
    fields = []
    for chunk in chunks:
        lines = chunk.split(b"\n")
        if len(lines) == 1:
            buffer.extend(chunk)
            continue
        tail = lines.pop()
        buffer.extend(lines[0])
        lines[0] = bytes(buffer)
        buffer = bytearray(tail)
        for line in lines:
            line = line.rstrip(b"\r")
            if line.startswith(b"data:"):
                fields.append(line[5:].removeprefix(b" "))
            elif not line and fields:
                payload = b"\n".join(fields)
                fields.clear()
                if payload == b"[DONE]":
                    return
                yield _decode(payload)


def _read_completion(response, deadline):
    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    # The OAuth route can deliver valid SSE without this header. Completion is still mandatory.
    if content_type and content_type != "text/event-stream":
        raise AIError("invalid_response", "O ChatGPT não abriu um fluxo de resposta válido.")
    request_id = response.headers.get("x-request-id")
    completed_items = {}
    for event in _events(_chunks(response, deadline, MAX_STREAM_BYTES)):
        kind = event.get("type")
        result = event.get("response")
        if kind == "response.output_item.done":
            index = event.get("output_index")
            item = event.get("item")
            if type(index) is int and index >= 0 and isinstance(item, dict):
                completed_items[index] = item
        if kind == "response.completed" and isinstance(result, dict) and result.get("status") == "completed":
            # ChatGPT can send final items separately and leave the completion's output empty.
            if not result.get("output") and completed_items:
                return {**result, "output": [completed_items[index] for index in sorted(completed_items)]}
            return result
        if kind == "response.incomplete":
            raise AIError("output_limit", "O ChatGPT encerrou a resposta antes de completá-la.")
        if kind == "response.failed" or kind == "error":
            details = result if kind == "response.failed" else {"error": event}
            raise _api_error(details, request_id=request_id)
    raise AIError("invalid_response", "A transmissão do ChatGPT terminou sem uma resposta concluída.")


def _authorized(method, url, timeout, read, *, body=None):
    """Allow one retry on 401 with a fresh token and bound the entire operation."""
    deadline = time.monotonic() + timeout
    outcome = queue.Queue(maxsize=1)

    def request():
        with requests.Session() as client:
            # Avoid implicit .netrc authorization and environment-controlled proxies.
            client.trust_env = False
            rejected_token = None
            for attempt in range(2):
                _remaining(deadline)
                token = chatgpt_auth.access_token(force_refresh_for=rejected_token)
                remaining = _remaining(deadline)
                with client.request(
                    method, url,
                    headers={"Authorization": f"Bearer {token}"},
                    json=body, stream=True, allow_redirects=False,
                    timeout=(min(8, remaining), remaining),
                ) as response:
                    if response.status_code == 401 and attempt == 0:
                        rejected_token = token
                        continue
                    if response.status_code != 200:
                        raise _api_error(
                            _read_error(response, deadline),
                            response.status_code,
                            response.headers.get("x-request-id"),
                        )
                    return read(response, deadline)

    def worker():
        try:
            outcome.put(request())
        except chatgpt_auth.ChatGPTAuthError as error:
            outcome.put(AIError(
                "authentication", error.message, status=error.status_code, code=error.code
            ))
        except AIError as error:
            outcome.put(error)
        except requests.Timeout:
            outcome.put(AIError("timeout", "O ChatGPT excedeu o tempo de resposta. Tente novamente."))
        except requests.RequestException:
            outcome.put(AIError("connection", "Não foi possível conectar ao ChatGPT. Confira a rede."))
        except Exception:
            outcome.put(AIError("application", "Não foi possível processar a resposta do ChatGPT."))

    threading.Thread(target=worker, daemon=True).start()
    try:
        result = outcome.get(timeout=_remaining(deadline))
    except queue.Empty:
        raise AIError("timeout", "O ChatGPT excedeu o tempo de resposta. Tente novamente.") from None
    if isinstance(result, AIError):
        raise result
    return result


def list_models():
    def read(response, deadline):
        data = _decode(b"".join(_chunks(response, deadline, MAX_MODEL_CATALOG_BYTES)))
        models = data.get("models")
        if not isinstance(models, list):
            raise AIError("invalid_response", "O ChatGPT não retornou o catálogo de modelos.")
        return [
            {"id": model["slug"], "label": model["display_name"]}
            for model in models
            if isinstance(model, dict) and model.get("visibility") == "list"
            and isinstance(model.get("slug"), str) and model["slug"]
            and isinstance(model.get("display_name"), str) and model["display_name"]
        ]

    return _authorized("GET", MODELS_URL, 15, read)


def response(body, timeout):
    payload = {**body, "store": False, "stream": True}
    if len(json.dumps(payload)) > MAX_REQUEST_BYTES:
        raise AIError("input_limit", "A solicitação ao ChatGPT excede o limite local de tamanho.")
    return _authorized(
        "POST", API_ENDPOINTS["chatgpt"], timeout, _read_completion,
        body=payload,
    )
