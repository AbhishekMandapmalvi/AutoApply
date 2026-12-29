"""Regression tests for the findings of the TASK-032 security reviews."""

# ruff: noqa: F811  (imported fixtures are used as parameters)

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from applyflow.employer_page import is_employer_page
from applyflow.evidence import ConfirmationDetector
from applyflow.models import PageSignal
from db.answers_store import AnswersStore
from db.database import Database
from tests.ui_harness import open_ui, show_screen, ui_browser, ui_page  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


# -- local server: DNS rebinding ------------------------------------------------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")
    from app import create_app

    return create_app()[0].test_client()


@pytest.mark.parametrize("host", ["rebound.example", "rebound.example:5000",
                                  "localhost.rebound.example:5000"])
def test_a_foreign_host_name_gets_nothing(client, host):
    """The dashboard page carries the API token."""
    response = client.get("/", headers={"Host": host})

    assert response.status_code == 400
    assert b"__apiToken" not in response.data
    assert client.get("/api/config", headers={"Host": host}).status_code == 400


@pytest.mark.parametrize("host", ["localhost", "localhost:5000", "127.0.0.1:5003"])
def test_the_local_host_names_work(client, host):
    assert client.get("/", headers={"Host": host}).status_code == 200


# -- stored data is really removed ------------------------------------------------

def test_delete_all_answers_leaves_nothing_in_the_database_files(tmp_path):
    from answers.models import NewAnswer

    path = tmp_path / "a.db"
    Database(path)
    store = AnswersStore(path)
    for i in range(20):
        store.add(NewAnswer(kind="essay", question=f"QUESTIONMARK {i}", value="VALUEMARK" * 50,
                            value_type="text", category="general"))
    store.delete_all()

    raw = b"".join(p.read_bytes() for p in tmp_path.glob("a.db*"))
    assert b"VALUEMARK" not in raw
    assert b"QUESTIONMARK" not in raw


def test_purge_leaves_no_remnant_of_earlier_credentials(tmp_path, monkeypatch):
    """Older versions updated and deleted rows without overwriting them."""
    monkeypatch.setitem(__import__("sys").modules, "keyring", SimpleNamespace(
        get_password=lambda *a: None, delete_password=lambda *a: None))
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA secure_delete = OFF")
    conn.execute(
        "CREATE TABLE portal_credentials (id INTEGER PRIMARY KEY, domain TEXT UNIQUE, "
        "portal_type TEXT, username TEXT, password_hash TEXT, "
        "has_keyring_password INTEGER, notes TEXT)")
    conn.executemany(
        "INSERT INTO portal_credentials VALUES (?, ?, 'x', ?, ?, 0, NULL)",
        [(i, f"d{i}.example", f"USERMARK{i}", "HASHMARK" * 40) for i in range(40)])
    conn.commit()
    conn.execute("UPDATE portal_credentials SET username = 'USERMARK-changed'")
    conn.execute("DELETE FROM portal_credentials WHERE id < 20")
    conn.commit()
    conn.close()
    copy = tmp_path / "copy.db"
    shutil.copy(path, copy)

    Database(copy)

    raw = b"".join(p.read_bytes() for p in tmp_path.glob("copy.db*"))
    assert b"USERMARK" not in raw
    assert b"HASHMARK" not in raw


# -- the employer's own page --------------------------------------------------------

ITEM = SimpleNamespace(platform="greenhouse", board_id="Acme", external_id="42",
                       apply_url="https://www.acme.example/careers?gh_jid=42")


@pytest.mark.parametrize("url", [
    "https://job-boards.greenhouse.io/acme/jobs/42",
    "https://boards.greenhouse.io/Acme/jobs/42/confirmation",
    "https://job-boards.eu.greenhouse.io/acme/jobs/42?x=1",
    "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=42",
    "https://acme.example/jobs/42/thanks",
    "https://www.acme.example/anything",
])
def test_employer_pages(url):
    assert is_employer_page(url, ITEM)


@pytest.mark.parametrize("url", [
    "https://job-boards.greenhouse.io/other/jobs/42",
    "https://job-boards.greenhouse.io/acme/jobs/43/confirmation",
    "https://job-boards.greenhouse.io/acme",
    "https://job-boards.greenhouse.io/embed/job_app?for=other&token=42",
    "https://mail.example/inbox",
    "https://acme.example.evil.example/careers",
    "about:blank",
    "",
])
def test_other_pages(url):
    assert not is_employer_page(url, ITEM)


@pytest.mark.parametrize(("platform", "host"), [
    ("ashby", "jobs.ashbyhq.com"), ("lever", "jobs.lever.co")])
