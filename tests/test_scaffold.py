"""Scaffold tests (#130): wiring, schema and migration, events, translations, screens.

Implementations are other issues' work; nothing here relies on them.
"""

# ruff: noqa: F401, F811 - imported fixtures are used as test parameters

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from core import i18n
from core.events import EventBus, Worker
from db.connection import connect, utcnow
from db.database import Database
from tests.ui_harness import (
    emit,
    open_ui,
    show_screen,
    ui_browser,
    ui_page,
)

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ROOT / "static" / "locales"
AREAS = (
    "common", "watchlist", "postings", "postings-filters", "monitor", "reports", "needs-answer",
    "stored-info", "legal", "ready-queue", "signin", "resume",
    "dashboard",
)
NEW_SCREENS = ("watchlist", "postings", "needs-answer", "stored-info", "queue", "signin")
ROOTS = {
    "dashboard": ["dashboard-root", "monitor-control-root"],
    "watchlist": ["watchlist-root", "platform-split-root"],
    "postings": ["postings-root"],
    "needs-answer": ["needs-answer-root", "legal-approvals-root"],
    "stored-info": ["stored-info-root"],
    "resume": ["resume-root"],
    "queue": ["ready-queue-root", "needs-signin-root"],
    "signin": ["signin-panel-root"],
}
NEW_TABLES = {
    "watched_companies", "postings", "answers", "answer_aliases", "legal_approvals",
    "posting_questions", "posting_coverage", "coverage_gaps", "application_queue",
    "evidence", "account_sessions", "app_kv",
}
ENDPOINTS = [
    ("GET", "/api/watchlist"), ("POST", "/api/watchlist"), ("PATCH", "/api/watchlist/1"),
    ("DELETE", "/api/watchlist/1"), ("POST", "/api/watchlist/load-starting"),
    ("GET", "/api/postings"), ("GET", "/api/postings/1"), ("POST", "/api/postings/seen"),
    ("POST", "/api/postings/1/dismiss"), ("POST", "/api/postings/1/restore"),
    ("POST", "/api/applications"), ("GET", "/api/monitor/status"),
    ("POST", "/api/monitor/pause"), ("POST", "/api/monitor/resume"),
    ("POST", "/api/monitor/run-now"), ("GET", "/api/reports/platform-split"),
    ("GET", "/api/answers"), ("POST", "/api/answers"), ("PATCH", "/api/answers/1"),
    ("DELETE", "/api/answers/1"), ("GET", "/api/answers/export"), ("DELETE", "/api/answers"),
    ("POST", "/api/answers/import"),
    ("GET", "/api/needs-answer"), ("GET", "/api/needs-answer/saved"),
    ("POST", "/api/needs-answer/answer"), ("POST", "/api/needs-answer/confirm"),
    ("GET", "/api/legal"), ("POST", "/api/legal/1/approve"), ("POST", "/api/legal/1/withdraw"),
    ("GET", "/api/queue"), ("POST", "/api/queue/refresh"), ("POST", "/api/queue/open-next"),
    ("POST", "/api/queue/1/open"), ("POST", "/api/queue/1/release"),
    ("POST", "/api/queue/1/submitted"), ("POST", "/api/queue/1/retry"),
    ("POST", "/api/queue/1/dismiss"), ("POST", "/api/queue/1/outcome"),
    ("GET", "/api/queue/1/evidence"), ("GET", "/api/queue/1/evidence/1/screenshot"),
    ("GET", "/api/queue/approval-preview"), ("POST", "/api/queue/approve-all"),
    ("GET", "/api/signin"), ("POST", "/api/signin/1/open"), ("GET", "/api/signin/waiting"),
    ("GET", "/api/signin/report"), ("GET", "/api/dashboard"),
    ("POST", "/api/watchlist/1/confirm-board"),
    ("GET", "/api/apply-methods"), ("PUT", "/api/apply-methods/ashby"),
    ("POST", "/api/apply-methods/ashby/explained"), ("GET", "/api/queue/1/answer-sheet"),
    ("POST", "/api/queue/1/answer-sheet/open"), ("POST", "/api/queue/1/answer-sheet/applied"),
    ("POST", "/api/queue/1/answer-sheet/answer"), ("POST", "/api/queue/first-application"),
    ("POST", "/api/answer-sheet/resume/show"), ("GET", "/api/resume"),
    ("POST", "/api/resume"), ("DELETE", "/api/resume"), ("GET", "/api/resume/file"),
]


