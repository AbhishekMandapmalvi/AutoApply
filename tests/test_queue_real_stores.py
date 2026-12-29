"""The apply queue (#160) on the real stores and a temporary database.

Real: QueueStore, ApplicationsStore, PostingsStore, WatchlistStore, LegalApprovals,
ResumeFile and, in one test, the Greenhouse preparer in a browser. Faked: evidence
capture (it writes real evidence rows), page detection, the browser session,
coverage and the request guard.
"""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

from types import SimpleNamespace

import pytest

from answers.legal import LegalApprovals
from answers.resume_file import ResumeFile
from applyflow.browser_session import BrowserClosed
from applyflow.gate import create_gate
from applyflow.models import (
    Evidence,
    EvidenceKind,
    ItemState,
    PageSignal,
    PrepareOutcome,
    PrepareResult,
)
from applyflow.preparers import greenhouse
from applyflow.queue_service import LAPSE_SECONDS, QueueError, QueueService
from applyflow.states import InvalidTransition
from core.clock import FakeClock
from core.events import EventBus
from db.applications_store import ApplicationsStore
from db.connection import connect, utcnow
from db.database import Database
from db.errors import NotFound
from db.postings_store import PostingsStore
from db.queue_store import QueueStore
from db.watchlist_store import WatchlistStore
from monitor.models import FeedResult, Platform, PostingRecord, Resolution, ScoreResult
from tests.test_preparer_greenhouse import (
    FIGMA_ANSWERS,
    REVEAL_RACE,
    URL,
    Served,
    Stored,
    _listed,
    browser_page,
    scripted_page,
)
from tests.test_queue_service import (
    FakeBrowser,
    FakeDetector,
    FakeGuard,
    FakePreparer,
)
from tests.ui_harness import ui_browser

S = ItemState
FIRST = "6238015004"
EXTERNAL = (FIRST, "job2", "job3")


class RowEvidence:
    """Evidence backed by the real table, without screenshots on disk."""

    def __init__(self, db_path):
        self.db_path = db_path

    def _add(self, conn, queue_id, application_id, kind, text=None, path=None, note=None):
        row_id = conn.execute(
            "INSERT INTO evidence (queue_id, application_id, kind, confirmation_text,"
            " screenshot_path, note, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (queue_id, application_id, kind, text, path, note, utcnow()),
        ).lastrowid
        return Evidence(row_id, queue_id, application_id, EvidenceKind(kind), text, path,
                        None, note, utcnow())

    def capture(self, page, queue_id, detection):
        with connect(self.db_path) as conn:
            return self._add(conn, queue_id, None, "confirmation", detection.text,
                             f"evidence/{queue_id}/shot.png")

    def add_owner_statement(self, *, queue_id=None, application_id=None, note=None,
                            conn=None):
        if conn is not None:
            return self._add(conn, queue_id, application_id, "owner_statement", note=note)
        with connect(self.db_path) as own:
            return self._add(own, queue_id, application_id, "owner_statement", note=note)

    def for_queue(self, queue_id):
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM evidence WHERE queue_id = ? ORDER BY id",
                                (queue_id,)).fetchall()
        return [Evidence(**{**dict(r), "kind": EvidenceKind(r["kind"])}) for r in rows]

    def link_application(self, evidence_id, application_id):
        with connect(self.db_path) as conn:
            conn.execute("UPDATE evidence SET application_id = ? WHERE id = ?",
                         (application_id, evidence_id))


