"""The apply queue orchestrator (SAD 5.7, "Queue thread").

Route handlers call the public methods, which only touch the local database. All
browser and network work runs on one queue thread: it prepares the opened item,
then watches the page until the owner's submission has an outcome.

Nothing here clicks Submit. The owner does.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from answers.models import MatchResult, Question
from answers.resume_file import ResumeError
from applyflow.browser_session import BrowserClosed, BrowserError
from applyflow.employer_page import is_employer_page
from applyflow.models import (
    Detection,
    Evidence,
    GateInput,
    ItemState,
    NewQueueItem,
    PageSignal,
    PrepareOutcome,
    PrepareRequest,
    PrepareResult,
    QueueItem,
)
from applyflow.protocols import FormPreparer, SubmitGate
from applyflow.states import InvalidTransition
from config import settings
from core.clock import Clock
from core.events import EventBus
from core.request_guard import GuardError
from db.applications_store import AlreadyApplied
from db.errors import NotFound

if TYPE_CHECKING:
    from applyflow.browser_session import BrowserSession
    from applyflow.evidence import EvidenceStore
    from applyflow.limits import ApplicationLimits
    from applyflow.referrals import Referrals
    from db.applications_store import ApplicationsStore
    from db.queue_store import QueueStore
    from db.watchlist_store import WatchlistStore

logger = logging.getLogger(__name__)

POLL_SECONDS = 1.0
LAPSE_SECONDS = 30.0             # no form and no confirmation for this long: unknown
PREPARE_TIMEOUT = 180.0
LOOK_TIMEOUT = 30.0
_DETAIL_LIMIT = 2000
_WATCHED = (ItemState.READY, ItemState.SUBMITTED, ItemState.FAILED)
_RETRYABLE = (ItemState.FAILED, ItemState.UNKNOWN, ItemState.DISMISSED)
_OUTCOME_FROM = (ItemState.READY, ItemState.SUBMITTED, ItemState.UNKNOWN, ItemState.FAILED)
_AUTO_DISMISSED = ("posting_closed", "posting_dismissed", "posting_unmatched",
                   "posting_filtered")


class QueueError(Exception):
    """code: queue_empty | queue_busy | item_awaiting_owner | unsupported_platform |
    employer_hosted | company_limit | no_job_to_add | referral_waiting | referral_link"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _NotAllowed(Exception):
    """No form address is allowed by the site's rules."""


@dataclass
class _Watch:
    item_id: int
    auto_advance: bool
    lapsed_since: float | None = None
    typed: Callable[[], list | None] | None = None      # PrepareResult.typed


