"""#145: applications recorded by hand; failed attempts stay retryable."""

from __future__ import annotations

import csv
import io
import sqlite3
from types import SimpleNamespace

import pytest
from flask import Flask

import app_state
from applyflow.models import QueueItem
from db.applications_store import AlreadyApplied, ApplicationsStore
from db.connection import connect
from db.database import Database
from db.errors import NotFound
from monitor.models import Platform, Posting, PostingRecord
from routes.applications import applications_bp


class FakeEvidence:
    """Writes the owner_statement row on the caller's connection (SAD 5.7)."""

    def __init__(self) -> None:
        self.fail = False

    def add_owner_statement(self, *, queue_id=None, application_id=None, note=None,
                            conn=None):
        assert conn is not None, "evidence must share the transaction"
        if self.fail:
            raise OSError("disk full")
        conn.execute(
            "INSERT INTO evidence (queue_id, application_id, kind, note, captured_at) "
            "VALUES (?, ?, 'owner_statement', ?, '2030-01-01T00:00:00Z')",
            (queue_id, application_id, note))


class FakePostings:
    def __init__(self) -> None:
        record = PostingRecord(
            platform=Platform.GREENHOUSE, board_id="example", posting_id="p-1",
            title="Example Role", url="https://example.com/p-1",
            apply_url="https://example.com/p-1/apply", location="Remote")
        self.posting = Posting(
            id=7, company_id=3, company_name="Example Co", record=record,
            first_seen_at="", last_seen_at="", closed_at=None, state="new",
            decision="none", score=64, matches=True, skip_reason=None)
        self.decisions: list[tuple[int, str]] = []

    def get(self, posting_id):
        if posting_id != self.posting.id:
            raise NotFound(posting_id)
        return self.posting

    def set_decision(self, posting_id, decision):
        self.decisions.append((posting_id, decision))
        return self.posting


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Database(tmp_path / "t.db")
    monkeypatch.setattr(app_state, "db", db)
    evidence, postings, events = FakeEvidence(), FakePostings(), []
    store = ApplicationsStore(db.db_path, evidence)
    app = Flask(__name__)
    app.register_blueprint(applications_bp)
    app.extensions["autoapply"] = SimpleNamespace(
        applications=store, postings=postings,
        bus=SimpleNamespace(publish=lambda name, payload: events.append((name, payload))))
    return SimpleNamespace(client=app.test_client(), db=db, store=store,
                           evidence=evidence, postings=postings, events=events)


def rows(db, sql="SELECT * FROM applications ORDER BY id"):
    with connect(db.db_path) as conn:
        return [dict(row) for row in conn.execute(sql).fetchall()]


def statements(db):
    return rows(db, "SELECT * FROM evidence ORDER BY id")


def post(env, **body):
    return env.client.post("/api/applications", json=body)


def free_form(env, **extra):
    return post(env, **{"job_title": "Example Role", "company": "Example Co", **extra})


def queue_item(**extra):
    values = {
        "posting_id": None, "company_id": None, "platform": "greenhouse",
        "board_id": "example", "external_id": "p-1", "company": "Example Co",
        "title": "Example Role", "apply_url": "https://example.com/p-1/apply", **extra}
    return QueueItem(**values)


# -- create ------------------------------------------------------------------

def test_free_form_entry_is_recorded_with_an_owner_statement(env):
    res = free_form(env, apply_url="https://example.com/a", location="Remote",
                    notes="by email", applied_at="2030-03-02")
    assert res.status_code == 201
    body = res.get_json()
    assert (body["status"], body["source"], body["platform"]) == ("applied", "manual", "manual")
    assert body["posting_id"] is None
    assert body["applied_at"] == "2030-03-02T12:00:00Z"
    [statement] = statements(env.db)
    assert statement["application_id"] == body["id"]
    assert statement["kind"] == "owner_statement"
    assert env.postings.decisions == []


def test_entry_from_a_posting_copies_it_and_marks_it_applied(env):
    res = post(env, posting_id=7, applied_at="2030-03-02T10:00:00+02:00")
    assert res.status_code == 201
    body = res.get_json()
    assert body["company"] == "Example Co"
    assert body["job_title"] == "Example Role"
    assert (body["platform"], body["external_id"]) == ("greenhouse", "p-1")
    assert (body["posting_id"], body["match_score"]) == (7, 64)
    assert body["applied_at"] == "2030-03-02T08:00:00Z"
    assert env.postings.decisions == [(7, "applied")]
    assert env.events == [("postings_updated",
                           {"company_id": 3, "new": 0, "updated": 1, "closed": 0})]


