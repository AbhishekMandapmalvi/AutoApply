"""Simulate the OAuth provider while running the real loopback and vault code."""

import hashlib
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep, time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa

from core import chatgpt_auth as auth
from core import chatgpt_vault

SCOPES = "openid offline_access chatgpt.tokens.use.direct resource.invoke"


@pytest.fixture
def vault(monkeypatch, tmp_path):
    credentials = {}
    monkeypatch.setattr(chatgpt_vault, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(chatgpt_vault, "system_keyring", lambda: SimpleNamespace(
        get_password=lambda service, key: credentials.get((service, key)),
        set_password=lambda service, key, value: credentials.update({(service, key): value}),
    ))
    return chatgpt_vault.CredentialVault(tmp_path)


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(auth, "_SIGN_IN_TIMEOUT", 2)
    urls, grants, revoked = [], [], []
    subject = ["fake-subject"]
    granted_scope = [SCOPES]

    def exchange(form):
        grants.append(form)
        return {
            "token_type": "Bearer", "access_token": "test-access", "refresh_token": "test-refresh",
            "id_token": "test-identity", "expires_in": 3600, "scope": granted_scope[0],
        }

    monkeypatch.setattr(auth.webbrowser, "open", lambda url, **_: urls.append(url) or True)
    monkeypatch.setattr(auth, "_exchange", exchange)
    monkeypatch.setattr(auth, "_identity", lambda *args: {
        "sub": subject[0], "email": "test@example.com",
    })
    monkeypatch.setattr(auth, "_revoke", lambda *args: revoked.append(args) or True)
    return SimpleNamespace(
        urls=urls, grants=grants, revoked=revoked, subject=subject, granted_scope=granted_scope,
    )


def _query(provider) -> dict:
    return {key: values[0] for key, values in parse_qs(urlsplit(provider.urls[-1]).query).items()}


def _callback(query, **fields):
    with requests.Session() as session:
        session.trust_env = False
        return session.get(f"{query['redirect_uri']}?{urlencode(fields)}", timeout=3)


def _await_result():
    deadline = monotonic() + 3
    while monotonic() < deadline:
        result = auth.status()
        if result["status"] != "pending":
            return result
        sleep(0.025)
    pytest.fail("OAuth callback did not finish")


def _connect(provider, client_id="issued-client-1"):
    assert auth.start_sign_in()["status"] == "pending"
    query = _query(provider)
    assert _callback(query, code="fake-code", state=query["state"], client_id=client_id).status_code == 200
    return _await_result(), query


def test_loopback_pkce_and_protected_storage(vault, provider, capfd):
    assert auth.status()["status"] == "signed_out"
    assert auth.start_sign_in()["status"] == "pending"
    query = _query(provider)
    assert query["client_id"] == "dynamic_agent_client"
    assert query["agent_name_hint"] == "AutoApply"
    assert query["resource"] == auth.RESOURCE
    assert query["redirect_uri"].startswith("http://127.0.0.1:")
    assert query["redirect_uri"].endswith("/auth/callback")
    assert query["state"] != query["nonce"]
    assert query["code_challenge_method"] == "S256"
    assert _callback(query, code="wrong-state-code", state="bad", client_id="issued").status_code == 400
    assert provider.grants == []

    callback = _callback(query, code="valid-code", state=query["state"], client_id="issued")
    assert callback.status_code == 200
    assert callback.headers["Cache-Control"] == "no-store"
    assert "valid-code" not in callback.text
    status = _await_result()
    assert status["available"] is True
    assert status["status"] == "connected"
    assert len(status["accounts"]) == 1
    form = provider.grants[0]
    assert form["client_id"] == "issued"
    assert form["redirect_uri"] == query["redirect_uri"]
    challenge = urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
    assert query["code_challenge"] == challenge
    assert auth.access_token() == "test-access"
    for value in ("test-access", "test-refresh", "test-identity", "test@example.com"):
        assert value.encode() not in vault.path.read_bytes()
        if value != "test@example.com":
            assert value not in repr(status)
    assert "valid-code" not in capfd.readouterr().err


def test_cancelling_a_retry_preserves_the_active_account(vault, provider):
    first, _ = _connect(provider)
    assert auth.start_sign_in(first["account_id"])["status"] == "pending"
    cancelled = _query(provider)
    status = auth.cancel_sign_in()
    assert status["status"] == "connected"
    assert status["account_id"] == first["account_id"]
    assert auth.access_token() == "test-access"
    auth.start_sign_in(first["account_id"])
    retry = _query(provider)
    assert retry["state"] != cancelled["state"]
    _callback(cancelled, code="stale-code", state=cancelled["state"])
    assert provider.grants[0]["code"] == "fake-code"
    assert auth.status()["status"] == "pending"
    _callback(retry, code="fresh-code", state=retry["state"])
    assert _await_result()["status"] == "connected"
    assert [form["code"] for form in provider.grants] == ["fake-code", "fresh-code"]


def test_sign_out_retains_registration_and_requests_consent_if_needed(vault, provider):
    provider.granted_scope[0] = "openid profile"
    first, query = _connect(provider)
    assert first["status"] == "denied"
    assert first["available"] is False
    with pytest.raises(auth.ChatGPTAuthError, match="autorizado"):
        auth.access_token()

    assert auth.sign_out()["status"] == "signed_out"
    assert provider.revoked == [("issued-client-1", "test-refresh")]
    assert "tokens" not in vault.load()["accounts"][first["account_id"]]
    assert auth.start_sign_in(first["account_id"])["status"] == "pending"
    retry = _query(provider)
    assert retry["client_id"] == "issued-client-1"
    assert retry["ext_agent_host_id"] == query["ext_agent_host_id"]
    assert retry["prompt"] == "consent"
    assert retry["state"] != query["state"]
    assert retry["nonce"] != query["nonce"]
    assert "id_token_hint" not in retry
    provider.granted_scope[0] = SCOPES
    assert _callback(retry, state=retry["state"], code="retry").status_code == 200
    assert _await_result()["status"] == "connected"
    assert auth.status()["account_id"] == first["account_id"]


def test_rejects_swapped_client_or_wrong_identity(vault, provider):
    first, _ = _connect(provider)
    auth.start_sign_in(first["account_id"])
    query = _query(provider)
    _callback(query, code="fake-code", state=query["state"], client_id="swapped")
    assert _await_result()["status"] == "error"
    assert len(provider.grants) == 1
    assert auth.access_token() == "test-access"

    auth.start_sign_in(first["account_id"])
    query = _query(provider)
    provider.subject[0] = "not-the-same-subject"
    _callback(query, code="fake-code", state=query["state"])
    assert _await_result()["status"] == "error"
    assert len(provider.grants) == 2
    assert vault.load()["accounts"][first["account_id"]]["subject"] == "fake-subject"


def test_access_denied_has_no_token_exchange(vault, provider):
    auth.start_sign_in()
    query = _query(provider)
    _callback(query, state=query["state"], error="access_denied")
    assert _await_result()["status"] == "denied"
    assert provider.grants == []


def test_separates_registrations_with_same_email(vault, provider):
    first, _ = _connect(provider)
    second, _ = _connect(provider, "issued-client-2")
    assert first["account_id"] != second["account_id"]
    accounts = vault.load()["accounts"]
    assert len(accounts) == 2
    assert accounts[first["account_id"]]["client_id"] == "issued-client-1"
    assert accounts[second["account_id"]]["client_id"] == "issued-client-2"
    assert second["accounts"][0]["label"] != second["accounts"][1]["label"]


def test_retries_expired_code_with_same_issued_client(vault, provider, monkeypatch):
    exchange = auth._exchange

    def fail(form):
        raise auth._TokenError("invalid_grant", auth._expired())

    monkeypatch.setattr(auth, "_exchange", fail)
    first, _ = _connect(provider)
    assert first["status"] == "expired"
    monkeypatch.setattr(auth, "_exchange", exchange)
    auth.start_sign_in()
    query = _query(provider)
    assert query["client_id"] == "issued-client-1"
    assert "agent_name_hint" not in query
    assert _callback(query, state=query["state"], code="retry").status_code == 200
    assert _await_result()["status"] == "connected"


def test_refresh_rotates_once_and_revokes_latest_token(vault, provider, monkeypatch):
    _connect(provider)
    monkeypatch.setattr(auth, "_exchange", lambda form: provider.grants.append(form) or {
        "access_token": "new-access", "refresh_token": "new-refresh", "token_type": "Bearer",
        "expires_in": 3600,
    })
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(auth.access_token, ["test-access", "test-access"]))
    assert results == ["new-access", "new-access"]
    assert provider.grants[1:] == [{
        "grant_type": "refresh_token", "client_id": "issued-client-1",
        "refresh_token": "test-refresh", "resource": auth.RESOURCE,
    }]
    assert auth.access_token() == "new-access"
    auth.sign_out()
    assert provider.revoked[-1] == ("issued-client-1", "new-refresh")
    with pytest.raises(auth.ChatGPTAuthError) as exc:
        auth.access_token()
    assert exc.value.code == "signed_out"


