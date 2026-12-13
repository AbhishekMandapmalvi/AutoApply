"""Encrypt ChatGPT session records using a key held by Windows Credential Manager."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from config.settings import get_data_dir

_SERVICE = "AutoApply ChatGPT session"
_LOCAL_LOCK = threading.RLock()


class VaultError(RuntimeError):
    pass


def _windows_keyring():
    # A generic keyring backend can be overridden with an insecure plaintext backend.
    from keyring.backends.Windows import WinVaultKeyring

    return WinVaultKeyring()


class CredentialVault:
    """Read and write a single atomically replaced encrypted credential record."""

    def __init__(self, directory: Path):
        self.path = directory / ".chatgpt-session.enc"
        profile_id = hashlib.sha256(
            os.path.normcase(str(directory.resolve())).encode("utf-8")
        ).hexdigest()
        # Separate native targets avoid Windows keyring multi-username migration races.
        self.service = f"{_SERVICE} ({profile_id})"
        self.account = "AutoApply"

    def _cipher(self, *, create: bool = False) -> Fernet:
        try:
            vault = _windows_keyring()
            key = vault.get_password(self.service, self.account)
            if key is None and create and not self.path.exists():
                key = Fernet.generate_key().decode("ascii")
                vault.set_password(self.service, self.account, key)
            return Fernet(key.encode("ascii"))
        except Exception:
            raise VaultError("Não foi possível acessar o cofre de credenciais do Windows.") from None

    def load(self) -> dict:
        try:
            encrypted = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        try:
            record = json.loads(self._cipher().decrypt(encrypted))
        except (InvalidToken, ValueError):
            raise VaultError("Não foi possível abrir a sessão protegida do ChatGPT.") from None
        if not isinstance(record, dict):
            raise VaultError("Não foi possível abrir a sessão protegida do ChatGPT.")
        return record

    def save(self, record: dict) -> None:
        body = self._cipher(create=True).encrypt(json.dumps(record).encode("utf-8"))
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, prefix=".chatgpt-session-", delete=False,
        ) as file:
            temporary = Path(file.name)
            try:
                file.write(body)
                file.flush()
                os.fsync(file.fileno())
                file.close()
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)


@contextmanager
def locked_vault():
    """Serialize credential updates across all app processes using the same data directory."""
    directory = get_data_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with _LOCAL_LOCK, (directory / ".chatgpt-session.lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt

                # Lock one byte at a fixed offset, even in an empty file.
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            # Closing the descriptor releases the OS lock.
            yield CredentialVault(directory)
    except OSError:
        raise VaultError("Não foi possível acessar o armazenamento do ChatGPT.") from None