class World:
    """One database with a watched company and three matching postings."""

    def __init__(self, tmp_path, preparer=None):
        self.path = tmp_path / "t.db"
        Database(self.path)
        self.resume_file = tmp_path / "resume.pdf"
        self.resume_file.write_bytes(b"%PDF-1.4\n%%EOF\n")
        watchlist = WatchlistStore(self.path)
        company = watchlist.add("Example")
        watchlist.apply_resolution(
            company.id, Resolution(Platform.GREENHOUSE, "figma", "supported"))
        self.company_id = company.id
        self.watchlist = watchlist
        self.postings = PostingsStore(self.path)
        records = tuple(
            PostingRecord(Platform.GREENHOUSE, "figma", ext, f"Role {n}",
                          f"https://example.com/{ext}", f"https://example.com/{ext}/apply")
            for n, ext in enumerate(EXTERNAL))
        self.postings.apply_poll(company.id, FeedResult(records),
                                 {ext: ScoreResult(90, True) for ext in EXTERNAL}, "t1")
        self.preparer = preparer or FakePreparer()
        self.browser = FakeBrowser()
        self.detector = FakeDetector()
        self.detector.url = "https://example.com/thanks"  # the employer's own site
        self.clock = FakeClock()
        self.stored = None
        self.svc = self.service()

    def service(self):
        """A new QueueService on the same database, as after a restart."""
        config = SimpleNamespace(profile=SimpleNamespace(
            fallback_resume_path=str(self.resume_file)))
        evidence = RowEvidence(self.path)
        coverage = SimpleNamespace(status="complete", legal_pending=())
        return QueueService(
            store=QueueStore(self.path), postings=self.postings, watchlist=self.watchlist,
            coverage=SimpleNamespace(
                resolve=lambda question, company, form=(): self.stored.resolve(question)),
            coverage_store=SimpleNamespace(get=lambda i: coverage,
                                           get_questions=lambda i, v: self.questions),
            legal=LegalApprovals(self.path, EventBus()),
            resume=ResumeFile(lambda: config),
            applications=ApplicationsStore(self.path, evidence), evidence=evidence,
            detector=self.detector, browser=self.browser, guard=FakeGuard(),
            preparers={"greenhouse": self.preparer}, gate=create_gate(), bus=EventBus(),
            clock=self.clock,
        )

    questions = None

    def item(self, external_id=FIRST):
        return next(i for i in self.svc.store.list_items() if i.external_id == external_id)

    def open(self, external_id=FIRST, **kwargs):
        self.svc.open(self.item(external_id).id, **kwargs)
        self.svc.run_once()
        return self.item(external_id)

    def look(self, signal, text=""):
        self.detector.signal, self.detector.text = signal, text
        self.svc.run_once()

    def applications(self):
        with connect(self.path) as conn:
            return {r["external_id"]: r["status"]
                    for r in conn.execute("SELECT * FROM applications")}

    def decision(self, external_id=FIRST):
        return self.postings.get(self.item(external_id).posting_id).decision


@pytest.fixture
def world(tmp_path):
    result = World(tmp_path)
    assert result.svc.refresh() == 3
    return result


# -- main flows ---------------------------------------------------------------

def test_confirmed_submission_is_applied_and_the_next_one_opens(world):
    assert world.open().state == S.READY
    world.look(PageSignal.CONFIRMED, "Thank you")
    item = world.item()
    assert item.state == S.APPLIED and item.application_id
    assert world.applications() == {FIRST: "applied"}
    assert world.decision() == "applied"
    assert world.svc.store.active().state == S.PREPARING
    assert world.svc.refresh() == 0


def test_a_human_check_is_still_shown_after_submitting(world):
    world.preparer.result = PrepareResult(PrepareOutcome.HUMAN_CHECK, human_check="captcha")
    world.open()
    assert world.svc.mark_submitted(world.item().id).human_check == "captcha"
    world.look(PageSignal.FORM_GONE)
    world.clock.advance(LAPSE_SECONDS)
    world.look(PageSignal.FORM_GONE)
    item = world.item()
    assert (item.state, item.human_check) == (S.UNKNOWN, "captcha")
    assert world.applications() == {FIRST: "unknown"}


@pytest.mark.parametrize("outcome", ["applied", "failed", "unknown"])
def test_owner_outcomes(world, outcome):
    world.open()
    assert world.svc.record_outcome(world.item().id, outcome, "note").state == outcome
    assert world.applications() == {FIRST: outcome}


def test_failed_then_retried_then_applied_keeps_one_application(world):
    world.open()
    world.svc.record_outcome(world.item().id, "failed")
    assert world.svc.retry(world.item().id).state == S.PREPARED
    assert world.open().state == S.READY
    world.look(PageSignal.CONFIRMED, "Thank you")
    assert world.applications()[FIRST] == "applied"
    assert len(world.applications()) == 1