def run_isolated(code: str, home: Path) -> subprocess.CompletedProcess:
    """Run code in a fresh interpreter with a throwaway home and no keyring."""
    env = dict(
        os.environ, HOME=str(home), USERPROFILE=str(home),
        PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", PYTHONDONTWRITEBYTECODE="1",
    )
    env.pop("AUTOAPPLY_DEV", None)
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )


# ---------------------------------------------------------------------------
# Modules and wiring
# ---------------------------------------------------------------------------

def test_importing_new_modules_has_no_side_effects(tmp_path):
    result = run_isolated("""
        import sys, threading
        from pathlib import Path
        forbidden = []
        def hook(event, args):
            if event in ("sqlite3.connect", "socket.connect", "socket.getaddrinfo",
                         "subprocess.Popen", "os.mkdir"):
                forbidden.append((event, str(args[:1])))
        import flask  # third-party imports are not under test
        sys.addaudithook(hook)
        import importlib
        names = ["app_services"]
        for package in ("monitor", "answers", "applyflow"):
            names += [".".join(p.with_suffix("").parts).removesuffix(".__init__")
                      for p in Path(package).rglob("*.py")]
        names += ["db." + n for n in ("connection", "errors", "watchlist_store",
                  "postings_store", "answers_store", "coverage_store", "queue_store",
                  "applications_store")]
        names += ["routes." + n for n in ("common", "watchlist", "postings", "monitor",
                  "reports", "answers", "needs_answer", "legal", "queue", "signin")]
        names += ["core.events", "core.clock", "core.request_guard"]
        for name in names:
            importlib.import_module(name)
        assert not forbidden, forbidden
        assert threading.active_count() == 1
        assert not list(Path.home().iterdir())
    """, tmp_path)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def services(mock_data_dir):
    from app_services import build_services

    Database(mock_data_dir / "autoapply.db")
    return build_services()


def test_build_services_starts_nothing(services, mock_data_dir):
    before = threading.active_count()
    from app_services import build_services

    build_services()
    assert threading.active_count() == before
    assert not (mock_data_dir / "browser_profile").exists()
    assert not (mock_data_dir / "evidence").exists()
    assert services.queue.store is services.queue_store
    assert set(services.poller.readers) == {"greenhouse", "ashby", "lever", "workday"}
    assert set(services.coverage.question_readers) == {"greenhouse"}
    assert set(services.queue.preparers) == {"greenhouse", "ashby", "lever", "workday"}
    assert services.queue.human_check.__name__ == "detect_human_check"


def test_stubbed_services_start_and_stop(services):
    class FakeSocket:
        emit = sleep = staticmethod(lambda *a: None)
        tasks: list = []

        def start_background_task(self, *args):
            self.tasks.append(args)

    socket = FakeSocket()
    services.start(socket)
    services.stop()
    services.stop()
    assert len(socket.tasks) == 1


def test_plugin_lookup_reports_broken_imports():
    from app_services import _plugin

    assert _plugin("applyflow.no_such_module", "x") is None
    with pytest.raises(ModuleNotFoundError):
        _plugin("no_such_package.module", "x")


def test_gate_never_allows():
    from applyflow.gate import create_gate

    assert create_gate().evaluate(None).allowed is False


def test_models():
    from answers.models import CANONICAL_KEYS, Option, normalise_question, question_key

    assert normalise_question("  Visa  Sponsorship? (Required) ") == "visa sponsorship"
    a = question_key("Office?", "single_select", (Option("A", "1"), Option("B", "2")))
    b = question_key("office", "single_select", (Option("b", "9"), Option("a", "8")))
    assert a == b and len(a) == 16
    assert CANONICAL_KEYS["profile.email"] == ("profile", "text", "general")


def test_config_and_status_additions(valid_app_config_data):
    import app_state
    from config.settings import AppConfig

    config = AppConfig(**valid_app_config_data)
    assert (config.monitor.polls_per_day, config.monitor.jitter_minutes) == (4, 15)
    assert {"failed", "unknown"} <= app_state.VALID_APP_STATUSES


