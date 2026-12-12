"""Unit tests for TASK-011 Production Readiness Quick Wins.

Requirement traceability:
    NFR-QW1  SECRET_KEY + Keyring for API Keys
    NFR-QW2  No Silent Exception Suppression
    NFR-QW3  Structured Logging at Startup
    NFR-QW4  Thread-Safe Access to _bot_thread
    NFR-QW5  Temporary Files Must Be Cleaned Up
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from config.settings import (
    AppConfig,
    _credential_name,
    _save_config_raw,
    load_config,
    save_config,
)


def _minimal_config_data() -> dict:
    return {
        "profile": {
            "first_name": "Test",
            "last_name": "User",
            "email": "t@t.com",
            "phone": "555",
            "city": "X",
            "state": "Y",
            "bio": "Z",
        },
        "search_criteria": {
            "job_titles": ["Dev"],
            "locations": ["Remote"],
        },
        "bot": {},
    }


def _write_config(tmp_path: Path, data: dict | None = None) -> Path:
    """Write a config.json to tmp_path and return the path."""
    if data is None:
        data = _minimal_config_data()
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(data), encoding="utf-8")
    return config_path


class TestKeyringIntegration:
    """AC-QW1.2 through AC-QW1.4: Keyring storage, fallback, migration."""

    def test_save_config_stores_key_in_keyring(self, tmp_path, monkeypatch):
        """AC-QW1.2: When keyring is available, api_key is stored there."""
        monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
        monkeypatch.setattr("config.settings._keyring_available", True)

        mock_keyring = MagicMock()
        monkeypatch.setattr("config.settings.keyring", mock_keyring, raising=False)


        # Patch the import inside save_config
        monkeypatch.setitem(__import__("sys").modules, "keyring", mock_keyring)

        data = _minimal_config_data()
        data["llm"] = {"provider": "openai", "api_key": "sk-test-123", "model": ""}
        cfg = AppConfig(**data)

        save_config(cfg)

        # Verify keyring was called
        mock_keyring.set_password.assert_called_once_with(
            "autoapply", _credential_name(cfg.llm), "sk-test-123"
        )
        # Verify config.json has empty api_key
        saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        assert saved["llm"]["api_key"] == ""

    def test_load_config_retrieves_key_from_keyring(self, tmp_path, monkeypatch):
        """AC-QW1.2: When keyring has the key, load_config populates it."""
        monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
        monkeypatch.setattr("config.settings._keyring_available", True)

        mock_keyring = MagicMock()
        mock_keyring.get_password.return_value = "sk-from-keyring"
        monkeypatch.setitem(__import__("sys").modules, "keyring", mock_keyring)

        data = _minimal_config_data()
        data["llm"] = {"provider": "openai", "api_key": "", "model": ""}
        _write_config(tmp_path, data)

        cfg = load_config()
        assert cfg is not None
        assert cfg.llm.api_key == "sk-from-keyring"

    def test_keyring_never_falls_back_to_plaintext(self, tmp_path, monkeypatch):
        """Without a credential vault, require a session environment key."""
        monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
        monkeypatch.setattr("config.settings._keyring_available", False)

        data = _minimal_config_data()
        data["llm"] = {"provider": "openai", "api_key": "sk-plain", "model": ""}
        cfg = AppConfig(**data)

        with pytest.raises(ValueError, match="Keyring"):
            save_config(cfg)
        assert not (tmp_path / "config.json").exists()

    def test_migration_from_plaintext_to_keyring(self, tmp_path, monkeypatch):
        """AC-QW1.4: Existing plaintext key migrated to keyring on load."""
        monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)
        monkeypatch.setattr("config.settings._keyring_available", True)

        mock_keyring = MagicMock()
        mock_keyring.get_password.return_value = None  # No key in keyring yet
        monkeypatch.setitem(__import__("sys").modules, "keyring", mock_keyring)

        data = _minimal_config_data()
        data["llm"] = {"provider": "openai", "api_key": "sk-migrate-me", "model": ""}
        _write_config(tmp_path, data)

        cfg = load_config()

        # Key should be migrated to keyring
        mock_keyring.set_password.assert_called_once_with(
            "autoapply", _credential_name(cfg.llm), "sk-migrate-me"
        )
        # config.json should now have empty api_key
        saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        assert saved["llm"]["api_key"] == ""
        # In-memory config still has the key
        assert cfg.llm.api_key == "sk-migrate-me"


class TestSaveConfigRaw:
    """Tests for the _save_config_raw helper."""

    def test_save_omits_api_key(self, tmp_path, monkeypatch):
        monkeypatch.setattr("config.settings.get_data_dir", lambda: tmp_path)

        data = _minimal_config_data()
        data["llm"] = {"provider": "openai", "api_key": "secret", "model": ""}
        cfg = AppConfig(**data)

        _save_config_raw(cfg)

        saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        assert saved["llm"]["api_key"] == ""


class TestStructuredJsonLogging:
    """D-7: Structured JSON logging option via AUTOAPPLY_LOG_FORMAT=json."""

    def test_json_formatter_exists(self):
        """run.py defines JsonFormatter class.  # AC-D7.1"""
        content = Path("run.py").read_text(encoding="utf-8")
        assert "class JsonFormatter" in content

    def test_json_formatter_produces_valid_json(self):
        """JsonFormatter outputs parseable JSON with required fields.  # AC-D7.2"""
        from run import JsonFormatter

        formatter = JsonFormatter()
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname="test.py",
            lineno=42,
            msg="Hello %s",
            args=("world",),
            exc_info=None,
        )
        output = formatter.format(record)
        parsed = json.loads(output)
        assert parsed["level"] == "INFO"
        assert parsed["logger"] == "test.logger"
        assert parsed["message"] == "Hello world"
        assert "timestamp" in parsed

    def test_json_formatter_includes_exception(self):
        """JsonFormatter includes exception info when present.  # AC-D7.3"""
        from run import JsonFormatter

        formatter = JsonFormatter()
        try:
            raise ValueError("test error")
        except ValueError:
            import sys

            exc_info = sys.exc_info()

        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname="test.py",
            lineno=1,
            msg="fail",
            args=(),
            exc_info=exc_info,
        )
        output = formatter.format(record)
        parsed = json.loads(output)
        assert "exception" in parsed
        assert "ValueError" in parsed["exception"]
        assert "test error" in parsed["exception"]

    def test_json_format_env_var_activates_json(self, tmp_path, monkeypatch):
        """AUTOAPPLY_LOG_FORMAT=json activates JsonFormatter.  # AC-D7.4"""
        from run import JsonFormatter, _configure_logging

        monkeypatch.setenv("AUTOAPPLY_LOG_FORMAT", "json")
        root = logging.getLogger()
        original_handlers = root.handlers[:]
        try:
            _configure_logging(tmp_path)
            new_handlers = [h for h in root.handlers if h not in original_handlers]
            assert len(new_handlers) == 2  # console + file
            for h in new_handlers:
                assert isinstance(h.formatter, JsonFormatter)
        finally:
            for h in root.handlers[:]:
                if h not in original_handlers:
                    root.removeHandler(h)

    def test_plain_format_is_default(self, tmp_path, monkeypatch):
        """Without AUTOAPPLY_LOG_FORMAT, plain text formatter is used.  # AC-D7.5"""
        from run import JsonFormatter, _configure_logging

        monkeypatch.delenv("AUTOAPPLY_LOG_FORMAT", raising=False)
        root = logging.getLogger()
        original_handlers = root.handlers[:]
        try:
            _configure_logging(tmp_path)
            new_handlers = [h for h in root.handlers if h not in original_handlers]
            for h in new_handlers:
                assert not isinstance(h.formatter, JsonFormatter)
        finally:
            for h in root.handlers[:]:
                if h not in original_handlers:
                    root.removeHandler(h)