def test_a_host_shared_by_employers_needs_the_right_board_and_posting(platform, host):
    item = SimpleNamespace(platform=platform, board_id="acme", external_id="J-1",
                           apply_url=f"https://{host}/acme/J-1/apply")
    assert is_employer_page(f"https://{host}/acme/j-1/thanks", item)
    for path in ("other/J-1/apply", "acme/J-2/apply", "acme", ""):
        assert not is_employer_page(f"https://{host}/{path}", item)


def test_a_greenhouse_apply_url_does_not_open_other_boards():
    item = SimpleNamespace(platform="greenhouse", board_id="acme", external_id="42",
                           apply_url="https://job-boards.greenhouse.io/acme/jobs/42")
    assert not is_employer_page("https://job-boards.greenhouse.io/other/jobs/1", item)


# -- the dashboard ---------------------------------------------------------------------

def test_third_party_scripts_are_pinned_by_hash():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    external = re.findall(r"<script[^>]+src=\"https?://[^>]*>", html)

    assert external
    for tag in external:
        assert 'integrity="sha' in tag and 'crossorigin="anonymous"' in tag, tag


def test_a_company_name_cannot_add_attributes_to_the_resume_library(ui_page):

    name = 'x" onmouseover="window.__injected=1" data-injected="1'
    item = {"id": 1, "company": name, "job_title": name, "created_at": "2026-01-01",
            "match_score": 1, "is_favorite": False, "resume_pdf_exists": True}
    listing = json.loads(json.dumps(
        {"items": [item], "total_count": 1, "page": 1, "per_page": 50}))
    open_ui(ui_page, {"GET /api/resumes": listing})
    show_screen(ui_page, "resumes")
    ui_page.wait_for_selector(".resume-compare-check")

    assert ui_page.locator("[data-injected]").count() == 0
    assert ui_page.locator("[onmouseover]").count() == 0


# -- endpoints and careers addresses -----------------------------------------------

def test_every_api_route_needs_the_token(client, monkeypatch):
    monkeypatch.delenv("AUTOAPPLY_DEV", raising=False)
    open_routes = []
    for rule in client.application.url_map.iter_rules():
        if not rule.rule.startswith("/api/") or rule.rule == "/api/health":
            continue
        path = re.sub(r"<[^>]+>", "1", rule.rule)
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            if client.open(path, method=method).status_code != 401:
                open_routes.append(f"{method} {rule.rule}")

    assert open_routes == []


@pytest.mark.parametrize("target", [
    "http://127.0.0.1/jobs", "http://localhost:5000", "http://[::1]/", "http://10.0.0.8/careers",
    "http://169.254.169.254/latest", "2130706433/x", "http://0x7f.1/", "http://printer.local/",
    "file:///etc/passwd", "https://careers.acme.example/openings",
])
def test_a_careers_address_is_never_requested(target):
    """Only the published job feeds are fetched, whatever address was typed."""
    from monitor.resolver import Resolver

    calls: list[str] = []
    guard = SimpleNamespace(get=lambda url, **_: calls.append(url))

    Resolver(guard, frozenset({"greenhouse", "ashby", "lever"})).resolve(target)

    assert calls == []


# -- a job description is not a confirmation --------------------------------------

_DESCRIPTION = "<main><h1>Engineer</h1><p>About the role.</p><p>Thank you for applying!</p></main>"


@pytest.mark.parametrize(("platform", "url"), [
    ("lever", "https://jobs.lever.co/example/abc"),
    ("ashby", "https://jobs.ashbyhq.com/example/abc"),
    ("workday", "https://example.wd1.myworkdayjobs.com/en-US/Careers/job/Town/Engineer_R1"),
    ("workday", "https://example.wd1.myworkdayjobs.com/Careers/details/Engineer_R1?q=x"),
])
def test_the_text_of_a_posting_page_does_not_mark_it_applied(ui_page, platform, url):  # noqa: F811
    """These pages show no form, so a sentence in the description looked like success
    as soon as the owner went back to read it."""
    ui_page.route("**/*", lambda route: route.fulfill(body=_DESCRIPTION, content_type="text/html"))
    ui_page.goto(url)

    assert ConfirmationDetector().classify(ui_page, platform).signal == PageSignal.FORM_GONE


@pytest.mark.parametrize(("platform", "url"), [
    ("lever", "https://jobs.lever.co/example/abc/apply"),
    ("lever", "https://jobs.lever.co/example/abc/thanks"),
    ("ashby", "https://jobs.ashbyhq.com/example/abc/application"),
    ("workday",
     "https://example.wd1.myworkdayjobs.com/Careers/job/Town/Engineer_R1/apply/applyManually"),
])
def test_the_application_page_can_still_confirm(ui_page, platform, url):  # noqa: F811
    ui_page.route("**/*", lambda route: route.fulfill(
        body="<h2>Thank you for applying</h2>", content_type="text/html"))
    ui_page.goto(url)

    assert ConfirmationDetector().classify(ui_page, platform).signal == PageSignal.CONFIRMED
