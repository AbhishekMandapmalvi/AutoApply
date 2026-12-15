"""Provider clients, connectivity checks, and safe AI diagnostics."""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from urllib.parse import urlsplit

import requests

from config.ai_destination import API_ENDPOINTS, DEFAULT_MODELS, destination
from config.settings import LLMConfig, environment_credential


class AIError(RuntimeError):
    """Only curated diagnostics cross the HTTP/task/log boundary."""

    def __init__(self, category, message, *, status=None, code=None, param=None, request_id=None):
        super().__init__(message)
        self.details = dict(
            category=category,
            message=message,
            http_status=status,
            code=code,
            param=param,
            request_id=request_id,
        )

    def as_dict(self):
        return self.details.copy()


def check_ai_available(llm_config) -> bool:
    if not llm_config or not llm_config.provider:
        return False
    try:
        url, _ = destination(
            llm_config.provider,
            getattr(llm_config, "endpoint", ""),
            getattr(llm_config, "protocol", "auto"),
        )
        if llm_config.provider == "chatgpt":
            from core.chatgpt_auth import is_available

            return bool(llm_config.model and is_available())
        key, _ = environment_credential(llm_config)
        return bool(
            llm_config.api_key
            or key
            or (urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1"))
        )
    except ValueError:
        return False


def validate_api_key(provider: str, api_key: str, model: str | None = None) -> bool:
    """Compatibility wrapper; HTTP clients use test_configuration for diagnostics."""
    return test_configuration(LLMConfig(provider=provider, api_key=api_key, model=model or ""))[
        "valid"
    ]


def test_configuration(llm_config):
    model = llm_config.model or DEFAULT_MODELS.get(llm_config.provider, "")
    context = dict(provider=llm_config.provider, model=model)
    try:
        url, protocol = destination(llm_config.provider, llm_config.endpoint, llm_config.protocol)
        context.update(endpoint=url, protocol=protocol)
        if llm_config.provider == "chatgpt":
            return _test_chatgpt(llm_config, context)
        invoke_llm(
            "Reply with OK. No explanation.",
            llm_config,
            timeout_seconds=60,
            max_output_tokens=4096,
            test_request=True,
        )
        return dict(
            valid=True, message="O provedor gerou uma resposta com esta configuração.", **context
        )
    except AIError as e:
        return dict(valid=False, error=e.as_dict(), **context)
    except ValueError:
        return dict(
            valid=False,
            error=AIError(
                "configuration", "Confira provedor, modelo, protocolo e URL do servidor."
            ).as_dict(),
            **context,
        )
    except Exception:
        return dict(
            valid=False,
            error=AIError(
                "application",
                "Falha interna ao processar o teste de IA. Confira o protocolo e tente novamente.",
            ).as_dict(),
            **context,
        )


# Retry policy for provider adapters.
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def _call_llm(provider, api_key, model, prompt, timeout=120, **options):
    retries = options.pop("retries", MAX_RETRIES)
    deadline = time.monotonic() + timeout
    for attempt in range(retries + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AIError("timeout", "Tempo total de resposta da IA esgotado. Tente novamente.")
        try:
            if options.get("endpoint") or provider in ("openai", "deepseek", "compatible"):
                return _call_openai_compatible(
                    provider, api_key, model, prompt, remaining, **options
                )
            if provider == "anthropic":
                return _call_anthropic(api_key, model, prompt, remaining)
            if provider == "google":
                return _call_google(api_key, model, prompt, remaining)
            raise AIError("configuration", "Unsupported LLM provider / provedor não suportado")
        except AIError as e:
            if (
                e.details["http_status"] not in RETRYABLE_STATUS_CODES
                and e.details["category"] not in ("connection", "timeout")
            ) or attempt >= retries:
                raise
        except (requests.ConnectionError, requests.Timeout):
            if attempt >= retries:
                raise AIError(
                    "connection", "Não foi possível conectar ao provedor de IA."
                ) from None
        delay = RETRY_BASE_DELAY * (2**attempt)
        if time.monotonic() + delay >= deadline:
            raise AIError("timeout", "Tempo total de resposta da IA esgotado.")
        time.sleep(delay)
    raise AIError("provider", "O provedor não respondeu.")


def _post(url, *, timeout, **kwargs):
    # A wall-clock bound also covers slow/trickling bodies. No redirects with secrets.
    result = queue.Queue(maxsize=1)

    def run():
        try:
            result.put(
                requests.post(
                    url, timeout=(min(10, timeout), timeout), allow_redirects=False, **kwargs
                )
            )
        except Exception as e:
            result.put(e)

    threading.Thread(target=run, daemon=True).start()
    try:
        response = result.get(timeout=timeout)
    except queue.Empty:
        raise AIError(
            "timeout", "Tempo total de resposta da IA esgotado. Tente novamente."
        ) from None
    if isinstance(response, requests.Timeout):
        raise AIError("timeout", "O provedor excedeu o tempo de resposta.") from None
    if isinstance(response, Exception):
        raise AIError(
            "connection", "Falha de conexão com o provedor. Confira rede, TLS e destino."
        ) from None
    return response


def _json(resp):
    try:
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (ValueError, TypeError):
        raise AIError(
            "invalid_response", "O endpoint não retornou JSON válido no protocolo selecionado."
        ) from None


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise AIError(
            "empty_response",
            "O modelo não produziu texto. Confira o protocolo e o orçamento de saída.",
        )
    return value.strip()


def _responses_text(data):
    parts = [
        part
        for item in _response_objects(data.get("output"))
        if item.get("type") == "message"
        for part in _response_objects(item.get("content"))
    ]
    if any(part.get("type") == "refusal" for part in parts):
        raise AIError("refusal", "O modelo recusou este pedido.")
    return _text("".join(
        part["text"] for part in parts
        if part.get("type") == "output_text" and isinstance(part.get("text"), str)
    ))


def _call_anthropic(api_key, model, prompt, timeout):
    resp = _post(
        API_ENDPOINTS["anthropic"],
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": 8192,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        _raise_api_error("Anthropic", resp)
    data = _json(resp)
    return _text(
        "".join(
            x.get("text", "") for x in data.get("content", []) if x.get("type", "text") == "text"
        )
    )


def _call_openai_compatible(
    provider,
    api_key,
    model,
    prompt,
    timeout,
    *,
    endpoint="",
    protocol="auto",
    max_output_tokens=8192,
    test_request=False,
    response_format=None,
):
    url, protocol = destination(provider, endpoint, protocol)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    body = {"model": model}
    if protocol == "responses":
        body.update(
            input=[{"role": "user", "content": prompt}],
            max_output_tokens=max_output_tokens,
            store=False,
        )
        if test_request and (model == "gpt-6.1-sol" or model.startswith("gpt-6.1-sol-")):
            body["reasoning"] = {"effort": "low"}
        if response_format:
            body["text"] = {"format": response_format}
    else:
        body["messages"] = [{"role": "user", "content": prompt}]
        # Compatible vendors keep their documented Chat Completions parameter.
        official = provider == "openai" and url == "https://api.openai.com/v1/chat/completions"
        body["max_completion_tokens" if official else "max_tokens"] = max_output_tokens
        if official:
            body["store"] = False
        if response_format:
            if response_format.get("type") == "json_schema" and "schema" in response_format:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {k: v for k, v in response_format.items() if k != "type"},
                }
            else:
                body["response_format"] = response_format
    resp = _post(url, headers=headers, json=body, timeout=timeout)
    if resp.status_code != 200:
        _raise_api_error(provider.title(), resp)
    data = _json(resp)
    if protocol == "responses":
        if data.get("status") == "incomplete":
            raise AIError(
                "output_limit",
                "Resposta incompleta: orçamento de saída esgotado ou resposta interrompida.",
            )
        if data.get("status") in ("failed", "cancelled"):
            raise AIError("provider", "O provedor encerrou a geração sem uma resposta.")
        return _responses_text(data)
    try:
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise AIError("output_limit", "Resposta incompleta: limite de saída atingido.")
        if choice.get("message", {}).get("refusal"):
            raise AIError("refusal", "O modelo recusou este pedido.")
        return _text(choice["message"]["content"])
    except (KeyError, IndexError, TypeError):
        raise AIError(
            "invalid_response",
            "Resposta incompatível com Chat Completions. Confira endpoint e protocolo.",
        ) from None


def _call_google(api_key, model, prompt, timeout):
    resp = _post(
        API_ENDPOINTS["google"].format(model=model),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": 4096},
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        _raise_api_error("Google", resp)
    try:
        return _text(
            "".join(p.get("text", "") for p in _json(resp)["candidates"][0]["content"]["parts"])
        )
    except (KeyError, IndexError, TypeError):
        raise AIError("invalid_response", "Resposta incompatível com Google Gemini.") from None


def _raise_api_error(provider, resp):
    try:
        error = resp.json().get("error", {})
        if not isinstance(error, dict):
            error = {}
    except (ValueError, TypeError, AttributeError):
        error = {}
    # Never relay an arbitrary remote body: providers can echo keys and personal data.
    known_codes = {
        "invalid_api_key",
        "insufficient_quota",
        "rate_limit_exceeded",
        "model_not_found",
        "unsupported_parameter",
        "unsupported_value",
        "invalid_request_error",
        "permission_denied",
        "model_access_denied",
        "authentication_error",
        "context_length_exceeded",
        "billing_hard_limit_reached",
    }
    code = error.get("code") if error.get("code") in known_codes else None
    param = (
        error.get("param")
        if error.get("param")
        in {
            "max_tokens",
            "max_completion_tokens",
            "max_output_tokens",
            "model",
            "reasoning.effort",
            "temperature",
            "response_format",
            "text.format",
        }
        else None
    )
    status = resp.status_code
    category, message = "provider", "Falha no provedor de IA. Tente novamente mais tarde."
    if status == 401:
        category, message = (
            "authentication",
            "Credencial recusada pelo provedor. Confira a chave e o projeto.",
        )
    elif status == 403:
        category, message = (
            "permission",
            "Acesso negado: confira permissões do projeto e acesso ao modelo.",
        )
    elif code == "model_not_found" or status == 404:
        category, message = (
            "model_unavailable",
            "Modelo ou endpoint indisponível neste contexto. Confira o ID, o protocolo e o acesso da conta.",
        )
    elif code in {"insufficient_quota", "billing_hard_limit_reached"}:
        category, message = (
            "quota",
            "Cota ou saldo do projeto insuficiente. Confira o faturamento no provedor.",
        )
    elif status == 429:
        category, message = (
            "rate_limit",
            "Limite de requisições do provedor atingido. Aguarde antes de testar novamente.",
        )
    elif status in (400, 422):
        category, message = "request", "O provedor recusou os parâmetros da requisição."
    elif 300 <= status < 400:
        category, message = (
            "endpoint",
            "O endpoint redirecionou a requisição. Informe o destino final; a chave não foi encaminhada.",
        )
    if code in ("permission_denied", "model_access_denied"):
        category, message = "permission", "O projeto não tem permissão para esta chamada ou modelo."
    if code:
        message += " Código: " + code + "."
    if param:
        message += " Parâmetro: " + param + "."
    message = f"{provider} API ({status}): " + message
    request_id = resp.headers.get("x-request-id", "")
    request_id = (
        request_id
        if isinstance(request_id, str) and re.fullmatch(r"req_[a-zA-Z0-9_-]{1,100}", request_id)
        else None
    )
    raise AIError(category, message, status=status, code=code, param=param, request_id=request_id)


def invoke_llm(
    prompt,
    llm_config,
    timeout_seconds=120,
    *,
    max_output_tokens=8192,
    test_request=False,
    response_format=None,
):
    if not llm_config or not llm_config.provider:
        raise AIError("configuration", "No AI provider configured. Configure a IA para continuar.")
    endpoint = getattr(llm_config, "endpoint", "")
    protocol = getattr(llm_config, "protocol", "auto")
    url, _ = destination(llm_config.provider, endpoint, protocol)
    if llm_config.provider == "chatgpt":
        from core.chatgpt_transport import response as stream_response

        if not llm_config.model:
            raise AIError("configuration", "Escolha um modelo da sua conta do ChatGPT.")
        body = {
            "model": llm_config.model,
            "input": [{"role": "user", "content": prompt}],
        }
        if response_format:
            body["text"] = {"format": response_format}
        return _responses_text(stream_response(body, timeout_seconds))
    env_key, _ = environment_credential(llm_config)
    api_key = llm_config.api_key or env_key
    local = urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1")
    if not api_key and not local:
        raise AIError(
            "credential_missing",
            "No AI provider credential configured. Informe uma chave para este provedor e destino.",
        )
    model = llm_config.model or DEFAULT_MODELS.get(llm_config.provider, "")
    if not model:
        raise AIError("configuration", "Informe o ID do modelo.")
    # All production operations use one request, with a total deadline and no paid retries.
    return _call_llm(
        llm_config.provider,
        api_key,
        model,
        prompt,
        timeout_seconds,
        endpoint=endpoint,
        protocol=protocol,
        max_output_tokens=max_output_tokens,
        test_request=test_request,
        response_format=response_format,
        retries=0,
    )


WEB_SEARCH_BLOCKED_DOMAINS = ("linkedin.com", "jooble.org", "jooble.com")
_WEB_SEARCH_CONFIGURATION = (
    "Configure OpenAI com uma chave de API e o protocolo Responses para usar a busca na web."
)


def _web_search_key(llm_config) -> str:
    if not llm_config or llm_config.provider != "openai":
        return ""
    try:
        url, protocol = destination(llm_config.provider, llm_config.endpoint, llm_config.protocol)
        if url != API_ENDPOINTS["openai"] or protocol != "responses":
            return ""
        env_key, _ = environment_credential(llm_config)
        return llm_config.api_key or env_key
    except ValueError:
        return ""


def web_search_available(llm_config) -> bool:
    """Whether the selected configuration can attempt an official web search."""
    if llm_config and llm_config.provider == "chatgpt":
        return check_ai_available(llm_config)
    return bool(_web_search_key(llm_config))


def _web_source_url(value, *, allow_job_boards=False) -> str:
    if not isinstance(value, str) or not value or any(ch.isspace() for ch in value):
        return ""
    try:
        url = urlsplit(value)
        host = (url.hostname or "").rstrip(".")
        if (
            url.scheme != "https"
            or not host
            or url.port not in (None, 443)
            or url.username is not None
            or url.password is not None
            or (not allow_job_boards and any(
                host == domain or host.endswith("." + domain) for domain in WEB_SEARCH_BLOCKED_DOMAINS
            ))
        ):
            return ""
    except ValueError:
        return ""
    return value


def _response_objects(items):
    if isinstance(items, list):
        yield from (item for item in items if isinstance(item, dict))


def _web_search_output(data, *, allow_job_boards=False) -> tuple[str, set[str]]:
    if data.get("status") == "incomplete":
        raise AIError("output_limit", "A busca ficou incompleta. Tente buscar menos vagas.")
    if data.get("status") != "completed":
        raise AIError("provider", "O provedor encerrou a busca sem uma resposta completa.")

    output = data.get("output")
    if not isinstance(output, list):
        raise AIError("invalid_response", "O provedor não retornou o resultado da busca na web.")
    completed_search = False
    chunks = []
    sources = set()
    for item in _response_objects(output):
        if item.get("type") == "web_search_call" and item.get("status") == "completed":
            action = item.get("action")
            if isinstance(action, dict) and action.get("type") == "search":
                completed_search = True
                for source in _response_objects(action.get("sources")):
                    if url := _web_source_url(source.get("url"), allow_job_boards=allow_job_boards):
                        sources.add(url)
        if item.get("type") != "message" or item.get("status") != "completed":
            continue
        for part in _response_objects(item.get("content")):
            if part.get("type") == "refusal":
                raise AIError("refusal", "O modelo recusou a busca na web.")
            if part.get("type") != "output_text" or not isinstance(part.get("text"), str):
                continue
            chunks.append(part["text"])
            for annotation in _response_objects(part.get("annotations")):
                if annotation.get("type") == "url_citation" and (
                    url := _web_source_url(annotation.get("url"), allow_job_boards=allow_job_boards)
                ):
                    sources.add(url)
    if not completed_search:
        raise AIError(
            "search_not_run",
            "O provedor não concluiu uma busca na web. Confira se o modelo oferece essa ferramenta.",
        )
    return _text("".join(chunks)), sources


def invoke_web_search(
    llm_config, prompt, *, response_format, timeout_seconds=75, max_output_tokens=3500,
    allow_job_boards=False, user_location=None,
) -> tuple[str, set[str]]:
    """Run the OpenAI web search tool and return the text and provider-reported URLs."""
    chatgpt = llm_config and llm_config.provider == "chatgpt"
    api_key = "" if chatgpt else _web_search_key(llm_config)
    if chatgpt:
        destination(llm_config.provider, llm_config.endpoint, llm_config.protocol)
        if not llm_config.model:
            raise AIError("configuration", "Escolha um modelo da sua conta do ChatGPT.")
    elif not api_key:
        raise AIError("configuration", _WEB_SEARCH_CONFIGURATION)
    model = llm_config.model or DEFAULT_MODELS["openai"]
    tool = {"type": "web_search", "external_web_access": True}
    if not allow_job_boards:
        tool["filters"] = {"blocked_domains": list(WEB_SEARCH_BLOCKED_DOMAINS)}
    if user_location:
        tool["user_location"] = user_location
    body = {
        "model": model,
        "input": [{"role": "user", "content": prompt}],
        "store": False,
        "tools": [tool],
        "tool_choice": "required",
        "include": ["web_search_call.action.sources"],
    }
    if response_format or not chatgpt:
        body["text"] = {"format": response_format}
    if chatgpt:
        from core.chatgpt_transport import response as stream_response

        return _web_search_output(stream_response(body, timeout_seconds), allow_job_boards=allow_job_boards)
    body.update(max_tool_calls=6, max_output_tokens=max_output_tokens)
    if model == "gpt-6.1-sol" or model.startswith("gpt-6.1-sol-"):
        body["reasoning"] = {"effort": "low"}
    response = _post(
        API_ENDPOINTS["openai"],
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        json=body,
        timeout=timeout_seconds,
    )
    if response.status_code != 200:
        _raise_api_error("OpenAI", response)
    return _web_search_output(_json(response), allow_job_boards=allow_job_boards)


def _test_chatgpt(llm_config, context):
    """Use synthetic prompts to test Responses, JSON Schema and the web tool."""
    schema = {
        "type": "json_schema",
        "name": "autoapply_connection_test",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
            "additionalProperties": False,
        },
    }
    capabilities = {"structured_output": None, "web_search": None}
    details = {}
    context.update(capabilities=capabilities, capability_details=details)
    text_prompt = 'Return only {"ok": true}.'
    try:
        text = invoke_llm(text_prompt, llm_config, 18, response_format=schema)
    except AIError as error:
        if error.details["category"] not in {"capability", "request"}:
            raise
        capabilities["structured_output"] = False
        details["structured_output"] = str(error)
        invoke_llm("Reply with OK.", llm_config, 18)
    else:
        try:
            parsed = json.loads(text)
            capabilities["structured_output"] = (
                isinstance(parsed, dict) and parsed.keys() == {"ok"} and parsed["ok"] is True
            )
        except (ValueError, RecursionError):
            capabilities["structured_output"] = False
        if not capabilities["structured_output"]:
            details["structured_output"] = "A resposta não correspondeu ao JSON Schema do teste."

    try:
        _, sources = invoke_web_search(
            llm_config,
            "Search for the OpenAI developer documentation. Reply briefly and cite a source.",
            response_format=None,
            timeout_seconds=24,
        )
        capabilities["web_search"] = bool(sources)
        if not sources:
            details["web_search"] = "A busca foi concluída sem fontes verificáveis."
    except AIError as error:
        if error.details["category"] in {"capability", "request", "search_not_run", "refusal"}:
            capabilities["web_search"] = False
        details["web_search"] = str(error)
    return dict(valid=True, message="O ChatGPT gerou uma resposta com o modelo selecionado.", **context)


# Names retained for consumers of the guided configuration API.
AIProviderError = AIError
diagnose_provider = test_configuration