def test_app_serves_dashboard_and_requires_the_token(tmp_path):
    """The real app in an isolated process: every endpoint refuses a caller without it."""
    result = run_isolated(f"""
        import os
        os.environ["AUTOAPPLY_DEV"] = "1"
        import app
        client = app.app.test_client()
        assert client.get("/").status_code == 200
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/applications").status_code == 200
        assert app.app.extensions["autoapply"] is app.app_state.services
        del os.environ["AUTOAPPLY_DEV"]
        app._rate_limiter.check = lambda *args: None
        for method, path in {ENDPOINTS!r}:
            res = client.open(path, method=method)
            assert res.status_code == 401, (method, path, res.status_code)
        app.graceful_shutdown()
    """, tmp_path)
    assert result.returncode == 0, result.stderr[-3000:]


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

# The applications table and duplicate index as released before TASK-032.
OLD_SCHEMA = """
CREATE TABLE applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT NOT NULL, platform TEXT NOT NULL, job_title TEXT NOT NULL,
    company TEXT NOT NULL, location TEXT, salary TEXT, apply_url TEXT NOT NULL,
    match_score INTEGER NOT NULL, resume_path TEXT, cover_letter_path TEXT,
    cover_letter_text TEXT, status TEXT NOT NULL DEFAULT 'applied', error_message TEXT,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, notes TEXT
);
CREATE UNIQUE INDEX idx_dedup ON applications(external_id, platform);
CREATE TABLE feed_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL, job_title TEXT,
    company TEXT, platform TEXT, message TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def _rows(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _names(path: Path, kind: str) -> set[str]:
    return {r[0] for r in _rows(path, f"SELECT name FROM sqlite_master WHERE type='{kind}'")}


def _insert_application(db: Database, external_id: str, status: str) -> int:
    return db.save_application(
        external_id, "greenhouse", "Role", "Example", None, None,
        "https://example.test/job", 80, None, None, None, status, None,
    )


def test_fresh_database_has_new_tables(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    assert NEW_TABLES <= _names(path, "table")
    assert {"trg_queue_applied_update", "trg_queue_applied_insert"} <= _names(path, "trigger")
    indexes = _names(path, "index")
    assert "idx_dedup_active" in indexes and "idx_dedup" not in indexes


def test_migration_keeps_data_and_repeats(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    for i, status in enumerate(("applied", "error", "interview", "manual_required")):
        conn.execute(
            "INSERT INTO applications (external_id, platform, job_title, company, apply_url,"
            " match_score, status, notes) VALUES (?, 'lever', 'Role', 'Example', 'u', 50, ?, 'n')",
            (f"job{i}", status),
        )
    conn.execute("INSERT INTO feed_events (event_type, message) VALUES ('FOUND', 'm')")
    conn.commit()
    conn.close()
    columns = "id, external_id, platform, status, notes, applied_at, updated_at"
    before = _rows(path, f"SELECT {columns} FROM applications ORDER BY id")

    Database(path)
    db = Database(path)

    assert _rows(path, f"SELECT {columns} FROM applications ORDER BY id") == before
    assert _rows(path, "SELECT source, posting_id FROM applications") == [("bot", None)] * 4
    assert _rows(path, "SELECT message FROM feed_events") == [("m",)]
    assert NEW_TABLES <= _names(path, "table")
    assert "idx_dedup" not in _names(path, "index")
    assert db.get_application(1).source == "bot"


def test_duplicates_refused_only_for_live_applications(tmp_path):
    db = Database(tmp_path / "t.db")
    for status in ("failed", "unknown", "error", "applied"):
        _insert_application(db, "same", status)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_application(db, "same", "applied")


_QUEUE_INSERT = (
    "INSERT INTO application_queue (platform, board_id, external_id, company, title,"
    " apply_url, state, created_at, updated_at)"
    " VALUES ('greenhouse', 'b', ?, 'c', 't', 'u', ?, 'x', 'x')"
)


def test_applied_needs_evidence(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with connect(path) as conn:
        conn.execute(_QUEUE_INSERT, ("1", "submitted"))
    with pytest.raises(sqlite3.IntegrityError, match="applied requires evidence"):
        with connect(path) as conn:
            conn.execute("UPDATE application_queue SET state = 'applied'")
    with pytest.raises(sqlite3.IntegrityError, match="applied requires evidence"):
        with connect(path) as conn:
            conn.execute(_QUEUE_INSERT, ("2", "applied"))
    with pytest.raises(sqlite3.IntegrityError):  # confirmation without proof
        with connect(path) as conn:
            conn.execute("INSERT INTO evidence (queue_id, kind, captured_at)"
                         " VALUES (1, 'confirmation', 'x')")
    with connect(path) as conn:
        conn.execute("INSERT INTO evidence (queue_id, kind, captured_at)"
                     " VALUES (1, 'owner_statement', 'x')")
        conn.execute("UPDATE application_queue SET state = 'applied'")
    assert _rows(path, "SELECT state FROM application_queue") == [("applied",)]


def test_only_one_active_queue_item(tmp_path):
    path = tmp_path / "t.db"
    Database(path)
    with connect(path) as conn:
        conn.execute(_QUEUE_INSERT, ("1", "preparing"))
    with pytest.raises(sqlite3.IntegrityError):
        with connect(path) as conn:
            conn.execute(_QUEUE_INSERT, ("2", "ready"))


def test_connect_rolls_back_and_closes(tmp_path):
    path = tmp_path / "t.db"
    with connect(path) as conn:
        conn.execute("CREATE TABLE x (y)")
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    with pytest.raises(RuntimeError):
        with connect(path) as conn:
            conn.execute("INSERT INTO x VALUES (1)")
            raise RuntimeError
    assert _rows(path, "SELECT * FROM x") == []
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    assert len(utcnow()) == 20 and utcnow().endswith("Z")


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

def test_bus_delivers_and_survives_bad_handlers():
    bus, seen = EventBus(), []

    def bad(_payload):
        raise ValueError("boom")

    bus.subscribe("a", bad)
    bus.subscribe("a", seen.append)
    bus.publish("a", {"n": 1})
    bus.publish("b", {})
    assert seen == [{"n": 1}]
    assert bus.drain() == [("a", {"n": 1}), ("b", {})]
    assert bus.drain() == []


def test_bus_pump_emits_until_stopped():
    bus, stop, emitted = EventBus(), threading.Event(), []

    def emit_(topic, payload):
        emitted.append(topic)
        if topic == "bad":
            raise OSError("socket")

    bus.publish("bad", {})
    bus.publish("good", {})
    bus.pump(emit_, lambda _s: stop.set(), stop)
    assert emitted == ["bad", "good"]


def test_worker_runs_when_poked_and_survives_errors():
    calls, ran = [], threading.Event()

    def fn():
        calls.append(1)
        ran.set()
        if len(calls) == 1:
            raise NotImplementedError
        if len(calls) == 2:
            raise ValueError("boom")

    worker = Worker("t", fn)
    worker.poke()  # before start: kept, and coalesced with the next
    worker.poke()
    worker.start()
    worker.start()
    for expected in (1, 2, 3):
        assert ran.wait(5)
        assert len(calls) == expected
        ran.clear()
        if expected < 3:
            worker.poke()
    worker.stop(5)
    assert not worker._thread.is_alive()


def test_worker_interval_runs_without_poke():
    ran = threading.Event()
    worker = Worker("t", ran.set, interval=0.01)
    worker.start()
    assert ran.wait(5)
    worker.stop(5)


# ---------------------------------------------------------------------------
# Translations
# ---------------------------------------------------------------------------

def _keys(data: dict, prefix: str = "") -> set[str]:
    out: set[str] = set()
    for key, value in data.items():
        if isinstance(value, dict):
            out |= _keys(value, f"{prefix}{key}.")
        else:
            out.add(prefix + key)
    return out


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_area_files_exist_and_match():
    for area in AREAS:
        en = _keys(_load(LOCALES / "en" / f"{area}.json"))
        assert en == _keys(_load(LOCALES / "es" / f"{area}.json")), area
    assert {p.stem for p in (LOCALES / "en").glob("*.json")} == set(AREAS)


def test_every_error_and_reason_code_is_translated():
    sad = (ROOT / ".claude/docs/SAD-TASK-032-career-site-monitoring.md").read_text("utf-8")
    for label, section in (("Error codes: `", "errors"), ("Reason codes: `", "reason")):
        codes = sad.split(label, 1)[1].split("`", 1)[0].replace("\n", " ").rstrip(".")
        codes = {c.strip() for c in codes.split(",")}
        for locale in ("en", "es"):
            common = _load(LOCALES / locale / "common.json")
            assert codes <= set(common[section]), (locale, codes - set(common[section]))


def test_backend_merges_area_files(tmp_path, monkeypatch):
    (tmp_path / "en").mkdir()
    (tmp_path / "en.json").write_text('{"app": {"a": "1"}}', encoding="utf-8")
    (tmp_path / "en" / "watchlist.json").write_text('{"title": "T"}', encoding="utf-8")
    (tmp_path / "en" / "broken.json").write_text("{", encoding="utf-8")
    monkeypatch.setattr(i18n, "_locales_dir", tmp_path)
    assert i18n._load_locale("en") == {"app": {"a": "1"}, "watchlist": {"title": "T"}}
    assert i18n.get_available_locales() == ["en"]


def test_backend_translates_common_keys():
    assert i18n.t("common.errors.queue_busy") == "Another application is being prepared."


# ---------------------------------------------------------------------------
# Screens (skipped without a browser)
# ---------------------------------------------------------------------------

def test_screens_and_navigation(ui_page):
    errors: list[str] = []
    ui_page.on("pageerror", lambda e: errors.append(str(e)))
    open_ui(ui_page, {})
    for screen, ids in ROOTS.items():
        show_screen(ui_page, screen)
        for element_id in ids:
            assert ui_page.locator(f"#screen-{screen} #{element_id}").count() == 1
        assert ui_page.locator(f"#screen-{screen}-status[aria-live=polite]").count() == 1
    assert ui_page.inner_text('a[data-screen="needs-answer"]') == "Needs answers"
    assert ui_page.locator("#approve-all-btn").count() == 0
    for screen in ("applications", "profile", "analytics", "resumes",
                   "knowledge-base", "settings", "dashboard"):
        show_screen(ui_page, screen)
    assert ui_page.locator("#btn-start").count() == 0
    for hidden in ("resumes", "knowledge-base", "profile"):     # AI writing (#239)
        assert ui_page.locator(f'#navbar a[data-screen="{hidden}"]').count() == 0
    assert errors == []


def test_screens_in_spanish(ui_page):
    open_ui(ui_page, {}, locale="es")
    assert ui_page.inner_text('a[data-screen="postings"]') == "Ofertas"


def test_applications_screen_lists_rows(ui_page):
    row = {"id": 1, "company": "Example", "job_title": "Role", "status": "unknown",
           "platform": "greenhouse", "match_score": 0}
    calls = open_ui(ui_page, {"GET /api/applications": [row]})
    show_screen(ui_page, "applications")
    ui_page.wait_for_selector("#applications-body tr.clickable-row")
    assert ui_page.input_value("#applications-body select") == "unknown"
    assert ("GET", "/api/applications?limit=15&offset=0", None) in calls


def test_live_subscribe_and_api_errors(ui_page):
    ui_page.add_init_script("window.__count = 0;")
    calls = open_ui(ui_page, {
        "GET /api/x": {"ok": True},
        "POST /api/x": (409, {"error": "Busy", "code": "queue_busy"}),
    })
    ui_page.evaluate("""async () => {
        const live = await import('/static/js/live.js');
        live.subscribe('postings', ['postings_updated'], () => { window.__count++; }, 0);
        live.onServerEvent('custom_event', p => { window.__custom = p.n; });
        window.__live = live;
    }""")
    emit(ui_page, "postings_updated", {})
    assert ui_page.evaluate("window.__count") == 0  # screen not visible
    show_screen(ui_page, "postings")
    emit(ui_page, "postings_updated", {})
    ui_page.wait_for_function("window.__count === 1")
    emit(ui_page, "custom_event", {"n": 7})
    assert ui_page.evaluate("window.__custom") == 7
    result = ui_page.evaluate("""async () => {
        const ok = await window.__live.apiJson('/api/x');
        try {
            await window.__live.apiJson('/api/x', { method: 'POST', body: { a: 1 } });
        } catch (e) {
            return [ok.ok, e.status, e.code, e.message];
        }
    }""")
    assert result == [True, 409, "queue_busy", "Busy"]
    assert ("POST", "/api/x", {"a": 1}) in calls