def test_validation_error_then_resubmission(world):
    world.open()
    world.look(PageSignal.VALIDATION_ERROR, "Phone is required")
    assert world.item().state == S.FAILED
    world.look(PageSignal.CONFIRMED, "Thank you")
    assert world.item().state == S.APPLIED
    assert world.applications()[FIRST] == "applied"


def test_nothing_is_opened_over_a_watched_failed_page(world):
    world.open()
    world.look(PageSignal.VALIDATION_ERROR, "bad")
    second = world.item("job2").id
    for call in (lambda: world.svc.open(second), world.svc.open_next):
        with pytest.raises(QueueError, match="item_awaiting_owner"):
            call()
    world.svc._approved.append(second)
    world.svc.run_once()
    assert world.item("job2").state == S.PREPARED
    assert list(world.svc._approved) == [second]          # kept for later
    world.svc.dismiss(world.item().id)                    # the owner gives it up
    assert world.svc.open(second).state == S.PREPARING


def test_an_owner_declared_failure_frees_the_browser(world):
    world.open()
    world.svc.record_outcome(world.item().id, "failed")
    assert world.svc.open(world.item("job2").id).state == S.PREPARING


def test_retrying_the_watched_failed_item_reopens_it(world):
    world.open()
    world.look(PageSignal.VALIDATION_ERROR, "bad")
    world.svc.retry(world.item().id)
    assert world.open().state == S.READY


def test_a_posting_applied_by_hand_is_skipped_and_dismissed(world):
    world.svc.applications.create_manual(
        job_title="Role 0", company="Example", platform="greenhouse", external_id=FIRST)
    with pytest.raises(InvalidTransition):
        world.svc.open(world.item().id)
    assert world.svc.open_next().external_id != FIRST
    world.svc.refresh()
    assert (world.item().state, world.item().reason_code) == (S.DISMISSED,
                                                              "applied_by_hand")


def test_hand_entry_while_the_form_is_open_keeps_one_application(world):
    world.open()
    world.svc.applications.create_manual(
        job_title="Role 0", company="Example", platform="greenhouse", external_id=FIRST)
    world.look(PageSignal.CONFIRMED, "Thank you")
    assert world.item().state == S.APPLIED
    assert world.applications() == {FIRST: "applied"}


def test_dismissed_posting_that_returns_is_restored(world):
    item = world.item()
    world.postings.set_decision(item.posting_id, "dismissed")
    world.svc.refresh()
    assert world.item().state == S.DISMISSED
    world.postings.set_decision(item.posting_id, "none")
    world.svc.refresh()
    assert world.item().state == S.PREPARED


def test_dismissed_item_with_evidence_is_never_restored(world):
    item = world.item()
    world.svc.evidence.add_owner_statement(queue_id=item.id)
    world.svc.store.transition(item.id, S.DISMISSED, reason_code="posting_closed")
    assert world.svc.refresh() == 0                       # and does not raise
    assert world.item().state == S.DISMISSED
    with pytest.raises(InvalidTransition):
        world.svc.retry(item.id)


# -- legal texts and closed browser -------------------------------------------

def test_legal_texts_are_asked_about_per_employer(world):
    world.open()
    request = world.preparer.requests[0]
    assert not request.is_approved("I agree.")
    legal = LegalApprovals(world.path, EventBus())
    record = legal.list_all("pending")[0]
    assert record.employer == "Example"
    legal.approve(record.id, record.text_hash)
    assert request.is_approved("I agree.")


def test_browser_closed(world):
    world.open()
    world.browser.fail = BrowserClosed("closed")
    world.svc.run_once()
    assert (world.item().state, world.item().reason_code) == (S.UNKNOWN, "page_closed")


# -- restarts and crashes -----------------------------------------------------

@pytest.mark.parametrize("stage, expected, applications", [
    ("preparing", S.PREPARED, {}),
    ("ready", S.UNKNOWN, {FIRST: "unknown"}),
    ("submitted", S.UNKNOWN, {FIRST: "unknown"}),
])
def test_restart(world, stage, expected, applications):
    world.svc.open(world.item().id)
    if stage != "preparing":
        world.svc.run_once()
    if stage == "submitted":
        world.svc.mark_submitted(world.item().id)
    world.svc = world.service()
    world.svc.recover()
    assert world.item().state == expected
    assert world.applications() == applications


