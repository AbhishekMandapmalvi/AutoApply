"""Construct and wire every service (SAD 9)."""

from __future__ import annotations

import importlib
import logging
import threading
from dataclasses import dataclass, field
from typing import Any

from answers.coverage import CoverageService
from answers.importer import AnswersImporter
from answers.learning import FirstAnswers
from answers.legal import LegalApprovals
from answers.matching import Matcher
from answers.resume_file import ResumeFile
from applyflow.answer_sheet import AnswerSheetService
from applyflow.browser_session import BrowserSession
from applyflow.evidence import ConfirmationDetector, EvidenceStore
from applyflow.gate import create_gate
from applyflow.helper import HelperService
from applyflow.limits import ApplicationLimits
from applyflow.queue_service import QueueService
from applyflow.ranking import JobRanking
from applyflow.referrals import Referrals
from config import settings
from core import filter as job_filter
from core.clock import SystemClock
from core.events import EventBus, Worker
from core.request_guard import RequestGuard
from core.rescoring import Rescorer
from db.answers_store import AnswersStore
from db.applications_store import ApplicationsStore
from db.coverage_store import CoverageStore
from db.postings_store import PostingsStore
from db.queue_store import QueueStore
from db.referrals_store import ReferralsStore
from db.watchlist_store import WatchlistStore
from monitor.models import Platform
from monitor.poller import Poller
from monitor.resolver import Resolver
from monitor.service import MonitorService

logger = logging.getLogger(__name__)


def _plugin(module: str, name: str) -> Any:
    """Attribute `name` of module, or None if the module does not exist."""
    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError as e:
        if e.name != module:
            raise
        return None
    return getattr(mod, name)


def _per_platform(pattern: str, factory: str, *args: Any) -> dict[str, Any]:
    """{platform: factory(*args)} for every platform module that exists."""
    found = {p.value: _plugin(pattern.format(p.value), factory) for p in Platform}
    return {name: make(*args) for name, make in found.items() if make is not None}


@dataclass
class Services:
    bus: EventBus
    guard: RequestGuard
    watchlist: WatchlistStore
    postings: PostingsStore
    applications: ApplicationsStore
    answers: AnswersStore
    legal: LegalApprovals
    coverage_store: CoverageStore
    coverage: CoverageService
    resume: ResumeFile
    importer: AnswersImporter
    resolver: Resolver
    poller: Poller
    monitor: MonitorService
    browser: BrowserSession
    evidence: EvidenceStore
    queue_store: QueueStore
    queue: QueueService
    answer_sheet: AnswerSheetService
    helper: HelperService
    ranking: JobRanking
    referrals: Referrals
    resolve_worker: Worker
    coverage_worker: Worker
    queue_worker: Worker
    rescorer: Rescorer
    _stop: threading.Event = field(default_factory=threading.Event)

    def import_profile(self) -> None:
        """Keep the stored answers and the saved profile in step (local only). What the
        owner wrote on Stored info goes before the profile."""
        try:
            config = settings.load_config()
            if config is not None and self.importer.update_profile(config.profile):
                settings.save_config(config)
            if self.importer.run(automatic=True).imported:
                self.bus.publish("answers_changed", {})
        except Exception as e:
            # The error may quote a stored value: only its type is logged.
            logger.warning("Profile import failed: %s", type(e).__name__)

    def start(self, socketio: Any) -> None:
        """Call once, on the serving thread, just before socketio.run()."""
        socketio.start_background_task(self.bus.pump, socketio.emit, socketio.sleep, self._stop)
        for part in (self.resolve_worker, self.coverage_worker, self.queue_worker,
                     self.rescorer.worker, self.queue, self.monitor):
            try:
                part.start()
            except NotImplementedError:
                logger.warning("Not built yet: %s", type(part).__name__)
        try:
            self.postings.refit()   # an update may read places or levels differently
        except Exception:
            logger.exception("The saved filter was not applied again")
        self.import_profile()
        self.resolve_worker.poke()
        self.rescorer.request()     # config.json may have been edited while closed

    def stop(self) -> None:
        """Idempotent; called by app.graceful_shutdown()."""
        self._stop.set()
        for close in (self.monitor.stop, self.queue.stop, self.browser.close,
                      self.resolve_worker.stop, self.coverage_worker.stop,
                      self.queue_worker.stop, self.rescorer.worker.stop):
            try:
                close()
            except NotImplementedError:
                logger.debug("Nothing to stop yet: %s", close.__qualname__)
            except Exception as e:
                logger.warning("Shutdown step failed: %s", e)


