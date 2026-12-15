"""Encrypt ChatGPT session records using a key held by the OS credential store."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
from contextlib import closing, contextmanager
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from config.settings import get_data_dir

_SERVICE = "AutoApply ChatGPT session"
_LOCAL_LOCK = threading.RLock()


class VaultError(RuntimeError):
    pass


class VaultUnavailable(VaultError):
    pass


def system_keyring():
    """Select a native backend without consulting the user-configured keyring."""
    if sys.platform == "win32":
        try:
            from keyring.backends.Windows import WinVaultKeyring

            return WinVaultKeyring()
        except (ImportError, OSError, RuntimeError):
            raise VaultUnavailable(
                "Não foi possível acessar o Gerenciador de Credenciais do Windows."
            ) from None
    if sys.platform.startswith("linux"):
        try:
            import secretstorage
            from keyring.backends.SecretService import Keyring

            # Unlike get_default_collection(), this never creates a new collection.
            with closing(secretstorage.dbus_init()) as bus:
                if not secretstorage.Collection(bus).is_locked():
                    return Keyring()
        except Exception:
            pass
        raise VaultUnavailable(
            "O cofre de credenciais do Linux está indisponível. "
            "Configure ou desbloqueie o cofre padrão do sistema (Secret Service)."
        )
    raise VaultUnavailable("O cofre de credenciais é compatível com Windows e Linux com Secret Service.")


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
            vault = system_keyring()
            key = vault.get_password(self.service, self.account)
            if key is None and create and not self.path.exists():
                key = Fernet.generate_key().decode("ascii")
                vault.set_password(self.service, self.account, key)
            return Fernet(key.encode("ascii"))
        except VaultUnavailable:
            raise
        except Exception:
            raise VaultError("Não foi possível acessar o cofre de credenciais do sistema.") from None

    def load(self, *, check_storage: bool = False) -> dict:
        try:
            encrypted = self.path.read_bytes()
        except FileNotFoundError:
            if check_storage:
                system_keyring()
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
