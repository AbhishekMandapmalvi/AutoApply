"""Local connector preferences and OS-vault credentials."""

import hashlib
import json
import os
import re
import tempfile
import threading

from config.settings import get_data_dir
from core.chatgpt_vault import VaultUnavailable, system_keyring

LABELS = {
    "jsearch": "JSearch",
    "serpapi": "SerpApi Google Jobs",
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "smartrecruiters": "SmartRecruiters",
    "workable": "Workable",
    "web": "Busca na web pela IA",
}
KEYED = ("jsearch", "serpapi")
EXTRA_BOARDS = ("ashby", "smartrecruiters", "workable")
_lock = threading.Lock()


def load_sources():
    path = get_data_dir() / "job-sources.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {
        "enabled": {source: saved.get("enabled", {}).get(source, True) for source in LABELS},
        "boards": {source: saved.get("boards", {}).get(source, []) for source in EXTRA_BOARDS},
    }


def update_sources(data):
    if not isinstance(data, dict) or set(data) - {"enabled", "boards"}:
        raise ValueError("Configuração de fontes inválida.")
    enabled, boards = data.get("enabled", {}), data.get("boards", {})
    if not isinstance(enabled, dict) or any(
        source not in LABELS or type(active) is not bool for source, active in enabled.items()
    ):
        raise ValueError("Escolha quais fontes deseja ativar.")
    if not isinstance(boards, dict) or any(
        source not in EXTRA_BOARDS or not isinstance(ids, list) or len(ids) > 12
        or any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value) for value in ids)
        for source, ids in boards.items()
    ):
        raise ValueError("Informe até 12 identificadores de empresa válidos por fonte.")
    with _lock:
        settings = load_sources()
        settings["enabled"].update(enabled)
        settings["boards"].update({source: list(dict.fromkeys(ids)) for source, ids in boards.items()})
        path = get_data_dir() / "job-sources.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".job-sources-", delete=False
        ) as temporary:
            temporary_path = temporary.name
            try:
                json.dump(settings, temporary)
                temporary.close()
                os.replace(temporary_path, path)
            finally:
                if os.path.exists(temporary_path):
                    os.unlink(temporary_path)
    return settings


def _key_target(source):
    if source not in KEYED:
        raise ValueError("Esta fonte não usa chave.")
    profile = hashlib.sha256(os.path.normcase(str(get_data_dir().resolve())).encode()).hexdigest()
    return f"AutoApply {LABELS[source]} ({profile})", "AutoApply"


def get_key(source):
    target = _key_target(source)
    try:
        return system_keyring().get_password(*target) or ""
    except Exception:
        return ""


def set_key(source, key):
    target = _key_target(source)
    if not isinstance(key, str) or not re.fullmatch(r"[\x21-\x7e]{8,512}", key):
        raise ValueError("Informe uma chave válida.")
    try:
        system_keyring().set_password(*target, key)
    except VaultUnavailable as error:
        raise ValueError(str(error)) from None
    except Exception:
        raise ValueError("Não foi possível gravar no cofre de credenciais do sistema.") from None


def delete_key(source):
    target = _key_target(source)
    try:
        vault = system_keyring()
        if vault.get_password(*target):
            vault.delete_password(*target)
    except VaultUnavailable as error:
        raise ValueError(str(error)) from None
    except Exception:
        raise ValueError("Não foi possível acessar o cofre de credenciais do sistema.") from None
