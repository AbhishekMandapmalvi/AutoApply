"""Apply-queue orchestrator (#160), against fakes of the SAD protocols.

No browser, network or database: every collaborator is a fake, and the queue
thread is driven by hand with ``run_once`` and a fake clock.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from answers.models import FieldType, Question
from answers.resume_file import ResumeError, ResumeNotSet
from applyflow.browser_session import BrowserClosed, BrowserError
from applyflow.gate import create_gate
from applyflow.models import (
    ACTIVE_STATES,
    Detection,
    Evidence,
    EvidenceKind,
    GateDecision,
    ItemState,
    NewQueueItem,
    PageSignal,
    PrepareOutcome,
    PrepareResult,
    QueueItem,
)
from applyflow.queue_service import LAPSE_SECONDS, QueueError, QueueService
from applyflow.states import EvidenceRequired, InvalidTransition
from core.clock import FakeClock
from core.events import EventBus
from core.request_guard import BlockedAddress, ChallengeBlocked
from db.applications_store import AlreadyApplied
from db.errors import NotFound

S = ItemState

# SAD section 3
TRANSITIONS = {
    S.PREPARED: {S.PREPARING, S.DISMISSED},
    S.PREPARING: {S.READY, S.FAILED, S.PREPARED},
    S.READY: {S.SUBMITTED, S.PREPARED, S.FAILED, S.UNKNOWN, S.DISMISSED},
    S.SUBMITTED: {S.APPLIED, S.FAILED, S.UNKNOWN},
    S.UNKNOWN: {S.APPLIED, S.FAILED, S.PREPARED, S.DISMISSED},
    S.FAILED: {S.APPLIED, S.PREPARED, S.DISMISSED},
    S.NEEDS_SIGNIN: {S.PREPARED, S.DISMISSED},
    S.DISMISSED: {S.PREPARED},
    S.APPLIED: set(),
}


class FakeStore:
    def __init__(self):
        self.items: dict[int, QueueItem] = {}
        self.proofs: dict[int, int] = {}          # evidence id -> queue id

    def enqueue(self, new: NewQueueItem):
        for item in self.items.values():
            if (item.platform, item.board_id, item.external_id) == (
                    new.platform, new.board_id, new.external_id):
                return item, False
        item = QueueItem(**vars(new), id=len(self.items) + 1)
        self.items[item.id] = item
        return item, True

    def get(self, item_id):
        if item_id not in self.items:
            raise NotFound(str(item_id))
        return self.items[item_id]

    def list_items(self, states=None):
        return [i for i in self.items.values() if states is None or i.state in states]

    def active(self):
        return next(iter(self.list_items(ACTIVE_STATES)), None)

    def next_prepared(self, wanted=None, rank=None):
        return next((i for i in self.list_items([S.PREPARED])
                     if wanted is None or wanted(i)), None)

    def counts(self):
        return {str(s): len(self.list_items([s])) for s in S}

    def transition(self, item_id, new, *, reason_code=None, reason_detail=None,
                   unfilled=None, human_check=None, submitted_by=None):
        item = self.get(item_id)
        if new == S.APPLIED:
            raise EvidenceRequired()
        return self._set(item, new, reason_code=reason_code, reason_detail=reason_detail,
                         unfilled=item.unfilled if unfilled is None else tuple(unfilled),
                         human_check=human_check,
                         submitted_by=submitted_by or item.submitted_by,
                         attempts=item.attempts + (new == S.PREPARING))

    def _set(self, item, new, **fields):
        if new not in TRANSITIONS[item.state]:
            raise InvalidTransition(f"{item.state} -> {new}")
        if new in ACTIVE_STATES and self.active() not in (None, item):
            raise InvalidTransition("a second active item")
        self.items[item.id] = replace(item, state=new, **fields)
        return self.items[item.id]

    def mark_applied(self, item_id, evidence_id, application_id):
        if self.proofs.get(evidence_id) != item_id:
            raise EvidenceRequired()
        return self._set(self.get(item_id), S.APPLIED, application_id=application_id)

    def recover(self):
        changed = 0
        for item in self.list_items(ACTIVE_STATES):
            new = S.PREPARED if item.state == S.PREPARING else S.UNKNOWN
            self._set(item, new, reason_code=None if new == S.PREPARED else "restarted")
            changed += 1
        return changed


class FakeEvidence:
    def __init__(self, store):
        self.store = store
        self.rows: dict[int, Evidence] = {}
        self.fail = None

    def _add(self, queue_id, kind, **fields):
        row = Evidence(id=len(self.rows) + 1, queue_id=queue_id, application_id=None,
                       kind=kind, confirmation_text=fields.get("text"),
                       screenshot_path=fields.get("path"), url=fields.get("url"),
                       note=fields.get("note"), captured_at="2026-01-01T00:00:00Z")
        self.rows[row.id] = row
        self.store.proofs[row.id] = queue_id
        return row

    def capture(self, page, queue_id, detection):
        if self.fail:
            raise self.fail
        return self._add(queue_id, EvidenceKind.CONFIRMATION, text=detection.text,
                         url=detection.url, path=f"evidence/{queue_id}/shot.png")

    def add_owner_statement(self, *, queue_id=None, application_id=None, note=None):
        return self._add(queue_id, EvidenceKind.OWNER_STATEMENT, note=note)

    def get(self, evidence_id):
        if evidence_id not in self.rows:
            raise NotFound(str(evidence_id))
        return self.rows[evidence_id]

    def for_queue(self, queue_id):
        return [r for r in self.rows.values() if r.queue_id == queue_id]

    def link_application(self, evidence_id, application_id):
        self.rows[evidence_id] = replace(self.rows[evidence_id],
                                         application_id=application_id)


class FakeApplications:
    def __init__(self):
        self.statuses: dict[str, str] = {}        # external_id -> status
        self.already = False

    def is_applied(self, platform, external_id):
        return self.statuses.get(external_id) == "applied"

    def create_from_queue(self, item, status, resume_path):
        if self.already:
            raise AlreadyApplied()
        self.statuses[item.external_id] = status
        return item.id + 100


class FakePostings:
    def __init__(self):
        self.rows = {}

    def add(self, row_id, *, platform="greenhouse", closed_at=None, decision="none"):
        record = SimpleNamespace(
            platform=platform, board_id="acme", posting_id=f"job{row_id}",
            title=f"Role {row_id}", apply_url=f"https://example.test/{row_id}",
            updated_at=None)
        self.rows[row_id] = SimpleNamespace(
            id=row_id, company_id=7, company_name="Acme", record=record,
            closed_at=closed_at, decision=decision, matches=True, fits=True, first_seen_at="t",
            score=80)

    def get(self, posting_id):
        if posting_id not in self.rows:
            raise NotFound(str(posting_id))
        return self.rows[posting_id]

    def list_actionable(self):
        return [p for p in self.rows.values()
                if p.closed_at is None and p.decision == "none" and p.matches]

    def set_decision(self, posting_id, decision):
        self.get(posting_id).decision = decision
        return self.rows[posting_id]


class FakeBrowser:
    def __init__(self):
        self.page = object()
        self.fail: Exception | None = None
        self.reopen: list[bool] = []

    def run(self, fn, *, timeout=120.0, reopen=True):
        self.reopen.append(reopen)
        if self.fail:
            raise self.fail
        return fn(self.page)


class FakeGuard:
    def __init__(self):
        self.refused: set[str] = set()
        self.error: Exception | None = None
        self.waited: list[str] = []

    def check(self, url):
        if self.error:
            raise self.error
        return SimpleNamespace(allowed=url not in self.refused)

    def wait_turn(self, url):
        self.waited.append(url)


class FakePreparer:
    platform = "greenhouse"

    def __init__(self):
        self.result = PrepareResult(PrepareOutcome.READY, filled=("first_name",))
        self.fail: Exception | None = None
        self.requests = []

    def form_urls(self, item):
        return [f"https://boards.test/{item.external_id}", item.apply_url]

    def prepare(self, page, request):
        self.requests.append(request)
        if self.fail:
            raise self.fail
        return self.result


class FakeDetector:
    def __init__(self):
        self.signal = PageSignal.FORM_OPEN
        self.text = ""
        self.url = "https://example.test/done"
        self.fail: Exception | None = None

    def classify(self, page, platform):
        if self.fail:
            raise self.fail
        return Detection(self.signal, self.text, self.url)


class FakeResume:
    def __init__(self, path):
        self.file = path
        self.fail: Exception | None = None

    def path(self):
        if self.fail:
            raise self.fail
        return self.file


def watched(postings, company_id, **over):
    """The company of the fake postings, on the board its posting came from."""
    record = next(p.record for p in postings.list_actionable() if p.company_id == company_id)
    return SimpleNamespace(**{"unattended_submit": True, "board_unconfirmed": False,
                              "platform": record.platform, "board_id": record.board_id, **over})


def build(tmp_path, **overrides):
    """A QueueService over fakes, with three complete postings not yet queued."""
    store = FakeStore()
    postings = FakePostings()
    for row_id in (1, 2, 3):
        postings.add(row_id)
    coverage = {i: SimpleNamespace(status="complete", legal_pending=()) for i in (1, 2, 3)}
    parts = {
        "store": store,
        "postings": postings,
        "watchlist": SimpleNamespace(get=lambda i: watched(postings, i)),
        "coverage": SimpleNamespace(resolve=lambda q, company, form=(): (q.field_name, company)),
        "coverage_store": SimpleNamespace(rows=coverage, get=coverage.get,
                                          get_questions=lambda i, v: None),
        "legal": SimpleNamespace(require=lambda company, text: SimpleNamespace(
            status="approved" if text == "ok" else "pending")),
        "resume": FakeResume(tmp_path / "resume.pdf"),
        "applications": FakeApplications(),
        "evidence": FakeEvidence(store),
        "detector": FakeDetector(),
        "browser": FakeBrowser(),
        "guard": FakeGuard(),
        "preparers": {"greenhouse": FakePreparer()},
        "gate": create_gate(),
        "bus": EventBus(),
        "clock": FakeClock(),
    }
    parts.update(overrides)
    return QueueService(**parts)


@pytest.fixture
def svc(tmp_path):
    service = build(tmp_path)
    assert service.refresh() == 3
    service.bus.drain()
    return service


def state(svc, item_id=1):
    return svc.store.get(item_id).state


def reason(svc, item_id=1):
    return svc.store.get(item_id).reason_code


def preparer(svc):
    return svc.preparers["greenhouse"]


def ready(svc, **kwargs):
    svc.open(1, **kwargs)
    svc.run_once()
    assert state(svc) == S.READY


def look(svc, signal, text=""):
    svc.detector.signal, svc.detector.text = signal, text
    svc.run_once()


# -- refresh ------------------------------------------------------------------

def test_refresh_is_idempotent_and_skips_what_cannot_be_prepared(tmp_path):
    svc = build(tmp_path)
    svc.postings.add(4)                                            # questions not read
    svc.coverage_store.rows[4] = SimpleNamespace(status="unknown", legal_pending=())
    svc.postings.add(5)                                            # no coverage
    svc.coverage_store.rows[2] = SimpleNamespace(status="gaps", legal_pending=())
    svc.applications.statuses["job3"] = "applied"
    assert svc.refresh() == 1
    assert svc.bus.drain() == [
        ("queue_updated", {"id": None, "state": None, "reason_code": None})]
    assert svc.refresh() == 0
    assert svc.bus.drain() == []


def test_a_platform_the_app_does_not_fill_goes_to_the_owners_browser(tmp_path):
    svc = build(tmp_path)
    svc.postings.rows.clear()
    svc.postings.add(4, platform="lever")
    svc.coverage_store.rows[4] = SimpleNamespace(status="unknown", legal_pending=())
    assert svc.refresh() == 1
    with pytest.raises(QueueError, match="queue_empty"):
        svc.open_next()
    with pytest.raises(QueueError, match="unsupported_platform"):
        svc.open(1)
    assert svc.applied_in_own_browser(1).state == S.DISMISSED
    assert svc.applications.statuses["job4"] == "applied"


@pytest.mark.parametrize("change, expected", [
    (lambda s: setattr(s.postings.rows[1], "closed_at", "t"), "posting_closed"),
    (lambda s: setattr(s.postings.rows[1], "matches", False), "posting_unmatched"),
    (lambda s: setattr(s.postings.rows[1], "fits", False), "posting_filtered"),
    (lambda s: setattr(s.postings.rows[1], "decision", "dismissed"), "posting_dismissed"),
    (lambda s: setattr(s.postings.rows[1], "decision", "applied"), "applied_by_hand"),
    (lambda s: s.applications.statuses.update(job1="applied"), "applied_by_hand"),
])
def test_refresh_dismisses_stale_items(svc, change, expected):
    change(svc)
    svc.refresh()
    assert (state(svc), reason(svc)) == (S.DISMISSED, expected)


def test_refresh_restores_a_posting_that_came_back(svc):
    svc.postings.rows[1].closed_at = "t"
    svc.refresh()
    svc.postings.rows[1].closed_at = None
    svc.refresh()
    assert state(svc) == S.PREPARED
    svc.dismiss(2)                                    # by the owner: stays dismissed
    svc.refresh()
    assert state(svc, 2) == S.DISMISSED


# -- opening ------------------------------------------------------------------

def test_open_returns_at_once_and_the_thread_fills_the_form(svc):
    item = svc.open(1)
    assert item.state == S.PREPARING and item.attempts == 1
    assert svc.browser.reopen == []                   # nothing ran on this thread
    svc.run_once()
    request = preparer(svc).requests[0]
    assert request.url == "https://boards.test/job1"
    assert svc.guard.waited == [request.url]
    assert request.is_approved("ok") and not request.is_approved("new text")
    assert request.is_allowed("https://boards.test/x")
    assert request.resolve(Question("q", "Q", FieldType.TEXT, True)) == ("q", "Acme")
    assert state(svc) == S.READY and reason(svc) is None
    assert [p["state"] for _, p in svc.bus.drain()] == ["preparing", "ready"]


def test_open_refusals(svc):
    with pytest.raises(NotFound):
        svc.open(99)
    svc.resume.fail = ResumeNotSet()
    with pytest.raises(ResumeError):
        svc.open(1)
    assert state(svc) == S.PREPARED
    svc.resume.fail = None
    svc.open(1)
    with pytest.raises(QueueError, match="queue_busy"):
        svc.open_next()
    svc.run_once()
    with pytest.raises(QueueError, match="item_awaiting_owner"):
        svc.open(2)
    with pytest.raises(InvalidTransition):
        svc.open(1)
    svc.preparers = {}
    with pytest.raises(QueueError, match="unsupported_platform"):
        svc.open(2)


def test_open_next_takes_the_oldest_then_reports_empty(tmp_path):
    svc = build(tmp_path)
    with pytest.raises(QueueError, match="queue_empty"):
        svc.open_next()
    svc.refresh()
    assert svc.open_next().id == 1


def test_guard_refusal_of_the_first_address_uses_the_next(svc):
    svc.guard.refused = {"https://boards.test/job1"}
    ready(svc)
    assert preparer(svc).requests[0].url == "https://example.test/1"


def test_guard_refusal_of_every_address_opens_nothing(svc):
    svc.guard.refused = {"https://boards.test/job1", "https://example.test/1"}
    svc.open(1)
    svc.run_once()
    assert (state(svc), reason(svc)) == (S.FAILED, "disallowed_by_rules")
    assert svc.browser.reopen == [] and preparer(svc).requests == []
    assert svc.applications.statuses["job1"] == "failed"


def test_guard_errors_while_checking_count_as_refusal(svc):
    svc.guard.error = BlockedAddress("no")
    svc.open(1)
    svc.run_once()
    assert reason(svc) == "disallowed_by_rules"


@pytest.mark.parametrize("error, code", [
    (ChallengeBlocked("check"), "challenge_page"),
    (BrowserClosed("gone"), "page_closed"),
    (BrowserError("no browser"), "browser_unavailable"),
    (RuntimeError("Jane Doe"), "prepare_failed"),
])
def test_preparation_failures(svc, error, code):
    preparer(svc).fail = error
    svc.open(1)
    svc.run_once()
    assert (state(svc), reason(svc)) == (S.FAILED, code)
    assert "Jane" not in (svc.store.get(1).reason_detail or "")


def test_incomplete_form_waits_for_the_owner(svc):
    preparer(svc).result = PrepareResult(
        PrepareOutcome.INCOMPLETE,
        unfilled_required=(Question("q1", "Why us?", FieldType.TEXT, True),))
    ready(svc)
    assert reason(svc) == "incomplete"
    assert svc.store.get(1).unfilled == ({"field_name": "q1", "label": "Why us?"},)


@pytest.mark.parametrize("named, found, expected", [
    ("recaptcha", None, "recaptcha"),
    (None, lambda page: "hcaptcha", "hcaptcha"),
    (None, None, "unknown"),
])
def test_human_check_is_left_for_the_owner(tmp_path, named, found, expected):
    svc = build(tmp_path, human_check=found)
    svc.refresh()
    preparer(svc).result = PrepareResult(PrepareOutcome.HUMAN_CHECK, human_check=named)
    ready(svc)
    assert reason(svc) == "human_check"
    assert svc.store.get(1).human_check == expected


def test_preparer_reports_failure(svc):
    preparer(svc).result = PrepareResult(PrepareOutcome.FAILED,
                                         reason_code="disallowed_by_rules")
    svc.open(1)
    svc.run_once()
    assert (state(svc), reason(svc)) == (S.FAILED, "disallowed_by_rules")


# -- watching -----------------------------------------------------------------

def test_confirmation_records_evidence_and_opens_the_next(svc):
    ready(svc)
    look(svc, PageSignal.FORM_OPEN)
    assert state(svc) == S.READY
    look(svc, PageSignal.CONFIRMED, "Thank you")
    item = svc.store.get(1)
    assert item.state == S.APPLIED and item.submitted_by == "owner"
    assert item.application_id == 101
    assert svc.evidence.rows[1].application_id == 101
    assert svc.postings.rows[1].decision == "applied"
    assert state(svc, 2) == S.PREPARING
    assert svc.browser.reopen[1:] == [False, False]   # watching never reopens


def test_no_auto_advance(svc):
    ready(svc, auto_advance=False)
    look(svc, PageSignal.CONFIRMED, "Thank you")
    assert state(svc) == S.APPLIED and state(svc, 2) == S.PREPARED


def test_advance_stops_quietly_without_a_resume(svc):
    ready(svc)
    svc.resume.fail = ResumeNotSet()
    look(svc, PageSignal.CONFIRMED, "Thank you")
    assert state(svc) == S.APPLIED and state(svc, 2) == S.PREPARED


def test_no_confirmation_is_unknown_after_thirty_seconds(svc):
    ready(svc)
    look(svc, PageSignal.FORM_GONE)
    svc.clock.advance(LAPSE_SECONDS - 1)
    look(svc, PageSignal.FORM_GONE)
    assert state(svc) == S.READY
    svc.clock.advance(1)
    look(svc, PageSignal.FORM_GONE)
    assert (state(svc), reason(svc)) == (S.UNKNOWN, "no_confirmation")
    assert svc.applications.statuses["job1"] == "unknown"
    assert svc.evidence.rows == {}


def test_a_form_that_returns_resets_the_clock(svc):
    ready(svc)
    look(svc, PageSignal.FORM_GONE)
    svc.clock.advance(LAPSE_SECONDS)
    look(svc, PageSignal.FORM_OPEN)
    look(svc, PageSignal.FORM_GONE)
    assert state(svc) == S.READY


def test_validation_error_then_the_owner_fixes_it(svc):
    ready(svc)
    look(svc, PageSignal.VALIDATION_ERROR, "Phone is required")
    item = svc.store.get(1)
    assert (item.state, item.reason_code) == (S.FAILED, "validation_error")
    assert item.reason_detail == "Phone is required"
    look(svc, PageSignal.VALIDATION_ERROR, "Phone is required")
    look(svc, PageSignal.CONFIRMED, "Thank you")
    assert state(svc) == S.APPLIED


def test_form_closing_after_a_validation_error_stays_failed(svc):
    ready(svc)
    look(svc, PageSignal.VALIDATION_ERROR, "bad")
    look(svc, PageSignal.FORM_GONE)
    svc.clock.advance(LAPSE_SECONDS)
    look(svc, PageSignal.FORM_GONE)
    assert state(svc) == S.FAILED
    looks = len(svc.browser.reopen)
    svc.run_once()
    assert len(svc.browser.reopen) == looks           # no longer watched


@pytest.mark.parametrize("submitted", [False, True])
def test_closing_the_browser_leaves_the_result_unknown(svc, submitted):
    ready(svc)
    if submitted:
        svc.mark_submitted(1)
    svc.browser.fail = BrowserClosed("closed")
    svc.run_once()
    assert (state(svc), reason(svc)) == (S.UNKNOWN, "page_closed")


def test_closing_the_browser_after_a_failure_keeps_it_failed(svc):
    ready(svc)
    look(svc, PageSignal.VALIDATION_ERROR, "bad")
    svc.browser.fail = BrowserClosed("closed")
    svc.run_once()
    assert state(svc) == S.FAILED


@pytest.mark.parametrize("part", ["detector", "evidence"])
def test_a_lasting_read_failure_is_never_applied(svc, part):
    ready(svc)
    svc.detector.signal, svc.detector.text = PageSignal.CONFIRMED, "Thank you"
    getattr(svc, part).fail = OSError("disk")
    svc.run_once()
    assert state(svc) == S.READY
    svc.clock.advance(LAPSE_SECONDS)
    svc.run_once()
    assert (state(svc), reason(svc)) == (S.UNKNOWN, "no_confirmation")


def test_released_item_is_no_longer_watched(svc):
    ready(svc)
    svc.release(1)
    look(svc, PageSignal.CONFIRMED, "Thank you")
    assert state(svc) == S.PREPARED and svc.evidence.rows == {}


def test_confirmation_arriving_after_a_release_still_counts(svc):
    ready(svc)
    original = svc.browser.run

    def release_meanwhile(fn, **kwargs):
        result = original(fn, **kwargs)
        svc.release(1)
        return result

    svc.browser.run = release_meanwhile
    look(svc, PageSignal.CONFIRMED, "Thank you")
    assert (state(svc), reason(svc)) == (S.DISMISSED, "applied_by_hand")
    assert svc.applications.statuses["job1"] == "applied"


# -- owner actions ------------------------------------------------------------

@pytest.mark.parametrize("outcome", ["applied", "failed", "unknown"])
def test_record_outcome_from_ready(svc, outcome):
    ready(svc)
    item = svc.record_outcome(1, outcome, "note")
    assert item.state == outcome and item.submitted_by == "owner"
    assert svc.applications.statuses["job1"] == outcome
    kinds = [e.kind for e in svc.evidence.for_queue(1)]
    assert kinds == ([EvidenceKind.OWNER_STATEMENT] if outcome == "applied" else [])


def test_record_outcome_rules(svc):
    with pytest.raises(InvalidTransition):
        svc.record_outcome(1, "applied")              # never opened
    with pytest.raises(ValueError):
        svc.record_outcome(1, "dismissed")
    ready(svc)
    svc.record_outcome(1, "failed")
    for again in ("failed", "unknown"):
        with pytest.raises(InvalidTransition):
            svc.record_outcome(1, again)
    assert svc.evidence.rows == {}
    assert svc.record_outcome(1, "applied").state == S.APPLIED


def test_outcome_applied_when_already_entered_by_hand(svc):
    ready(svc)
    svc.applications.already = True
    item = svc.record_outcome(1, "applied")
    assert item.state == S.APPLIED and item.application_id is None


def test_outcome_without_a_posting_or_resume(svc):
    ready(svc)
    del svc.postings.rows[1]
    svc.resume.fail = ResumeNotSet()
    assert svc.record_outcome(1, "applied").state == S.APPLIED


def _recorded_resume(svc, monkeypatch):
    """The resume of each application recorded from now on."""
    seen, original = [], svc.applications.create_from_queue

    def record(item, status, resume_path):
        seen.append(resume_path)
        return original(item, status, resume_path)

    monkeypatch.setattr(svc.applications, "create_from_queue", record)
    return seen


def test_the_attached_resume_is_recorded_after_a_new_upload(svc, monkeypatch, tmp_path):
    seen = _recorded_resume(svc, monkeypatch)
    ready(svc)
    assert preparer(svc).requests[-1].resume_path == tmp_path / "resume.pdf"
    svc.resume.file = tmp_path / "newer.pdf"
    svc.record_outcome(1, "applied")
    assert seen == [str(tmp_path / "resume.pdf")]


def test_a_form_given_back_no_longer_decides_the_recorded_resume(svc, monkeypatch, tmp_path):
    seen = _recorded_resume(svc, monkeypatch)
    ready(svc)
    svc.release(1)
    svc.resume.file = tmp_path / "newer.pdf"
    svc.applied_in_own_browser(1)
    assert seen == [str(tmp_path / "newer.pdf")]


def test_move_rules(svc):
    with pytest.raises(InvalidTransition):
        svc.release(1)
    with pytest.raises(InvalidTransition):
        svc.mark_submitted(1)
    with pytest.raises(InvalidTransition):
        svc.retry(1)
    assert svc.dismiss(1).state == S.DISMISSED
    assert svc.retry(1).state == S.PREPARED


# -- restart and shutdown -----------------------------------------------------

@pytest.mark.parametrize("stage, expected, application", [
    ("preparing", S.PREPARED, None),
    ("ready", S.UNKNOWN, "unknown"),
    ("submitted", S.UNKNOWN, "unknown"),
])
def test_restart_midway(svc, tmp_path, stage, expected, application):
    svc.open(1)
    if stage != "preparing":
        svc.run_once()
    if stage == "submitted":
        svc.mark_submitted(1)
    restarted = build(tmp_path, store=svc.store, applications=svc.applications)
    restarted.recover()
    assert state(restarted) == expected
    assert svc.applications.statuses.get("job1") == application
    restarted.run_once()                              # nothing is resumed by itself
    assert restarted.browser.reopen == []


def test_stop_during_preparation_leaves_the_item_for_recovery(svc):
    def closed(page, request):
        svc.stop()
        raise BrowserClosed("shutting down")

    preparer(svc).prepare = closed
    svc.open(1)
    svc.run_once()
    assert state(svc) == S.PREPARING
    svc.run_once()


def test_browser_closed_during_shutdown_is_not_recorded(svc):
    ready(svc)

    def closing(fn, **kwargs):
        svc.stop()
        raise BrowserClosed("shutting down")

    svc.browser.run = closing
    svc.run_once()
    assert state(svc) == S.READY


def test_thread_starts_once_processes_and_stops(tmp_path, monkeypatch):
    monkeypatch.setattr("applyflow.queue_service.POLL_SECONDS", 0.01)
    svc = build(tmp_path)
    svc.refresh()
    svc.start()
    svc.start()
    threads = [t for t in threading.enumerate() if t.name == "apply-queue"]
    assert len(threads) == 1
    svc.open(1, auto_advance=False)
    for _ in range(500):
        if state(svc) == S.READY:
            break
        threads[0].join(0.01)
    assert state(svc) == S.READY
    svc.stop()
    assert not threads[0].is_alive()
    svc.stop()


# -- unattended ---------------------------------------------------------------

class OpenGate:
    def evaluate(self, data):
        return GateDecision(allowed=True)


def test_m3_gate_offers_nothing_unattended(svc):
    assert svc.approval_preview() == ([], [1, 2, 3])
    assert svc.approve_all() == ([], [1, 2, 3])
    svc.run_once()
    assert svc.store.counts()["prepared"] == 3


def test_approved_items_are_opened_one_by_one_and_left_at_submit(svc):
    svc.gate = OpenGate()
    svc.coverage_store.rows[3] = SimpleNamespace(status="gaps", legal_pending=())
    assert svc.approval_preview() == ([1, 2], [3])
    svc.approve_all()
    svc.approve_all()
    svc.run_once()                                    # opens 1
    svc.run_once()                                    # fills it
    svc.run_once()
    assert state(svc) == S.READY and state(svc, 2) == S.PREPARED
    svc.dismiss(1)
    svc.run_once()
    assert state(svc, 2) == S.PREPARING
    assert svc.store.get(1).submitted_by is None


def test_thanks_on_another_page_is_not_proof(svc):
    ready(svc)
    svc.detector.url = "https://mail.example/inbox"
    look(svc, PageSignal.CONFIRMED, "Thank you for applying")
    assert state(svc) == S.READY
    assert svc.evidence.rows == {}
    svc.clock.advance(LAPSE_SECONDS)
    look(svc, PageSignal.CONFIRMED, "Thank you for applying")
    assert (state(svc), reason(svc)) == (S.UNKNOWN, "no_confirmation")


# -- what the owner filled in (#236) --------------------------------------------

def learning(svc, *looks):
    """The page shows `looks`, one per look; the last one stays. Returns what is kept."""
    kept, looks = [], list(looks)
    svc.learn = lambda company, typed: kept.append((company, typed))
    preparer(svc).result = PrepareResult(
        PrepareOutcome.INCOMPLETE,
        typed=lambda: looks.pop(0) if len(looks) > 1 else looks[0])
    ready(svc, auto_advance=False)
    return kept


def test_entries_are_kept_once_the_application_is_confirmed(svc):
    kept = learning(svc, [("q", "dr")], [("q", "draft two")], None)
    for _ in range(3):
        look(svc, PageSignal.FORM_OPEN)
    assert kept == []
    look(svc, PageSignal.CONFIRMED, "Thank you")
    assert state(svc) == S.APPLIED
    assert kept == [(svc.store.get(1).company, [("q", "draft two")])]


def test_entries_are_kept_on_the_owners_statement_after_the_page_closed(svc):
    kept = learning(svc, [("q", "x")])
    look(svc, PageSignal.FORM_OPEN)
    svc.browser.fail = BrowserClosed()
    svc.run_once()
    assert (state(svc), kept) == (S.UNKNOWN, [])
    svc.record_outcome(1, "applied")
    assert len(kept) == 1


def test_entries_of_an_application_not_sent_are_dropped(svc):
    kept = learning(svc, [("q", "x")])
    look(svc, PageSignal.FORM_OPEN)
    svc.dismiss(1)
    svc.retry(1)
    svc.applied_in_own_browser(1)
    assert kept == []


def test_trouble_with_entries_never_undoes_an_application(svc, caplog):
    def fail(company, typed):
        raise RuntimeError("secret value")

    learning(svc, [("q", "x")])
    look(svc, PageSignal.FORM_OPEN)
    svc.learn = fail
    look(svc, PageSignal.CONFIRMED, "Thank you")
    assert state(svc) == S.APPLIED
    assert "secret" not in caplog.text


def test_a_company_can_be_started_with_open_questions(tmp_path):
    svc = build(tmp_path)
    company = svc.postings.get(1).company_name
    for posting_id, gaps in ((1, 1), (2, 3), (3, 2)):
        svc.coverage_store.rows[posting_id] = SimpleNamespace(
            status="gaps", gaps=("g",) * gaps, legal_pending=())
    assert svc.refresh() == 0
    with pytest.raises(QueueError, match="no_job_to_add"):
        svc.add_first("Nobody")

    item = svc.add_first(company)

    assert (item.posting_id, item.state) == (2, S.PREPARED)
    assert svc.add_first(company).id == item.id         # once is enough
    assert svc.refresh() == 0
    assert svc.store.get(item.id).state == S.PREPARED   # the refresh leaves it there
