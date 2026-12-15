"""Official Sign in with ChatGPT for a local AutoApply instance."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from time import monotonic, sleep, time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import jwt
import requests

from core.chatgpt_vault import VaultError, VaultUnavailable, locked_vault

_logger = logging.getLogger(__name__)

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
_DISCOVERY_URL = f"{ISSUER}/.well-known/openid-configuration"
_JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
_AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
_TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
_REGISTER = "dynamic_agent_client"
_CALLBACK = "/auth/callback"
_SCOPE = "chatgpt.tokens.use.direct email offline_access openid profile resource.invoke"
_REQUIRED_SCOPES = {"chatgpt.tokens.use.direct", "resource.invoke"}
_REFRESH_MARGIN = 60
_SIGN_IN_TIMEOUT = 300
_HTTP_TIMEOUT = (3, 6)
_REFRESH_ERRORS = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused",
}


class ChatGPTAuthError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _expired() -> ChatGPTAuthError:
    return ChatGPTAuthError("expired", "A sessão do ChatGPT expirou. Entre novamente.", 401)


def _denied() -> ChatGPTAuthError:
    return ChatGPTAuthError(
        "denied", "O uso do plano do ChatGPT precisa ser autorizado nas Configurações.", 403,
    )


def _ineligible() -> ChatGPTAuthError:
    return ChatGPTAuthError(
        "ineligible", "Esta conta ou espaço de trabalho não pode usar o plano do ChatGPT no AutoApply.", 403,
    )


def _unavailable() -> ChatGPTAuthError:
    return ChatGPTAuthError("error", "O ChatGPT está indisponível. Tente novamente em instantes.", 503)


def _verification_failed() -> ChatGPTAuthError:
    return ChatGPTAuthError("error", "Não foi possível validar a identidade da conta do ChatGPT.", 502)


class _TokenError(ChatGPTAuthError):
    def __init__(self, oauth_code: str, error: ChatGPTAuthError):
        super().__init__(error.code, error.message, error.status_code)
        self.oauth_code = oauth_code


@dataclass(repr=False)
class _Attempt:
    identifier: str
    redirect_uri: str
    client_id: str
    account_id: str | None
    state: str
    nonce: str
    verifier: str
    deadline: float


@contextmanager
def _vault():
    try:
        with locked_vault() as vault:
            yield vault
    except VaultUnavailable as exc:
        raise ChatGPTAuthError("vault_unavailable", str(exc), 503) from None
    except VaultError as exc:
        raise ChatGPTAuthError("error", str(exc), 503) from None


def _record(state: dict) -> dict:
    return state.get("accounts", {}).get(state.get("active_account"), {})


def _permitted(scopes: list[str]) -> bool:
    return _REQUIRED_SCOPES.issubset(scopes)


def _available(record: dict) -> bool:
    tokens = record.get("tokens", {})
    return bool(
        tokens.get("access_token") and _permitted(tokens["scopes"])
        and (tokens["expires_at"] > time() or tokens.get("refresh_token"))
    )


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _public_status(state: dict) -> dict:
    current = _record(state)
    accounts = [
        {"id": identifier, "label": f"{record.get('email') or 'ChatGPT'} · {identifier[:8]}"}
        for identifier, record in state.get("accounts", {}).items()
    ]
    available = _available(current)
    active_id = state.get("active_account")
    if state.get("attempt"):
        if state["attempt"]["expires_at"] > time():
            return {
                "status": "pending", "message": "Selecione sua conta e autorize o AutoApply na aba do ChatGPT. Se fechou a aba, cancele para tentar de novo.",
                "accounts": accounts, "account_id": active_id, "available": available,
            }
        return {
            "status": "expired",
            "message": "O prazo da autorização terminou. Comece um novo login.",
            "accounts": accounts, "account_id": active_id, "available": available,
        }
    event = state.get("event")
    if event:
        event_status, message = event["status"], event["message"]
    elif current.get("needs_consent"):
        event_status, message = "denied", _denied().message
    elif available:
        event_status, message = "connected", "Conta do ChatGPT conectada."
    elif current:
        event_status, message = "expired", _expired().message
    else:
        event_status, message = "signed_out", "Conecte uma conta do ChatGPT."
    return {
        "status": event_status, "message": message, "accounts": accounts,
        "account_id": active_id, "available": available,
    }


def status() -> dict:
    try:
        with _vault() as vault:
            return _public_status(vault.load(check_storage=True))
    except ChatGPTAuthError as exc:
        return {"status": exc.code, "message": exc.message, "accounts": [], "available": False}


def is_available() -> bool:
    return status()["available"]


def _set_event(state: dict, error: ChatGPTAuthError) -> None:
    state["event"] = {"status": error.code, "message": error.message}


def _callback_server():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, status_code: int, message: str):
            data = message.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if len(self.path) > 16384:
                self._reply(400, "Resposta de autorização inválida.")
                return
            try:
                url = urlsplit(self.path)
                parameters = parse_qs(url.query, max_num_fields=16, keep_blank_values=True)
            except ValueError:
                self._reply(400, "Resposta de autorização inválida.")
                return
            if (
                url.path != _CALLBACK or url.netloc or url.fragment
                or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
            ):
                self._reply(404, "Página indisponível.")
                return
            states = parameters.get("state", [])
            if (
                len(states) != 1 or not states[0].isascii()
                or not hmac.compare_digest(states[0], self.server.attempt.state)
            ):
                self._reply(400, "Resposta de autorização inválida.")
                return
            if any(len(values) != 1 for values in parameters.values()):
                self._reply(400, "Resposta de autorização inválida.")
                return
            if monotonic() >= self.server.attempt.deadline:
                self._reply(410, "O prazo da autorização terminou. Volte ao AutoApply e tente novamente.")
                return
            self.server.result = {key: values[0] for key, values in parameters.items()}
            self._reply(200, "Resposta recebida. Volte ao AutoApply para ver o resultado.")

    class CallbackServer(HTTPServer):
        def get_request(self):
            connection, address = super().get_request()
            connection.settimeout(2)
            return connection, address

        def handle_error(self, request, client_address):
            # The URL contains an authorization code and must not appear in server logs.
            pass

    server = CallbackServer(("127.0.0.1", 0), Handler)
    server.timeout = 0.3
    server.result = None
    return server


def _serve_callback(server, attempt: _Attempt, cancelled: threading.Event) -> None:
    with server:
        while monotonic() < attempt.deadline and server.result is None and not cancelled.is_set():
            server.handle_request()
        if cancelled.is_set():
            return
        if server.result is not None:
            _finish_sign_in(attempt, server.result)
        else:
            _fail_sign_in(attempt, ChatGPTAuthError(
                "expired", "O prazo da autorização terminou. Comece um novo login.", 401,
            ))


def start_sign_in(account_id: str | None = None) -> dict:
    """Start one ephemeral loopback listener, then open the official authorization URL."""
    try:
        server = _callback_server()
    except OSError:
        raise ChatGPTAuthError("error", "Não foi possível abrir o retorno local do ChatGPT.", 503) from None
    try:
        with _vault() as vault:
            state = vault.load()
            if state.get("attempt", {}).get("expires_at", 0) > time():
                server.server_close()
                return _public_status(state)
            record = state.get("accounts", {}).get(account_id)
            if account_id is not None and record is None:
                raise ChatGPTAuthError("error", "A conta salva do ChatGPT não foi encontrada.", 404)
            attempt = _Attempt(
                identifier=str(uuid4()),
                redirect_uri=f"http://127.0.0.1:{server.server_port}{_CALLBACK}",
                client_id=record["client_id"] if record else state.get("retry_client_id", _REGISTER),
                account_id=account_id,
                state=secrets.token_urlsafe(32),
                nonce=secrets.token_urlsafe(32),
                verifier=secrets.token_urlsafe(48),
                deadline=monotonic() + _SIGN_IN_TIMEOUT,
            )
            host_id = state.setdefault("host_id", f"urn:uuid:{uuid4()}")
            query = {
                "client_id": attempt.client_id,
                "ext_agent_host_id": host_id,
                "response_type": "code",
                "redirect_uri": attempt.redirect_uri,
                "scope": _SCOPE,
                "resource": RESOURCE,
                "state": attempt.state,
                "nonce": attempt.nonce,
                "code_challenge_method": "S256",
                "code_challenge": base64.urlsafe_b64encode(
                    hashlib.sha256(attempt.verifier.encode("ascii")).digest()
                ).decode("ascii").rstrip("="),
            }
            if attempt.client_id == _REGISTER:
                query["agent_name_hint"] = "AutoApply"
            if record and record.get("needs_consent"):
                query["prompt"] = "consent"
            # No token goes into the browser URL. The saved client ID identifies the registration.
            state["attempt"] = {"id": attempt.identifier, "expires_at": time() + _SIGN_IN_TIMEOUT}
            state.pop("event", None)
            vault.save(state)
    except Exception:
        server.server_close()
        raise
    server.attempt = attempt
    cancelled = threading.Event()
    threading.Thread(target=_serve_callback, args=(server, attempt, cancelled), daemon=True).start()
    try:
        opened = webbrowser.open(f"{_AUTHORIZE_URL}?{urlencode(query)}", new=2)
    except (OSError, webbrowser.Error):
        opened = False
    if not opened:
        cancelled.set()
        error = ChatGPTAuthError("error", "Não foi possível abrir o navegador para entrar no ChatGPT.", 503)
        _fail_sign_in(attempt, error)
        raise error
    return _public_status(state)


def _exchange(form: dict) -> dict:
    try:
        response = requests.post(_TOKEN_URL, data=form, timeout=_HTTP_TIMEOUT, allow_redirects=False)
        body = response.json()
    except requests.RequestException:
        raise _unavailable() from None
    except ValueError:
        raise _unavailable() from None
    if not isinstance(body, dict):
        raise _unavailable()
    if response.status_code == 200:
        return body
    error = body.get("error")
    if isinstance(error, dict):
        error = error.get("code")
    oauth_code = error if isinstance(error, str) else ""
    _logger.warning("ChatGPT token request rejected (HTTP %s)", response.status_code)
    if oauth_code in _REFRESH_ERRORS:
        raise _TokenError(oauth_code, _expired())
    if oauth_code == "access_denied":
        raise _TokenError(oauth_code, _denied())
    if oauth_code == "subscription_sharing_user_not_eligible":
        raise _TokenError(oauth_code, _ineligible())
    if oauth_code == "invalid_client":
        raise _TokenError(oauth_code, ChatGPTAuthError(
            "error", "O registro deste AutoApply foi recusado. Tente adicionar a conta novamente.", 400,
        ))
    raise _unavailable()


def _identity(token: str, client_id: str, nonce: str) -> dict:
    if not isinstance(token, str) or not token or len(token) > 32768:
        raise _verification_failed()
    try:
        kid = jwt.get_unverified_header(token).get("kid")
        if not isinstance(kid, str) or not kid:
            raise _verification_failed()
        response = requests.get(_JWKS_URL, timeout=_HTTP_TIMEOUT, allow_redirects=False)
        if response.status_code != 200:
            raise _unavailable()
        keys = jwt.PyJWKSet.from_dict(response.json()).keys
        key = next((key for key in keys if key.key_id == kid and key.public_key_use in (None, "sig")), None)
        if key is None:
            raise _verification_failed()
        identity = jwt.decode(
            token, key.key, algorithms=["RS256"], audience=client_id, issuer=ISSUER,
            options={"require": ["iss", "aud", "exp", "sub", "nonce"]},
        )
    except (jwt.PyJWTError, requests.RequestException, TypeError, ValueError, AttributeError) as exc:
        _logger.warning("ChatGPT identity verification failed (%s)", type(exc).__name__)
        raise _verification_failed() from None
    returned_nonce = identity.get("nonce")
    if (
        not identity.get("sub") or not isinstance(returned_nonce, str) or not returned_nonce.isascii()
        or not hmac.compare_digest(nonce, returned_nonce)
        or ("azp" in identity and identity["azp"] != client_id)
        or (isinstance(identity["aud"], list) and len(identity["aud"]) != 1 and identity.get("azp") != client_id)
    ):
        raise _verification_failed()
    return identity


def _optional_timestamp(value) -> float:
    if value is None:
        return 0
    try:
        return float(value)
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(value).timestamp()
        except (TypeError, ValueError, OverflowError):
            return 0


def _tokens(body: dict, previous: dict | None = None) -> dict:
    previous = previous or {}
    scopes = body.get("scope")
    if scopes is None:
        scopes = previous.get("scopes", [])
    elif isinstance(scopes, str):
        scopes = scopes.split()
    else:
        raise _unavailable()
    access = body.get("access_token")
    refresh = body.get("refresh_token")
    lifetime = body.get("expires_in")
    token_type = body.get("token_type")
    if (
        not isinstance(access, str) or not access or not isinstance(token_type, str)
        or token_type.lower() != "bearer" or type(lifetime) is not int or lifetime <= 0
        or (refresh is not None and (not isinstance(refresh, str) or not refresh))
        or (previous.get("refresh_token") and not refresh)
    ):
        raise _unavailable()
    return {
        "access_token": access, "refresh_token": refresh, "expires_at": time() + lifetime,
        "scopes": scopes, "earliest_refresh_at": _optional_timestamp(body.get("earliest_refresh_at")),
        "previous_access_hash": _fingerprint(previous["access_token"]) if previous else None,
    }


def _issued_client_id(attempt: _Attempt, values: dict) -> str:
    returned = values.get("client_id")
    if attempt.client_id == _REGISTER:
        if not isinstance(returned, str) or not returned or returned == _REGISTER or len(returned) > 512:
            raise _verification_failed()
        return returned
    if returned is not None and returned != attempt.client_id:
        raise _verification_failed()
    return attempt.client_id


def _fail_sign_in(attempt: _Attempt, error: ChatGPTAuthError, retry_client_id: str | None = None) -> None:
    try:
        with _vault() as vault:
            state = vault.load()
            if state.get("attempt", {}).get("id") != attempt.identifier:
                return
            state.pop("attempt", None)
            _set_event(state, error)
            if retry_client_id is not None:
                state["retry_client_id"] = retry_client_id
            vault.save(state)
    except ChatGPTAuthError:
        pass


def _finish_sign_in(attempt: _Attempt, values: dict) -> None:
    client_id = None
    issued_refresh = None
    step = "callback"
    try:
        if "error" in values:
            if values["error"] == "access_denied":
                raise _denied()
            if values["error"] == "subscription_sharing_user_not_eligible":
                raise _ineligible()
            raise _verification_failed()
        client_id = _issued_client_id(attempt, values)
        code = values.get("code")
        if not code:
            raise _verification_failed()
        # Check cancellation before exchanging the code, then recheck before committing.
        with _vault() as vault:
            if vault.load().get("attempt", {}).get("id") != attempt.identifier:
                return
        step = "token exchange"
        body = _exchange({
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": attempt.verifier,
            "redirect_uri": attempt.redirect_uri,
            "resource": RESOURCE,
        })
        issued_refresh = body.get("refresh_token")
        id_token = body.get("id_token")
        step = "identity verification"
        identity = _identity(id_token, client_id, attempt.nonce)
        step = "token response validation"
        tokens = _tokens(body)
        step = "session storage"
        with _vault() as vault:
            state = vault.load()
            current_attempt = state.get("attempt", {})
            if current_attempt.get("id") != attempt.identifier:
                return
            accounts = state.setdefault("accounts", {})
            identifier = attempt.account_id
            registered_ids = [key for key, item in accounts.items() if item["client_id"] == client_id]
            if registered_ids and identifier is None:
                identifier = registered_ids[0]
            if identifier and accounts[identifier]["subject"] != identity["sub"]:
                raise _verification_failed()
            if identifier is None:
                identifier = str(uuid4())
            email = identity.get("email")
            needs_consent = not _permitted(tokens["scopes"])
            accounts[identifier] = {
                "client_id": client_id, "subject": identity["sub"], "email": email if isinstance(email, str) else "",
                "tokens": {**tokens, "id_token": id_token}, "needs_consent": needs_consent,
            }
            state["active_account"] = identifier
            for key in ("attempt", "event", "retry_client_id"):
                state.pop(key, None)
            vault.save(state)
        issued_refresh = None
    except _TokenError as exc:
        _logger.warning("ChatGPT sign-in ended at %s (%s)", step, exc.code)
        retry_id = client_id if exc.oauth_code == "invalid_grant" and attempt.account_id is None else None
        _fail_sign_in(attempt, exc, retry_client_id=retry_id)
    except ChatGPTAuthError as exc:
        _logger.warning("ChatGPT sign-in ended at %s (%s)", step, exc.code)
        _fail_sign_in(attempt, exc)
    finally:
        if client_id and isinstance(issued_refresh, str) and issued_refresh:
            _revoke(client_id, issued_refresh)


def _clear_expired(vault, state: dict, record: dict) -> None:
    record.pop("tokens", None)
    _set_event(state, _expired())
    vault.save(state)


def cancel_sign_in() -> dict:
    """Discard the pending attempt without disconnecting the active account."""
    with _vault() as vault:
        state = vault.load()
        if state.pop("attempt", None):
            vault.save(state)
            return {**_public_status(state), "message": "Tentativa cancelada. Você pode entrar novamente."}
        return _public_status(state)


def access_token(force_refresh_for: str | None = None) -> str:
    """Return the active authorized token and serialize any refresh with other app processes."""
    with _vault() as vault:
        state = vault.load()
        record = _record(state)
        if record.get("needs_consent"):
            raise _denied()
        tokens = record.get("tokens")
        if not tokens:
            if not record:
                raise ChatGPTAuthError("signed_out", "Entre com o ChatGPT nas Configurações.", 401)
            raise _expired()
        if not _permitted(tokens["scopes"]):
            raise _denied()
        access = tokens["access_token"]
        if force_refresh_for is not None and force_refresh_for != access:
            # Another request may already have rotated this session; never retry with a different account.
            if tokens.get("previous_access_hash") == _fingerprint(force_refresh_for) and tokens["expires_at"] > time():
                return access
            raise _expired()
        now = time()
        earliest = tokens["earliest_refresh_at"]
        if force_refresh_for is None and tokens["expires_at"] > now and (
            tokens["expires_at"] - now > _REFRESH_MARGIN or not tokens["refresh_token"] or earliest > now
        ):
            return access
        if not tokens["refresh_token"]:
            _clear_expired(vault, state, record)
            raise _expired()
        if earliest > now:
            raise ChatGPTAuthError(
                "expired", "A sessão não pôde ser renovada neste momento. Entre novamente no ChatGPT.", 401,
            )
        try:
            body = _exchange({
                "grant_type": "refresh_token",
                "client_id": record["client_id"],
                "refresh_token": tokens["refresh_token"],
                "resource": RESOURCE,
            })
        except _TokenError as exc:
            if exc.oauth_code in _REFRESH_ERRORS:
                _clear_expired(vault, state, record)
            raise
        updated = _tokens(body, previous=tokens)
        record["tokens"] = {**updated, "id_token": tokens["id_token"]}
        record["needs_consent"] = not _permitted(updated["scopes"])
        state.pop("event", None)
        vault.save(state)
        if record["needs_consent"]:
            raise _denied()
        return updated["access_token"]


def _revoke(client_id: str, token: str) -> bool:
    try:
        discovery = requests.get(_DISCOVERY_URL, timeout=_HTTP_TIMEOUT, allow_redirects=False)
        if discovery.status_code != 200:
            return False
        configuration = discovery.json()
        endpoint = configuration.get("revocation_endpoint")
        if configuration.get("issuer") != ISSUER or not isinstance(endpoint, str):
            return False
        url = urlsplit(endpoint)
        if url.scheme != "https" or url.netloc != "auth.openai.com" or not url.path or url.query or url.fragment:
            return False
    except (requests.RequestException, AttributeError, ValueError):
        return False
    form = {"token": token, "token_type_hint": "refresh_token", "client_id": client_id}
    for attempt in range(2):
        if attempt:
            sleep(0.25)
        try:
            response = requests.post(endpoint, data=form, timeout=_HTTP_TIMEOUT, allow_redirects=False)
        except requests.RequestException:
            continue
        if response.status_code < 500:
            return response.status_code == 200
    return False


def sign_out() -> dict:
    with _vault() as vault:
        state = vault.load()
        record = _record(state)
        if not state:
            return _public_status(state)
        refresh = record.get("tokens", {}).get("refresh_token")
        revoked = not refresh or _revoke(record["client_id"], refresh)
        record.pop("tokens", None)
        for key in ("active_account", "attempt", "event", "retry_client_id"):
            state.pop(key, None)
        vault.save(state)
        result = _public_status(state)
        result["message"] = (
            "Sessão do ChatGPT encerrada."
            if revoked
            else "Sessão encerrada neste computador. Para confirmar a revogação, desconecte o AutoApply nas configurações do ChatGPT."
        )
        return result