@pytest.mark.parametrize("status", ["failed", "unknown"])
def test_failed_or_unknown_does_not_block_a_new_attempt(env, status):
    assert post(env, posting_id=7, status=status).status_code == 201
    assert env.store.is_applied("greenhouse", "p-1") is False
    assert env.postings.decisions == []
    assert statements(env.db) == []
    assert post(env, posting_id=7).status_code == 201
    assert env.store.is_applied("greenhouse", "p-1") is True
    assert [r["status"] for r in rows(env.db)] == [status, "applied"]


@pytest.mark.parametrize("status", ["applied", "failed"])
def test_second_entry_after_applied_is_refused(env, status):
    post(env, posting_id=7)
    res = post(env, posting_id=7, status=status)
    assert (res.status_code, res.get_json()["code"]) == (409, "already_applied")
    assert len(rows(env.db)) == 1


def test_free_form_duplicates_are_detected_only_with_an_address(env):
    assert free_form(env, apply_url="https://example.com/a").status_code == 201
    assert free_form(env, apply_url="https://example.com/a").status_code == 409
    assert free_form(env).status_code == 201
    assert free_form(env).status_code == 201


@pytest.mark.parametrize(("body", "code"), [
    ({}, "missing_fields"),
    ({"job_title": "  ", "company": "Example Co"}, "missing_fields"),
    ({"job_title": "R", "company": "C", "status": "interview"}, "invalid_status"),
    ({"job_title": "R", "company": "C", "status": []}, "invalid_status"),
    ({"job_title": "R", "company": "C", "apply_url": "javascript:alert(1)"}, "invalid_url"),
    ({"job_title": "R", "company": "C", "apply_url": "https://u:p@example.com"}, "invalid_url"),
    ({"job_title": "R", "company": "C", "apply_url": "http://[bad"}, "invalid_url"),
    ({"job_title": "R", "company": "C", "applied_at": "yesterday"}, "invalid_date"),
    ({"job_title": "R", "company": "C", "applied_at": 5}, "invalid_date"),
    ({"job_title": "R", "company": "C" * 201}, "invalid_value"),
    ({"job_title": 1, "company": "C"}, "invalid_value"),
])
def test_validation(env, body, code):
    res = post(env, **body)
    assert (res.status_code, res.get_json()["code"]) == (400, code)
    assert rows(env.db) == []


def test_body_must_be_a_json_object(env):
    res = env.client.post("/api/applications", data="nope")
    assert (res.status_code, res.get_json()["code"]) == (400, "request_body_json")


@pytest.mark.parametrize("posting_id", [8, 0, "7", True, 2**70])
def test_unknown_posting(env, posting_id):
    res = post(env, posting_id=posting_id)
    assert (res.status_code, res.get_json()["code"]) == (404, "posting_not_found")


def test_nothing_is_recorded_if_the_statement_cannot_be_written(env):
    env.evidence.fail = True
    with pytest.raises(OSError):
        env.store.create_manual(job_title="R", company="C")
    assert rows(env.db) == []


def test_store_refuses_other_statuses(env):
    with pytest.raises(ValueError):
        env.store.create_manual(job_title="R", company="C", status="interview")
    with pytest.raises(ValueError):
        env.store.create_from_queue(queue_item(), "interview", None)


# -- queue -------------------------------------------------------------------

def test_queue_attempts_update_one_row(env):
    item = queue_item()
    first = env.store.create_from_queue(item, "failed", None)
    assert env.store.create_from_queue(item, "unknown", None) == first
    assert env.store.create_from_queue(item, "applied", "resume.pdf") == first
    [row] = rows(env.db)
    assert (row["status"], row["source"], row["resume_path"]) == (
        "applied", "queue", "resume.pdf")
    # Anything reported later leaves the recorded application alone.
    assert env.store.create_from_queue(item, "failed", None) == first
    assert rows(env.db)[0]["status"] == "applied"


def test_queue_row_takes_location_and_score_from_the_posting(env):
    with connect(env.db.db_path) as conn:
        conn.execute("INSERT INTO watched_companies (id, name, created_at, updated_at) "
                     "VALUES (1, 'Example Co', '', '')")
        conn.execute(
            "INSERT INTO postings (id, company_id, platform, board_id, posting_id, title,"
            " location, url, apply_url, first_seen_at, last_seen_at, score) VALUES "
            "(7, 1, 'greenhouse', 'example', 'p-1', 'Example Role', 'Remote', 'u', 'a',"
            " '', '', 64)")
    env.store.create_from_queue(queue_item(posting_id=7), "applied", None)
    [row] = rows(env.db)
    assert (row["location"], row["match_score"], row["posting_id"]) == ("Remote", 64, 7)


# -- change status -----------------------------------------------------------