def test_terminal_refresh_clears_tokens_but_transient_failure_does_not(vault, provider, monkeypatch):
    connected, _ = _connect(provider)

    def unavailable(form):
        raise auth._unavailable()

    monkeypatch.setattr(auth, "_exchange", unavailable)
    with pytest.raises(auth.ChatGPTAuthError) as exc:
        auth.access_token(force_refresh_for="test-access")
    assert exc.value.status_code == 503
    assert auth.access_token() == "test-access"

    def invalid_refresh(form):
        raise auth._TokenError("refresh_token_expired", auth._expired())

    monkeypatch.setattr(auth, "_exchange", invalid_refresh)
    with pytest.raises(auth.ChatGPTAuthError) as exc:
        auth.access_token(force_refresh_for="test-access")
    assert exc.value.code == "expired"
    assert auth.status()["status"] == "expired"
    assert "tokens" not in vault.load()["accounts"][connected["account_id"]]


def test_cannot_sign_in_when_system_vault_is_unavailable(vault, monkeypatch, provider):
    def unavailable():
        raise chatgpt_vault.VaultUnavailable("O cofre de credenciais está indisponível.")

    monkeypatch.setattr(chatgpt_vault, "system_keyring", unavailable)
    assert auth.status()["status"] == "vault_unavailable"
    with pytest.raises(auth.ChatGPTAuthError, match="cofre de credenciais") as error:
        auth.start_sign_in()
    assert error.value.code == "vault_unavailable"
    assert error.value.status_code == 503
    assert not provider.urls
    assert not vault.path.exists()


