"""Static check: the request guard is the only way out to the network (#169).

It reads the source of the packages below and fails on any import or call that
could send a request without going through ``core/request_guard.py``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("answers", "applyflow", "core", "db", "monitor", "routes")

CLIENTS = (
    "aiohttp", "anthropic", "ftplib", "google", "http.client", "httplib2", "httpx",
    "openai", "pycurl", "requests", "simple_websocket", "smtplib", "socket",
    "socketio", "telnetlib", "urllib.request", "urllib3", "websocket", "websockets",
)
# Calls that send requests without importing one of the modules above.
CALLS = ("urlopen", "urlretrieve", ".request.get(", ".request.post(", ".request.fetch(",
         "new_context(", "route.fetch(", "os.system(", "os.popen(")

# file -> what it may use. Adding a line here needs a review.
ALLOWED = {
    "core/request_guard.py": {"http.client", "socket"},   # the guard itself
    "core/ai_engine.py": {"requests"},                    # frozen model-provider code
    "monitor/resolver.py": {"socket"},                    # inet_aton only, see below
}


def _sources() -> list[Path]:
    return sorted(path for name in PACKAGES for path in (ROOT / name).rglob("*.py"))


def _is_client(module: str) -> str | None:
    return next((c for c in CLIENTS if module == c or module.startswith(c + ".")), None)


def _clients_used(tree: ast.AST) -> set[str]:
    found = set()
    for node in ast.walk(tree):
        modules: list[str] = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
        elif (isinstance(node, ast.Call) and node.args
              and isinstance(node.args[0], ast.Constant)
              and isinstance(node.args[0].value, str)
              and ast.unparse(node.func).endswith(("__import__", "import_module"))):
            modules = [node.args[0].value]
        found.update(client for module in modules if (client := _is_client(module)))
    return found


@pytest.mark.parametrize("path", _sources(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_http_client_outside_the_guard(path):
    name = path.relative_to(ROOT).as_posix()
    source = path.read_text(encoding="utf-8")

    assert _clients_used(ast.parse(source)) <= ALLOWED.get(name, set())
    if name != "core/request_guard.py":
        assert [call for call in CALLS if call in source] == []


def test_the_resolver_uses_no_socket_connection():
    tree = ast.parse((ROOT / "monitor" / "resolver.py").read_text(encoding="utf-8"))
    used = {node.attr for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id == "socket"}
    assert used == {"inet_aton"}


def test_the_check_notices_a_client():
    for source in ("import requests", "from urllib import request",
                   "from http.client import HTTPSConnection",
                   "importlib.import_module('httpx')"):
        assert _clients_used(ast.parse(source)), source
    assert not _clients_used(ast.parse("from urllib.parse import urlsplit"))


@pytest.mark.parametrize("path", _sources(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_nothing_hides_the_automated_browser(path):
    source = path.read_text(encoding="utf-8").casefold()
    for marker in ("automationcontrolled", "navigator.webdriver", "add_init_script",
                   "ignore_default_args", "playwright_stealth", "user_agent="):
        assert marker not in source