def patch(env, app_id, **body):
    return env.client.patch(f"/api/applications/{app_id}", json=body)


def test_changing_to_applied_records_a_statement(env):
    app_id = post(env, posting_id=7, status="unknown").get_json()["id"]
    assert patch(env, app_id, status="applied", notes="saw the email").status_code == 200
    [statement] = statements(env.db)
    assert (statement["application_id"], statement["note"]) == (app_id, "saw the email")
    assert env.postings.decisions == [(7, "applied")]
    # Saving the same status again adds no second statement.
    assert patch(env, app_id, status="applied").status_code == 200
    assert len(statements(env.db)) == 1


@pytest.mark.parametrize("status", ["applied", "interview"])
def test_reviving_an_old_attempt_cannot_create_a_duplicate(env, status):
    old = post(env, posting_id=7, status="failed").get_json()["id"]
    post(env, posting_id=7)
    res = patch(env, old, status=status)
    assert (res.status_code, res.get_json()["code"]) == (409, "already_applied")
    assert rows(env.db)[0]["status"] == "failed"
    assert len(statements(env.db)) == 1


def test_set_status_errors(env):
    with pytest.raises(NotFound):
        env.store.set_status(99, "applied", None)
    env.store.create_manual(job_title="R", company="C", external_id="x", status="failed")
    env.store.create_manual(job_title="R", company="C", external_id="x")
    with pytest.raises(AlreadyApplied):
        env.store.set_status(1, "applied", None)


@pytest.mark.parametrize("body", [{"notes": 5}, {"notes": "x" * 10_001}])
def test_patch_rejects_unusable_notes(env, body):
    app_id = free_form(env).get_json()["id"]
    res = patch(env, app_id, **body)
    assert (res.status_code, res.get_json()["code"]) == (400, "invalid_value")


def test_patch_rejects_a_non_object_body_and_status(env):
    app_id = free_form(env).get_json()["id"]
    assert env.client.patch(f"/api/applications/{app_id}", json=[1]).status_code == 400
    assert patch(env, app_id, status=["applied"]).status_code == 400


# -- export ------------------------------------------------------------------

def export(env):
    res = env.client.get("/api/applications/export")
    assert res.status_code == 200
    return list(csv.DictReader(io.StringIO(res.data.decode("utf-8"), newline="")))


def test_export_includes_the_new_statuses(env):
    post(env, posting_id=7, status="failed")
    free_form(env, status="unknown")
    assert {row["status"] for row in export(env)} == {"failed", "unknown"}


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r"])
def test_export_neutralises_spreadsheet_formulas(env, prefix):
    hostile = prefix + 'HYPERLINK("https://example.com")'
    # Straight into the table: feed text is not stripped like typed text is.
    env.store.create_from_queue(
        queue_item(company=hostile, title=hostile), "applied", None)
    [row] = export(env)
    assert row["company"] == "'" + hostile
    assert row["job_title"] == "'" + hostile
    assert row["match_score"] == "0"


def test_export_of_nothing_is_empty(env):
    assert env.client.get("/api/applications/export").data == b""


# -- migration ---------------------------------------------------------------

def test_existing_rows_survive_the_migration(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    with conn:
        conn.executescript("""
            CREATE TABLE applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT, external_id TEXT NOT NULL,
                platform TEXT NOT NULL, job_title TEXT NOT NULL, company TEXT NOT NULL,
                location TEXT, salary TEXT, apply_url TEXT NOT NULL,
                match_score INTEGER NOT NULL, resume_path TEXT, cover_letter_path TEXT,
                cover_letter_text TEXT, status TEXT NOT NULL DEFAULT 'applied',
                error_message TEXT,
                applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, notes TEXT);
            CREATE UNIQUE INDEX idx_dedup ON applications(external_id, platform);
            INSERT INTO applications (external_id, platform, job_title, company,
                apply_url, match_score, status)
            VALUES ('a', 'greenhouse', 'R', 'C', 'u', 1, 'applied'),
                   ('b', 'greenhouse', 'R', 'C', 'u', 1, 'error');
        """)
    conn.close()

    Database(path)
    db = Database(path)  # a second start changes nothing

    assert [(a.external_id, a.status, a.source)
            for a in sorted(db.get_all_applications(), key=lambda a: a.id)] == [
        ("a", "applied", "bot"), ("b", "error", "bot")]
    store = ApplicationsStore(path, FakeEvidence())
    assert store.is_applied("greenhouse", "a") is True
    assert store.is_applied("greenhouse", "b") is False
    store.create_manual(job_title="R", company="C", platform="greenhouse", external_id="b")
    assert store.is_applied("greenhouse", "b") is True