def crash(*args, **kwargs):
    raise KeyboardInterrupt          # nothing in the service catches this


@pytest.mark.parametrize("where", ["mark_applied", "create_from_queue"])
@pytest.mark.parametrize("how", ["confirmation", "statement"])
def test_crash_after_saving_evidence_recovers_as_applied(world, how, where):
    world.open()
    target = world.svc.store if where == "mark_applied" else world.svc.applications
    setattr(target, where, crash)
    with pytest.raises(KeyboardInterrupt):
        if how == "confirmation":
            world.look(PageSignal.CONFIRMED, "Thank you")
        else:
            world.svc.record_outcome(world.item().id, "applied")
    assert world.item().state != S.APPLIED

    world.svc = world.service()
    world.svc.recover()
    item = world.item()
    assert item.state == S.APPLIED and item.application_id
    assert world.applications() == {FIRST: "applied"}
    assert world.decision() == "applied"
    world.svc = world.service()
    world.svc.recover()                                   # repeatable
    assert world.applications() == {FIRST: "applied"}


@pytest.mark.parametrize("action", ["release", "dismiss", "reopen"])
def test_confirmation_racing_the_owner_is_still_recorded(world, action):
    world.open()
    item_id = world.item().id
    run = world.browser.run

    def meanwhile(fn, **kwargs):
        result = run(fn, **kwargs)
        world.browser.run = run
        if action == "dismiss":
            world.svc.dismiss(item_id)
        else:
            world.svc.release(item_id)
        if action == "reopen":
            # Evidence is already saved, so the store itself refuses.
            with pytest.raises(InvalidTransition):
                world.svc.open(item_id)
        return result

    world.browser.run = meanwhile
    world.look(PageSignal.CONFIRMED, "Thank you")
    assert world.item().state == S.DISMISSED
    assert world.applications() == {FIRST: "applied"}
    assert world.decision() == "applied"
    world.svc.refresh()
    assert world.item().state == S.DISMISSED


def test_reopened_item_that_was_confirmed_is_not_filled_again(world):
    item_id = world.item().id
    world.svc.open(item_id)
    world.svc.evidence.add_owner_statement(queue_id=item_id)
    world.svc.run_once()
    assert world.preparer.requests == []
    assert world.item().state == S.DISMISSED
    assert world.applications() == {FIRST: "applied"}


def test_evidence_left_on_a_prepared_item_is_honoured_at_start(world):
    world.svc.evidence.add_owner_statement(queue_id=world.item().id)
    world.svc.recover()
    assert world.item().state == S.DISMISSED
    assert world.applications() == {FIRST: "applied"}


def test_one_broken_row_does_not_stop_recovery(world):
    world.svc.open(world.item().id)
    world.svc.run_once()

    def broken(queue_id):
        raise NotFound("x")

    world.svc = world.service()
    world.svc.evidence.for_queue = broken
    world.svc.recover()
    assert world.item().state == S.UNKNOWN


# -- with the real preparer ---------------------------------------------------

def test_real_preparer_fills_the_form_and_the_queue_records_the_result(
        tmp_path, browser_page, monkeypatch):
    monkeypatch.setattr(greenhouse, "classify_category", lambda label, text, kind: kind)
    preparer = greenhouse.create_preparer()
    preparer.action_timeout_ms = preparer.option_timeout_ms = 15_000
    preparer.settle_timeout_ms = 10_000
    world = World(tmp_path, preparer=preparer)
    world.stored = Stored(FIGMA_ANSWERS)
    world.questions = _listed("job_questions_figma")
    world.browser.page = browser_page
    served = Served(browser_page, scripted_page(REVEAL_RACE))
    world.svc.refresh()

    item = world.open(auto_advance=False)

    assert (item.state, item.reason_code) == (S.READY, None), item.reason_detail
    assert browser_page.url == URL
    served.assert_never_submitted()
    world.look(PageSignal.CONFIRMED, "Thank you")
    assert world.item().state == S.APPLIED