def build_services() -> Services:
    """Construct everything. No threads, no network, no browser."""
    data_dir = settings.get_data_dir()
    db_path = data_dir / "autoapply.db"
    clock, bus, guard = SystemClock(), EventBus(), RequestGuard()
    load = settings.load_config

    watchlist = WatchlistStore(db_path)
    postings = PostingsStore(db_path)
    answers = AnswersStore(db_path)
    legal = LegalApprovals(db_path, bus)
    coverage_store = CoverageStore(db_path)
    resume = ResumeFile(load)
    evidence = EvidenceStore(db_path, data_dir / "evidence")
    applications = ApplicationsStore(db_path, evidence)

    readers = _per_platform("monitor.feeds.{}", "create_reader", guard)
    resolver = Resolver(guard, frozenset(readers))
    poller = Poller(
        watchlist, postings, readers,
        lambda record, company: job_filter.score_posting(record, company, load()),
        bus, clock, load,
    )
    monitor = MonitorService(db_path, poller, watchlist, bus, load)
    coverage = CoverageService(
        postings, coverage_store,
        _per_platform("monitor.feeds.{}_questions", "create_question_reader", guard),
        answers, Matcher(), legal, resume, bus,
    )
    browser = BrowserSession()
    queue_store = QueueStore(db_path)
    ranking = JobRanking(db_path, resume, answers)
    referrals_store = ReferralsStore(db_path)

    def priority() -> dict[int, int]:
        """Which waiting jobs take the places left under a company's limit."""
        scores = {item_id: fit.score for item_id, fit in ranking.fits().items()}
        # Someone was asked about these: their place must not go to another job.
        return scores | {item_id: 1000 for item_id in referrals_store.waiting()}

    limits = ApplicationLimits(db_path, priority=priority)
    referrals = Referrals(
        store=referrals_store, queue_store=queue_store, fits=ranking.fits, holds=limits.holds,
        answers=answers, coverage=coverage, config_loader=load, bus=bus,
    )
    queue = QueueService(
        store=queue_store, postings=postings, watchlist=watchlist, coverage=coverage,
        coverage_store=coverage_store, legal=legal, resume=resume,
        applications=applications, evidence=evidence, detector=ConfirmationDetector(),
        browser=browser, guard=guard,
        preparers=_per_platform("applyflow.preparers.{}", "create_preparer"),
        gate=create_gate(), bus=bus, clock=clock,
        human_check=_plugin("applyflow.human_check", "detect_human_check"),
        apply_method=lambda: settings.apply_method(load()),
        app_can_fill=settings.app_can_fill,
        limits=limits, referrals=referrals, rank=priority,
        learn=FirstAnswers(answers, coverage, bus).save,
    )
    helper = HelperService(queue, FirstAnswers(answers, coverage, bus).save)
    answer_sheet = AnswerSheetService(
        store=queue_store, postings=postings, coverage_store=coverage_store,
        coverage=coverage, legal=legal, resume=resume, answers=answers,
        applications=applications, referrals=referrals,
    )

    def resolve_pending() -> None:
        for company in watchlist.list_resolving():
            done = watchlist.apply_resolution(
                company.id, resolver.resolve(company.careers_url or company.name))
            bus.publish("watchlist_updated", {"company_id": done.id, "status": done.status})
            monitor.wake()

    resolve_worker = Worker("resolve", resolve_pending, interval=300)
    coverage_worker = Worker("coverage", coverage.refresh_all, interval=300)

    def refresh_queue() -> None:
        queue.refresh()
        referrals.pick()

    queue_worker = Worker("queue-refresh", refresh_queue, interval=60)

    rescorer = Rescorer(postings, load, bus)

    # A poll that was already running may have scored with the previous settings.
    bus.subscribe("postings_updated", lambda p: (
        rescorer.request(p["company_id"])
        if p.get("company_id") is not None and (p.get("new") or p.get("updated")) else None))
    bus.subscribe("watchlist_updated", lambda p: (
        resolve_worker.poke() if p.get("status") == "resolving" else None))
    for topic in ("postings_updated", "answers_changed", "legal_updated"):
        bus.subscribe(topic, lambda p: coverage_worker.poke())
    bus.subscribe("coverage_updated", lambda p: queue_worker.poke())

    return Services(
        bus=bus, guard=guard, watchlist=watchlist, postings=postings,
        applications=applications, answers=answers, legal=legal,
        coverage_store=coverage_store, coverage=coverage, resume=resume,
        importer=AnswersImporter(answers, load), resolver=resolver, poller=poller,
        monitor=monitor, browser=browser, evidence=evidence, queue_store=queue_store,
        queue=queue, answer_sheet=answer_sheet, helper=helper, ranking=ranking, referrals=referrals,
        resolve_worker=resolve_worker,
        coverage_worker=coverage_worker, queue_worker=queue_worker, rescorer=rescorer,
    )
