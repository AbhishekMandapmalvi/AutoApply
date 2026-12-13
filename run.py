from __future__ import annotations

import argparse
import json as _json
import logging
import os
import socket
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Timer


class JsonFormatter(logging.Formatter):
    """Structured JSON log formatter for machine-readable log output.

    Produces one JSON object per line with fields:
    timestamp, level, logger, message, and any extra fields from the LogRecord.
    """

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S")
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[1] is not None:
            entry["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            entry["stack_info"] = record.stack_info
        return _json.dumps(entry, default=str)


def _configure_logging(data_dir: Path) -> None:
    """Set up application-wide logging with console + rotating file output.

    Set AUTOAPPLY_LOG_FORMAT=json for structured JSON output (D-7).
    Set AUTOAPPLY_DEBUG=1 for DEBUG level.
    """
    level = logging.DEBUG if os.environ.get("AUTOAPPLY_DEBUG") else logging.INFO
    use_json = os.environ.get("AUTOAPPLY_LOG_FORMAT", "").lower() == "json"

    if use_json:
        formatter: logging.Formatter = JsonFormatter()
    else:
        fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        datefmt = "%Y-%m-%d %H:%M:%S"
        formatter = logging.Formatter(fmt, datefmt=datefmt)

    root = logging.getLogger()
    root.setLevel(level)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    log_path = data_dir / "backend.log"
    file_handler = RotatingFileHandler(
        str(log_path), maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)


def _find_free_port(start: int = 5000, end: int = 5010) -> int:
    """Try binding to ports in range [start, end]. Return first available."""
    for port in range(start, end + 1):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return port
        except OSError:
            continue
    raise RuntimeError(
        f"All ports {start}-{end} are in use. "
        f"Set AUTOAPPLY_PORT to a free port or close other applications."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="AutoApply — assistente local de candidaturas")
    parser.add_argument("--no-browser", action="store_true", help="Inicia sem abrir o navegador")
    args = parser.parse_args()

    env_port = os.environ.get("AUTOAPPLY_PORT")
    port = int(env_port) if env_port else _find_free_port()

    from config.settings import get_data_dir

    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    _configure_logging(data_dir)

    from app import app

    url = f"http://127.0.0.1:{port}"
    print(f"AutoApply disponível em {url}", flush=True)
    if not args.no_browser:
        opener = Timer(0.8, webbrowser.open, args=(url,))
        opener.daemon = True
        opener.start()
    app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