class QueueService:
    def __init__(
        self, *, store, postings, watchlist, coverage, coverage_store, legal, resume,
        applications, evidence, detector, browser, guard,
        preparers: Mapping[str, FormPreparer], gate: SubmitGate, bus: EventBus,
        clock: Clock,
        human_check: Callable[[object], str | None] | None = None,
        apply_method: Callable[[], str] | None = None,
        app_can_fill: Callable[[str, str], bool] | None = None,
        limits: ApplicationLimits | None = None,
        learn: Callable[[str, Sequence], int] | None = None,
        referrals: Referrals | None = None,
        rank: Callable[[], Mapping[int, int]] | None = None,
    ) -> None:
        self.store: QueueStore = store
        self.postings = postings
        self.watchlist: WatchlistStore = watchlist
        self.coverage = coverage
        self.coverage_store = coverage_store
        self.legal = legal
        self.resume = resume
        self.applications: ApplicationsStore = applications
        self.evidence: EvidenceStore = evidence
        self.detector = detector
        self.browser: BrowserSession = browser
        self.guard = guard
        self.preparers = preparers
        self.gate = gate
        self.bus = bus
        self.clock = clock
        self.human_check = human_check
        # "own_browser" | "app_browser": the owner's choice for the forms the app can fill.
        self.apply_method = apply_method or (lambda: "app_browser")
        # False for a posting whose form the app window cannot fill (platform, address).
        self.app_can_fill = app_can_fill or (lambda platform, url: True)
        self.limits = limits            # employers' application limits (#207)
        # Keeps what the owner filled in, for the company's other jobs (#236).
        self.learn = learn
        self.referrals = referrals      # jobs that wait for a referral, links and names (#256)
        self.rank = rank                # {item id: how well it fits}: which one goes next
        self._typed: dict[int, list[tuple[Any, Any]]] = {}    # item id; memory only
        self._attached: dict[int, Path] = {}    # item id -> resume given to its form
        self._jobs: queue.Queue[tuple[int, bool] | None] = queue.Queue()
        self._approved: deque[int] = deque()
        self._watch: _Watch | None = None
        # Short holds only, never around browser or network work.
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- called by routes and workers (database only) -------------------------

    def refresh(self) -> int:
        """Enqueue actionable postings of a trusted board with no earlier application:
        those with 'complete' coverage; also 'unknown' coverage (the questions cannot
        be read ahead) where the owner applies in their own browser (#203).
        Dismiss prepared items whose posting closed ('posting_closed'), was dismissed
        or applied by hand. Returns added."""
        added = 0
        changed = False
        app_fills = self.apply_method() != "own_browser"        # read from disk once
        with self._lock:
            for posting in self.postings.list_actionable():
                record = posting.record
                platform = str(record.platform)
                filled = app_fills and self._can_fill(platform, record.apply_url)
                ready = ("complete",) if filled else ("complete", "unknown")
                coverage = self.coverage_store.get(posting.id)
                if coverage is None or coverage.status not in ready:
                    continue
                if self.applications.is_applied(platform, record.posting_id):
                    continue
                if not self._board_trusted(posting):
                    continue
                _, created, restored = self._enqueue(posting)
                added += created
                changed = changed or restored
            for item in self.store.list_items([ItemState.PREPARED]):
                reason = self._dismissal_reason(item)
                if reason is None:
                    continue
                try:
                    self.store.transition(item.id, ItemState.DISMISSED, reason_code=reason)
                    changed = True
                except InvalidTransition:
                    logger.info("Queue item %s changed while refreshing", item.id)
        if added or changed:
            logger.info("Queue refreshed: %s added", added)
            self._publish(None)
        return added

    def _enqueue(self, posting) -> tuple[QueueItem, bool, bool]:
        """(item, whether it is new, whether it came back)."""
        record = posting.record
        item, created = self.store.enqueue(NewQueueItem(
            posting_id=posting.id, company_id=posting.company_id,
            platform=str(record.platform), board_id=record.board_id,
            external_id=record.posting_id, company=posting.company_name,
            title=record.title, apply_url=record.apply_url,
        ))
        if (not created and item.state == ItemState.DISMISSED
                and item.reason_code in _AUTO_DISMISSED):
            # The posting came back after the app dismissed the item itself.
            try:
                return self.store.transition(item.id, ItemState.PREPARED, unfilled=()), False, True
            except InvalidTransition as e:
                logger.info("Queue item %s stays dismissed: %s", item.id, e)
        return item, created, False

    def add_first(self, company: str) -> QueueItem:
        """Queue one job of this company although questions are open: the owner answers
        them on the form, which serves the company's other jobs. The job with the most
        open questions, then the best score. QueueError: no_job_to_add."""
        with self._lock:
            waiting = []
            for posting in self.postings.list_actionable():
                coverage = self.coverage_store.get(posting.id)
                if (posting.company_name == company and coverage is not None
                        and coverage.status == "gaps"):
                    waiting.append((-len(coverage.gaps), -posting.score, posting))
            for _, _, posting in sorted(waiting, key=lambda w: w[:2]):
                record = posting.record
                if (self.applications.is_applied(str(record.platform), record.posting_id)
                        or not self._board_trusted(posting)):
                    continue
                item, _, _ = self._enqueue(posting)
                if item.state == ItemState.PREPARED:
                    break
            else:
                raise QueueError("no_job_to_add")
        self._publish(item)
        return item

    def _board_trusted(self, posting) -> bool:
        """The posting is from the company's current board, and that board was not
        merely guessed from the name."""
        try:
            company = self.watchlist.get(posting.company_id)
        except NotFound:
            logger.debug("Company of posting %s no longer exists", posting.id)
            return False
        record = posting.record
        return (not company.board_unconfirmed and company.board_id == record.board_id
                and company.platform == record.platform)

    def open(self, item_id: int, *, auto_advance: bool = True) -> QueueItem:
        """Check state, resume and busy; move to preparing; hand to the queue thread;
        return at once. QueueError, ResumeError, InvalidTransition."""
        with self._lock:
            item = self.store.get(item_id)
            if item.platform not in self.preparers:
                raise QueueError("unsupported_platform")
            if not self.app_can_fill(item.platform, item.apply_url):
                raise QueueError("employer_hosted")
            if self._link(item):
                raise QueueError("referral_link")
            self._check_free(item_id)
            if item.state != ItemState.PREPARED:
                raise InvalidTransition(f"{item.state} -> preparing")
            self.check_limit(item_id)
            self.resume.path()
            item = self.store.transition(item_id, ItemState.PREPARING, unfilled=())
        self._publish(item)
        self._jobs.put((item_id, auto_advance))
        return item

    def open_next(self, *, auto_advance: bool = True) -> QueueItem:
        with self._lock:
            self._check_free(None)
            # Own-browser items are opened by their own button, never from here.
            held = self._holds()
            asked = self._asked()
            item = self.store.next_prepared(
                lambda i: i.id not in held and i.id not in asked and self._uses_app_browser(i),
                self.rank() if self.rank is not None else {})
            if item is None:
                waiting = held and self.store.next_prepared(
                    lambda i: i.id not in asked and self._uses_app_browser(i))
                raise QueueError("company_limit" if waiting else "queue_empty")
            return self.open(item.id, auto_advance=auto_advance)

    def check_limit(self, item_id: int) -> None:
        """Call before leading the owner to a form, in either browser. QueueError."""
        if item_id in self._asked():
            raise QueueError("referral_waiting")
        if item_id in self._holds():
            raise QueueError("company_limit")

    def override_limit(self, item_id: int) -> QueueItem:
        """The owner was warned and goes ahead with this one posting."""
        with self._lock:
            item = self.store.get(item_id)
            if item.state not in (ItemState.PREPARED, ItemState.FAILED, ItemState.UNKNOWN):
                raise InvalidTransition(f"{item.state}: nothing to override")
            item = self.store.set_limit_override(item_id)
        self._publish(item)
        return item

    def release(self, item_id: int) -> QueueItem:        # ready -> prepared
        item = self._move(item_id, ItemState.PREPARED, (ItemState.READY,), unfilled=())
        self._attached.pop(item_id, None)
        return item

    def mark_submitted(self, item_id: int) -> QueueItem:
        with self._lock:
            item = self.store.get(item_id)
            if item.state != ItemState.READY:
                raise InvalidTransition(f"{item.state} -> submitted")
            return self._submitted(item)

    def record_outcome(self, item_id: int, outcome: str, note: str | None = None) -> QueueItem:
        """applied|failed|unknown, from ready, submitted, unknown or failed (via
        submitted when ready). 'applied' records an owner_statement."""
        target = ItemState(outcome)
        if target not in (ItemState.APPLIED, ItemState.FAILED, ItemState.UNKNOWN):
            raise ValueError(f"not an outcome: {outcome}")
        with self._lock:
            item = self.store.get(item_id)
            if (item.state not in _OUTCOME_FROM or item.state == target
                    or (item.state, target) == (ItemState.FAILED, ItemState.UNKNOWN)):
                raise InvalidTransition(f"{item.state} -> {target}")
            item = self._submitted(item)
            # The owner has said how it ended, so the page no longer needs watching
            # and another application may take the browser.
            if self._watch is not None and self._watch.item_id == item_id:
                self._watch = None
            if target == ItemState.APPLIED:
                proof = self.evidence.add_owner_statement(queue_id=item_id, note=note)
                return self._apply(item, proof)
            return self._end(item, target, detail=note)

    def applied_in_own_browser(self, item_id: int, note: str | None = None) -> QueueItem:
        """The owner says they applied outside the app window (#203). An item the app
        never opened is recorded like an application entered by hand: the proof is the
        owner's statement and the item leaves the queue."""
        with self._lock:
            item = self.store.get(item_id)
            if item.state != ItemState.PREPARED:
                return self.record_outcome(item_id, "applied", note)
            self._honour(item, self.evidence.add_owner_statement(queue_id=item_id, note=note))
            return self.store.get(item_id)

    def attached(self, item_id: int, resume: Path) -> None:
        """The resume that the helper extension put into this item's form (#254)."""
        self._attached[item_id] = resume

    def confirmed_in_own_browser(self, item_id: int, text: str, url: str) -> QueueItem:
        """The helper extension saw the site's confirmation in the owner's browser."""
        with self._lock:
            item = self.store.get(item_id)
            if self.applications.is_applied(item.platform, item.external_id):
                raise InvalidTransition(f"{item.state} -> applied")
            self._honour(item, self.evidence.add_confirmation(item_id, text, url))
            return self.store.get(item_id)

    def retry(self, item_id: int) -> QueueItem:          # -> prepared
        item = self._move(item_id, ItemState.PREPARED, _RETRYABLE, unfilled=())
        self._attached.pop(item_id, None)
        return item

    def dismiss(self, item_id: int) -> QueueItem:
        self._typed.pop(item_id, None)
        return self._move(item_id, ItemState.DISMISSED, None)

    def evidence_for(self, item_id: int) -> list[Evidence]:
        self.store.get(item_id)
        return self.evidence.for_queue(item_id)

    def screenshot_path(self, item_id: int, evidence_id: int) -> Path:
        """Only inside the data directory. NotFound."""
        self.store.get(item_id)
        proof = self.evidence.get(evidence_id)
        if proof.queue_id != item_id or not proof.screenshot_path:
            raise NotFound("screenshot")
        data_dir = settings.get_data_dir().resolve()
        path = (data_dir / proof.screenshot_path).resolve()
        if not path.is_relative_to(data_dir) or not path.is_file():
            raise NotFound("screenshot")
        return path

    def approval_preview(self) -> tuple[list[int], list[int]]:
        """(unattended candidates, one click): candidates are prepared items with
        complete coverage and an opted-in company, if the gate can ever allow."""
        unattended: list[int] = []
        one_click: list[int] = []
        possible = self._gate_can_allow()
        held = set(self._holds()) | self._asked()
        for item in self.store.list_items([ItemState.PREPARED]):
            if item.id in held:
                continue
            candidate = (possible and self._opted_in(item)
                         and self._uses_app_browser(item)
                         and self._coverage_complete(item))
            (unattended if candidate else one_click).append(item.id)
        return unattended, one_click

    def approve_all(self) -> tuple[list[int], list[int]]:
        """Same split; candidates are processed one by one on the queue thread."""
        unattended, one_click = self.approval_preview()
        with self._lock:
            self._approved.extend(i for i in unattended if i not in self._approved)
        return unattended, one_click

    # -- queue thread ---------------------------------------------------------

    def start(self) -> None:            # store.recover(), queue + watcher thread
        if self._thread is not None or self._stop.is_set():
            return
        self.recover()
        self._thread = threading.Thread(target=self._loop, name="apply-queue", daemon=True)
        self._thread.start()

    def recover(self) -> None:
        """Restart recovery. An item with saved proof is applied (the crash hit
        between saving it and marking the item); other interrupted submissions get
        an 'unknown' application row."""
        interrupted = self.store.list_items([ItemState.READY, ItemState.SUBMITTED])
        if self.store.recover():
            logger.info("Recovered interrupted queue items")
            self._publish(None)
        for item in self.store.list_items([ItemState.PREPARED, ItemState.UNKNOWN,
                                           ItemState.FAILED, ItemState.DISMISSED]):
            if item.reason_code == "applied_by_hand":
                continue
            try:
                proofs = self.evidence.for_queue(item.id)
                if proofs:
                    with self._lock:
                        self._honour(item, proofs[-1])
            except Exception:
                # One bad row must not stop the server from starting.
                logger.exception("Could not recover queue item %s", item.id)
        for item in interrupted:
            current = self.store.get(item.id)
            if current.state == ItemState.UNKNOWN:
                self._record_application(current, "unknown")

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._jobs.put(None)
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                logger.warning("Queue thread did not stop within %ss", timeout)

    def run_once(self, wait: float = 0.0) -> None:
        """One unit of queue-thread work: prepare an opened item, else look at the
        watched page (after waiting up to `wait` seconds for a new item)."""
        try:
            job = self._jobs.get(timeout=wait) if wait else self._jobs.get_nowait()
        except queue.Empty:
            job = None          # nothing was opened; this tick is for watching
        if self._stop.is_set():
            return
        if job is not None:
            self._prepare(*job)
            return
        if self._watch is not None:
            self._look(self._watch)
        if self._approved:
            self._open_approved()

    def awaits_owner(self) -> bool:
        """True while the open form is filled and only the owner's input is missing."""
        return self._watch is not None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once(wait=POLL_SECONDS)
            except Exception:
                logger.exception("Queue thread step failed")
                self._stop.wait(POLL_SECONDS)

    def _prepare(self, item_id: int, auto_advance: bool) -> None:
        item = self.store.get(item_id)
        if item.state != ItemState.PREPARING:
            return
        self._watch = None
        self._typed.pop(item_id, None)
        self._attached.pop(item_id, None)
        try:
            proofs = self.evidence.for_queue(item_id)
            if proofs:      # confirmed while this item was being reopened
                with self._lock:
                    self._honour(item, proofs[-1])
                return
            result, check = self._fill(item)
            self._settle(item, result, check, auto_advance)
        except _NotAllowed:
            self._fail(item, "disallowed_by_rules")
        except (GuardError, BrowserClosed) as e:
            self._fail(item, e.code)
        except BrowserError as e:
            logger.warning("Browser unavailable for queue item %s: %s", item_id, e)
            self._fail(item, e.code)
        except Exception as e:
            logger.exception("Could not prepare queue item %s", item_id)
            self._fail(item, "prepare_failed", type(e).__name__)

    def _fill(self, item: QueueItem) -> tuple[PrepareResult, str | None]:
        preparer = self.preparers[item.platform]
        url = next((u for u in preparer.form_urls(item) if self._is_allowed(u)), None)
        if url is None:
            raise _NotAllowed
        self.guard.wait_turn(url)
        questions = self._questions(item)
        form = questions.questions if questions else ()
        resume = self.resume.path()
        self._attached[item.id] = resume
        request = PrepareRequest(
            item=item,
            url=url,
            resume_path=resume,
            resolve=lambda question: self.resolve(item, question, form),
            is_approved=lambda text: (
                self.legal.require(item.company, text).status == "approved"),
            is_allowed=self._is_allowed,
            questions=questions,
        )

        def fill(page) -> tuple[PrepareResult, str | None]:
            result = preparer.prepare(page, request)
            check = result.human_check
            if check is None and self.human_check is not None:
                check = self.human_check(page)
            return result, check

        return self.browser.run(fill, timeout=PREPARE_TIMEOUT)

    def _settle(self, item: QueueItem, result: PrepareResult, check: str | None,
                auto_advance: bool) -> None:
        outcome = result.outcome
        if outcome == PrepareOutcome.FAILED:
            self._fail(item, result.reason_code or "prepare_failed", result.reason_detail)
            return
        reason = None
        if outcome == PrepareOutcome.INCOMPLETE:
            reason = "incomplete"
        elif outcome == PrepareOutcome.HUMAN_CHECK:
            reason = "human_check"
            check = check or "unknown"
        unfilled = [{"field_name": q.field_name, "label": q.label}
                    for q in result.unfilled_required]
        item = self.store.transition(item.id, ItemState.READY, reason_code=reason,
                                     unfilled=unfilled, human_check=check)
        self._watch = _Watch(item.id, auto_advance, typed=result.typed)
        self._publish(item)
        logger.info("Queue item %s is ready: %s fields filled, %s left",
                    item.id, len(result.filled), len(unfilled))

    def _look(self, watch: _Watch) -> None:
        """One read-only look at the open page, to learn what the owner's Submit did."""
        try:
            item = self.store.get(watch.item_id)
        except NotFound:
            logger.info("Watched queue item %s no longer exists", watch.item_id)
            self._watch = None
            return
        if item.state not in _WATCHED:
            self._watch = None
            return

        def look(page) -> tuple[Detection, Evidence | None]:
            detection = self.detector.classify(page, item.platform)
            proof = None
            if (detection.signal == PageSignal.CONFIRMED
                    and not is_employer_page(detection.url or "", item)):
                # The owner browsed elsewhere: another page's thanks prove nothing.
                detection = Detection(PageSignal.FORM_GONE, url=detection.url)
            if detection.signal == PageSignal.CONFIRMED:
                proof = self.evidence.capture(page, item.id, detection)
            elif detection.signal != PageSignal.FORM_GONE:
                self._read_typed(watch)
            return detection, proof

        try:
            detection, proof = self.browser.run(look, timeout=LOOK_TIMEOUT, reopen=False)
            if proof is not None:
                self._confirmed(watch, proof)
                return
        except BrowserClosed:
            logger.info("The page of queue item %s was closed", item.id)
            if not self._stop.is_set():
                self._give_up(watch, "page_closed", submitted=False)
            return
        except Exception:
            # Usual while the page is navigating; only a lasting failure counts.
            logger.warning("Could not read the page of queue item %s", item.id,
                           exc_info=True)
            if self._lapsed(watch):
                self._give_up(watch, "no_confirmation")
            return

        if detection.signal == PageSignal.FORM_GONE:
            if self._lapsed(watch):
                self._give_up(watch, "no_confirmation")
            return
        watch.lapsed_since = None
        if detection.signal == PageSignal.VALIDATION_ERROR:
            with self._lock:
                item = self.store.get(watch.item_id)
                if item.state in (ItemState.READY, ItemState.SUBMITTED):
                    self._end(self._submitted(item), ItemState.FAILED,
                              reason="validation_error", detail=detection.text)

    def _read_typed(self, watch: _Watch) -> None:
        """Remember what the owner has filled in so far. Never stops the watching."""
        if watch.typed is None or self.learn is None:
            return
        try:
            typed = watch.typed()
        except Exception as e:
            # The page may be navigating. The message could quote the page: leave it out.
            logger.debug("The owner's entries could not be read: %s", type(e).__name__)
            return
        if typed is not None:
            self._typed[watch.item_id] = typed

    def _keep_typed(self, item: QueueItem) -> None:
        """The application was sent: what the owner filled in serves the next one."""
        typed = self._typed.pop(item.id, None)
        if not typed or self.learn is None:
            return
        try:
            self.learn(item.company, typed)
        except Exception as e:
            # The application is recorded; losing the answers must not undo that.
            logger.error("Entries of queue item %s not kept: %s", item.id, type(e).__name__)

    def _lapsed(self, watch: _Watch) -> bool:
        now = self.clock.monotonic()
        if watch.lapsed_since is None:
            watch.lapsed_since = now
        return now - watch.lapsed_since >= LAPSE_SECONDS

    def _give_up(self, watch: _Watch, reason: str, *, submitted: bool = True) -> None:
        """Stop watching; an outcome not yet known becomes 'unknown'."""
        self._watch = None
        with self._lock:
            item = self.store.get(watch.item_id)
            if item.state not in (ItemState.READY, ItemState.SUBMITTED):
                return
            if submitted:
                item = self._submitted(item)
            self._end(item, ItemState.UNKNOWN, reason=reason)

    def _confirmed(self, watch: _Watch, proof: Evidence) -> None:
        with self._lock:
            item = self.store.get(watch.item_id)
            if item.state != ItemState.APPLIED:
                self._honour(item, proof)
        self._watch = None
        if watch.auto_advance and not self._approved:
            self._advance()

    def _honour(self, item: QueueItem, proof: Evidence) -> None:
        """Saved proof always counts, whatever happened to the item meanwhile."""
        if item.state in _OUTCOME_FROM:
            self._apply(self._submitted(item), proof)
            return
        # Released, dismissed or reopened: the store cannot mark it applied, so
        # record the application and take the item out of the queue.
        logger.warning("Queue item %s was confirmed while %s", item.id, item.state)
        self._record_applied(item, proof)
        if item.state == ItemState.PREPARING:
            item = self.store.transition(item.id, ItemState.PREPARED, unfilled=())
        if item.state != ItemState.DISMISSED:
            item = self.store.transition(item.id, ItemState.DISMISSED,
                                         reason_code="applied_by_hand")
        self._publish(item)

    def _advance(self) -> None:
        try:
            self.open_next(auto_advance=True)
        except (QueueError, ResumeError, InvalidTransition) as e:
            logger.info("Queue did not advance: %s", e)

    def _open_approved(self) -> None:
        """Open the next approved item once nothing is active. It is filled and left
        at Submit like any other: unattended submit is not part of this service."""
        with self._lock:
            try:
                self._check_free(None)
            except QueueError as e:
                logger.debug("Approved items wait: %s", e.code)
                return
            item_id = self._approved.popleft()
        try:
            self.open(item_id, auto_advance=False)
        except (NotFound, QueueError, ResumeError, InvalidTransition) as e:
            logger.info("Approved queue item %s skipped: %s", item_id, e)

    # -- helpers --------------------------------------------------------------

    def resolve(self, item: QueueItem, question: Question,
                form: Sequence[Question] = ()) -> MatchResult:
        """The answer for this item's form."""
        if self.referrals is not None:
            return self.referrals.resolve(item, question, form)
        answer: MatchResult = self.coverage.resolve(question, item.company, form)
        return answer

    def _asked(self) -> set[int]:
        """Items that wait for a referral."""
        return self.referrals.waiting() if self.referrals is not None else set()

    def _link(self, item: QueueItem) -> str | None:
        return self.referrals.link(item.id) if self.referrals is not None else None

    def _holds(self) -> dict:
        return self.limits.holds() if self.limits is not None else {}

    def _can_fill(self, platform: str, apply_url: str) -> bool:
        return platform in self.preparers and self.app_can_fill(platform, apply_url)

    def _uses_app_browser(self, item: QueueItem) -> bool:
        return (self._can_fill(item.platform, item.apply_url)
                and self.apply_method() == "app_browser" and not self._link(item))

    def _check_free(self, item_id: int | None) -> None:
        """Refuse to take the browser from another item."""
        active = self.store.active()
        if active is not None and active.id != item_id:
            waiting = active.state in (ItemState.READY, ItemState.SUBMITTED)
            raise QueueError("item_awaiting_owner" if waiting else "queue_busy")
        # A failed item is not 'active', but while its page is watched the owner
        # may still fix and resubmit it: dismiss, retry or close it first.
        watch = self._watch
        if watch is None or watch.item_id == item_id:
            return
        try:
            state = self.store.get(watch.item_id).state
        except NotFound:
            logger.debug("Watched queue item %s no longer exists", watch.item_id)
            return
        if state == ItemState.FAILED:
            raise QueueError("item_awaiting_owner")

    def _move(self, item_id: int, new: ItemState,
              allowed: tuple[ItemState, ...] | None, **fields) -> QueueItem:
        with self._lock:
            item = self.store.get(item_id)
            if allowed is not None and item.state not in allowed:
                raise InvalidTransition(f"{item.state} -> {new}")
            item = self.store.transition(item_id, new, **fields)
        self._publish(item)
        return item

    def _submitted(self, item: QueueItem) -> QueueItem:
        """A ready item passes through 'submitted' (by the owner); others are unchanged."""
        if item.state != ItemState.READY:
            return item
        item = self.store.transition(item.id, ItemState.SUBMITTED, submitted_by="owner",
                                     human_check=item.human_check)
        self._publish(item)
        return item

    def _end(self, item: QueueItem, state: ItemState, *, reason: str | None = None,
             detail: str | None = None) -> QueueItem:
        """Move to failed or unknown and record the application."""
        item = self.store.transition(
            item.id, state, reason_code=reason, human_check=item.human_check,
            reason_detail=detail[:_DETAIL_LIMIT] if detail else None)
        self._record_application(item, str(state))
        self._publish(item)
        logger.info("Queue item %s is %s (%s)", item.id, state, reason)
        return item

    def _fail(self, item: QueueItem, reason: str, detail: str | None = None) -> None:
        if self._stop.is_set():
            return          # restart recovery returns it to 'prepared'
        self._end(item, ItemState.FAILED, reason=reason, detail=detail)

    def _apply(self, item: QueueItem, proof: Evidence) -> QueueItem:
        application_id = self._record_applied(item, proof)
        item = self.store.mark_applied(item.id, proof.id, application_id)
        self._publish(item)
        logger.info("Queue item %s is applied", item.id)
        return item

    def _record_applied(self, item: QueueItem, proof: Evidence) -> int | None:
        """The application row, its proof and the posting's decision. Repeatable."""
        application_id = self._record_application(item, "applied")
        if application_id is not None:
            self.evidence.link_application(proof.id, application_id)
        if item.posting_id is not None:
            try:
                self.postings.set_decision(item.posting_id, "applied")
            except NotFound:
                logger.info("Posting of queue item %s no longer exists", item.id)
        self._keep_typed(item)
        return application_id

    def _record_application(self, item: QueueItem, status: str) -> int | None:
        # The resume may have been replaced since the form was filled.
        attached = self._attached.get(item.id)
        try:
            resume_path = str(attached or self.resume.path())
        except ResumeError:
            logger.info("No usable resume to record for queue item %s", item.id)
            resume_path = None
        try:
            return self.applications.create_from_queue(item, status, resume_path)
        except AlreadyApplied:
            logger.info("Queue item %s already has an application", item.id)
            return None

    def _is_allowed(self, url: str) -> bool:
        try:
            return bool(self.guard.check(url).allowed)
        except GuardError as e:
            logger.info("Address refused: %s", e.code)
            return False

    def _questions(self, item: QueueItem):
        if item.posting_id is None:
            return None
        try:
            posting = self.postings.get(item.posting_id)
        except NotFound:
            logger.info("Posting of queue item %s no longer exists", item.id)
            return None
        version = posting.record.updated_at or posting.first_seen_at
        return self.coverage_store.get_questions(item.posting_id, version)

    def _dismissal_reason(self, item: QueueItem) -> str | None:
        if item.posting_id is not None:
            try:
                posting = self.postings.get(item.posting_id)
            except NotFound:
                logger.debug("Posting of queue item %s no longer exists", item.id)
            else:
                if posting.closed_at:
                    return "posting_closed"
                if posting.decision == "dismissed":
                    return "posting_dismissed"
                if posting.decision == "applied":
                    return "applied_by_hand"
                if not posting.matches:          # the matching settings changed
                    return "posting_unmatched"
                if not posting.fits:             # the owner's filter (#212)
                    return "posting_filtered"
        if self.applications.is_applied(item.platform, item.external_id):
            return "applied_by_hand"
        return None

    def _coverage_complete(self, item: QueueItem) -> bool:
        if item.posting_id is None:
            return False
        coverage = self.coverage_store.get(item.posting_id)
        return coverage is not None and coverage.status == "complete"

    def _opted_in(self, item: QueueItem) -> bool:
        if item.company_id is None:
            return False
        try:
            return self.watchlist.get(item.company_id).unattended_submit
        except NotFound:
            logger.debug("Company of queue item %s is no longer watched", item.id)
            return False

    def _gate_can_allow(self) -> bool:
        """Ask the gate about an ideal form: the M3 gate refuses even that."""
        ideal = GateInput(
            result=PrepareResult(PrepareOutcome.READY), coverage_complete=True,
            legal_pending=False, company_opted_in=True, human_check=None,
            human_check_known=self.human_check is not None,
        )
        return self.gate.evaluate(ideal).allowed

    def _publish(self, item: QueueItem | None) -> None:
        self.bus.publish("queue_updated", {
            "id": item.id if item else None,
            "state": str(item.state) if item else None,
            "reason_code": item.reason_code if item else None,
        })