def test_linux_selects_native_secret_service_only_when_unlocked(monkeypatch):
    secretstorage = pytest.importorskip("secretstorage")
    from keyring.backends.SecretService import Keyring

    collection = SimpleNamespace(is_locked=lambda: False)
    monkeypatch.setattr(chatgpt_vault, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(secretstorage, "dbus_init", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(secretstorage, "Collection", lambda connection: collection)
    assert isinstance(chatgpt_vault.system_keyring(), Keyring)

    collection.is_locked = lambda: True
    with pytest.raises(chatgpt_vault.VaultUnavailable, match="desbloqueie"):
        chatgpt_vault.system_keyring()


def test_id_token_requires_signature_issuer_audience_expiry_and_nonce(monkeypatch):
    signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    identity = {
        "sub": "fake-subject", "iss": auth.ISSUER, "aud": "issued-client-1",
        "exp": int(time()) + 60, "nonce": "a-nonce",
    }
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(signer.public_key(), as_dict=True)
    monkeypatch.setattr(auth.requests, "get", lambda *args, **kwargs: SimpleNamespace(
        status_code=200, json=lambda: {"keys": [{**jwk, "kid": "local-test-key", "use": "sig"}]},
    ))

    def sign(claims, key=signer):
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "local-test-key"})

    assert auth._identity(sign(identity), "issued-client-1", "a-nonce")["sub"] == identity["sub"]
    for wrong in (
        {"iss": "https://example.com"}, {"aud": "wrong-client"}, {"exp": 1}, {"nonce": "different"},
    ):
        with pytest.raises(auth.ChatGPTAuthError):
            auth._identity(sign({**identity, **wrong}), "issued-client-1", "a-nonce")
    other_signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(auth.ChatGPTAuthError):
        auth._identity(sign(identity, other_signer), "issued-client-1", "a-nonce")
