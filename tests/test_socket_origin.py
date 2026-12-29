"""Socket.IO allowed-origin checks against a live server (TASK-032 M0.4).

The server runs in a child process through each real start path: ``run.py``
(headless) and ``shell.main`` (desktop GUI). The child gets a throwaway home
and a null keyring, so real user data is never touched.

The Flask-SocketIO test client is not used: it skips the origin check.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests
import simple_websocket
import socketio

REPO_ROOT = Path(__file__).resolve().parent.parent

START_PATHS = {
    "run.py": ["run.py", "--no-browser"],
    "shell": [
        "-c",
        "import os; from shell.main import _start_flask_thread; "
        "_start_flask_thread('127.0.0.1', int(os.environ['AUTOAPPLY_PORT'])).join()",
    ],
}


_TOKENS: dict[int, str] = {}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_until_healthy(proc: subprocess.Popen, port: int, log_path: Path) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            if requests.get(f"http://127.0.0.1:{port}/api/health", timeout=2).ok:
                return
        except requests.ConnectionError:
            time.sleep(0.2)
    pytest.fail(f"server did not start:\n{log_path.read_text(errors='replace')}")


@pytest.fixture(scope="module", params=list(START_PATHS))
def port(request, tmp_path_factory):
    """Start a live server through one start path and yield its port."""
    home = tmp_path_factory.mktemp("home")
    port = _free_port()
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
        "AUTOAPPLY_PORT": str(port),
    }
    env.pop("AUTOAPPLY_DEV", None)  # the token check is what a release runs
    log_path = home / "server.log"
    with log_path.open("w") as log:
        proc = subprocess.Popen(
            [sys.executable, *START_PATHS[request.param]],
            cwd=REPO_ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            _wait_until_healthy(proc, port, log_path)
            _TOKENS[port] = (home / ".autoapply" / ".api_token").read_text().strip()
            yield port
        finally:
            proc.kill()
            proc.wait(timeout=10)


def _connect_polling(port: int, origin: str | None, token: str | None = "valid") -> None:
    client = socketio.Client(reconnection=False)
    client.connect(
        f"http://127.0.0.1:{port}",
        headers={} if origin is None else {"Origin": origin},
        auth={"token": _TOKENS[port] if token == "valid" else token},
        transports=["polling"],
        wait_timeout=10,
    )
    client.disconnect()


@pytest.mark.parametrize("token", [None, "", "wrong"])
@pytest.mark.parametrize("origin", [None, "http://127.0.0.1:{port}"])
def test_no_status_without_the_token(port, origin, token):
    """A client that sends no Origin header passes the origin check."""
    with pytest.raises(socketio.exceptions.ConnectionError):
        _connect_polling(port, origin and origin.format(port=port), token)


def _connect_websocket(port: int, origin: str) -> str:
    """Open a websocket and return the first packet the server sends."""
    ws = simple_websocket.Client(
        f"ws://127.0.0.1:{port}/socket.io/?EIO=4&transport=websocket",
        headers={"Origin": origin},
        # The client overlooks a packet that came together with the handshake answer
        # until more data arrives. The answer to its own ping is such data.
        ping_interval=1,
    )
    packet = ws.receive(timeout=10)
    ws.close()
    return packet


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
class TestDashboardOriginAccepted:
    def test_polling_client_connects(self, port, host):
        _connect_polling(port, f"http://{host}:{port}")

    def test_websocket_opens(self, port, host):
        # Engine.IO "open" packet starts with 0
        assert _connect_websocket(port, f"http://{host}:{port}").startswith("0")


@pytest.mark.parametrize("template", [
    "http://evil.example",
    "http://evil.example:{port}",
    "http://localhost.evil.example:{port}",
    "http://localhost:{other}",
    "http://127.0.0.1:{other}",
    "http://localhost",
    "https://localhost:{port}",
    "http://localhost:*",
    "null",
])
class TestOtherOriginsRejected:
    def test_polling_client_refused(self, port, template):
        origin = template.format(port=port, other=port + 1)
        with pytest.raises(socketio.exceptions.ConnectionError):
            _connect_polling(port, origin)

    def test_websocket_refused(self, port, template):
        origin = template.format(port=port, other=port + 1)
        # The server may fail the upgrade, or upgrade and close at once;
        # either way no Engine.IO open packet may arrive.
        with pytest.raises(
            (simple_websocket.ConnectionError, simple_websocket.ConnectionClosed)
        ):
            _connect_websocket(port, origin)
