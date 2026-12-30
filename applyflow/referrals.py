"""Asking someone at the company for a referral before applying (#256).

The app suggests the jobs, keeps the people the owner names and writes the message from the
owner's own template. It never opens, reads or signs in to LinkedIn or any other site and
sends nothing: the search links are for the owner to click.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from answers import derived, referral
from answers.coverage import known_answers
from answers.models import MatchResult, Question
from applyflow.answer_sheet import web_url
from applyflow.limits import company_key, when
from applyflow.models import ItemState, QueueItem
from core.events import EventBus
from core.i18n import t
from core.resume_fit import Fit
from db.errors import NotFound
from db.referrals_store import RELATIONS, Ask, Person, Referral, ReferralsStore

logger = logging.getLogger(__name__)

PER_DAY = 3
REMIND_AFTER = timedelta(days=3)
DECIDE_AFTER = timedelta(days=7)
REST = timedelta(days=90)            # before the same company is suggested again
MOST_ASKED = 2                       # people per job
MOST_PEOPLE = 20                     # per company
MAX_NAME, MAX_URL, MAX_TEXT = 100, 500, 2000
TEXTS = ("message", "follow_up")
_SEARCH = "https://www.linkedin.com/search/results/people/?"
_BARE = re.compile(r"(?:[\w-]+\.)+[a-z]{2,}(?:[/?#]|$)", re.I)
_BACKGROUND = 3                      # past employers with a search of their own
# The owner's reasons to end one; the app itself writes the others.
END_REASONS = ("nobody", "skipped", "without", "seen")
_NOT_IN_QUEUE = "gone"


class ReferralError(Exception):
    """code: referral_state | referral_two_asked | referral_too_many"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean(value: object, limit: int) -> str:
    """One line of text. ValueError."""
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text or len(text) > limit:
        raise ValueError("text")
    return text


def _address(value: object) -> str | None:
    """A web address, or None if there is none. ValueError."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str) or len(value) > MAX_URL:
        raise ValueError("url")
    text = value.strip()
    # Copied without "https://": then it must start with a site's name.
    url = web_url(f"https://{text}" if _BARE.match(text) else text)
    if url is None:
        raise ValueError("url")
    return url


class Referrals:
    def __init__(
        self, *, store: ReferralsStore, queue_store, fits: Callable[[], Mapping[int, Fit]],
        holds: Callable[[], Mapping[int, Any]], answers, coverage, config_loader, bus: EventBus,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self.store = store
        self.queue_store = queue_store
        self.fits = fits
        self.holds = holds
        self.answers = answers
        self.coverage = coverage
        self.config_loader = config_loader
        self.bus = bus
        self.now = now               # with the owner's time zone: a day is the owner's day

    # -- what the queue asks ------------------------------------------------------

    def waiting(self) -> set[int]:
        return self.store.waiting()

    def link(self, item_id: int) -> str | None:
        """The address to apply at instead of the normal form."""
        found = self.store.for_item(item_id)
        return found.link if found and found.state == "referred" else None

    def resolve(self, item: QueueItem, question: Question,
                form: Sequence[Question] = ()) -> MatchResult:
        """The answer for this item's form: the referrer's name goes before what is stored."""
        found = self.store.for_item(item.id)
        if (found and found.state == "referred" and found.name_agreed
                and found.referrer_id is not None):
            result = referral.answer(question, self.store.person(found.referrer_id).name)
            if result is not None:
                return result
        answer: MatchResult = self.coverage.resolve(question, item.company, form)
        return answer

    # -- the daily suggestion -----------------------------------------------------

    def pick(self) -> int:
        """Suggest jobs until there are PER_DAY for today. Returns how many are new."""
        now = self.now()
        today = now.date().isoformat()
        prepared = {i.id: i for i in self.queue_store.list_items([ItemState.PREPARED])}
        taken = 0
        resting = set()
        handled = set()
        for entry in self.store.list_all():
            if entry.state == "open" and entry.queue_id not in prepared:
                self.store.update(entry.id, state="ended", end_reason=_NOT_IN_QUEUE)
                continue
            if entry.end_reason == _NOT_IN_QUEUE:
                continue
            handled.add(entry.queue_id)
            if entry.picked_on and (entry.state == "open" or entry.picked_on == today):
                taken += 1
            changed = when(entry.updated_at)
            if entry.end_reason != "skipped" and (
                    entry.state in ("open", "waiting") or (changed and now - changed < REST)):
                resting.add(company_key(entry.company))
        if taken >= PER_DAY:
            return 0
        fits, held = self.fits(), self.holds()
        added = 0
        for item in sorted(prepared.values(),
                           key=lambda i: -fits[i.id].score if i.id in fits else 0):
            key = company_key(item.company)
            if (item.id in handled or item.id in held or key in resting
                    or item.id not in fits or fits[item.id].level == "weak"):
                continue
            self.store.open(item.id, today)
            resting.add(key)
            added += 1
            if taken + added >= PER_DAY:
                break
        if added:
            logger.info("Suggested %d jobs for a referral", added)
            self._changed()
        return added

    def start(self, item_id: int) -> Referral:
        """The owner wants to ask about this job. NotFound, ReferralError."""
        item = self.queue_store.get(item_id)
        if item.state != ItemState.PREPARED:
            raise ReferralError("referral_state")
        found = self.store.open(item_id)
        self._changed()
        return found

    # -- what the owner reports ---------------------------------------------------

    def add_person(self, referral_id: int, name: object, profile_url: object,
                   relation: object) -> Person:
        """NotFound, ValueError, ReferralError."""
        entry = self.store.get(referral_id)
        if relation not in RELATIONS:
            raise ValueError("relation")
        key = company_key(entry.company)
        if len(self.store.people().get(key, ())) >= MOST_PEOPLE:
            raise ReferralError("referral_too_many")
        person = self.store.add_person(key, _clean(name, MAX_NAME), _address(profile_url),
                                       str(relation))
        self._changed()
        return person

    def forget_person(self, person_id: int) -> None:                # NotFound
        self.store.delete_person(person_id)
        self._changed()

    def asked(self, referral_id: int, person_id: int) -> Referral:
        """The owner sent the message to this person. NotFound, ReferralError."""
        entry = self._in(referral_id, "open", "waiting")
        self._person(entry, person_id)
        if entry.item_state != ItemState.PREPARED:
            raise ReferralError("referral_state")
        others = {a.person_id for a in self.store.asks().get(referral_id, ())} - {person_id}
        if len(others) >= MOST_ASKED:
            raise ReferralError("referral_two_asked")
        return self._done(self.store.asked(referral_id, person_id, _stamp(self.now())))

    def reminded(self, referral_id: int) -> Referral:
        self._in(referral_id, "waiting")
        return self._done(self.store.update(referral_id, reminded_at=_stamp(self.now())))

    def wait_longer(self, referral_id: int) -> Referral:
        self._in(referral_id, "waiting")
        now = _stamp(self.now())
        return self._done(self.store.update(referral_id, waited_at=now, reminded_at=now))

    def end(self, referral_id: int, reason: object) -> Referral:
        """The job goes back to the queue. NotFound, ValueError, ReferralError."""
        if reason not in END_REASONS:
            raise ValueError("reason")
        self._in(referral_id, "open", "waiting", "referred")
        return self._done(self.store.update(referral_id, state="ended", end_reason=reason,
                                            link=None, name_agreed=0))

    def referred(self, referral_id: int, person_id: int, link: object,
                 name_agreed: object) -> Referral:
        """The person sent a link, agreed to be named, or both."""
        entry = self._in(referral_id, "waiting")
        self._person(entry, person_id)
        address = _address(link)
        if not isinstance(name_agreed, bool) or not (address or name_agreed):
            raise ValueError("reply")
        return self._done(self.store.update(
            referral_id, state="referred", link=address, referrer_id=person_id,
            name_agreed=int(name_agreed)))

    def declined(self, referral_id: int, person_id: int) -> Referral:
        """Back to the queue, unless someone else was asked too."""
        entry = self._in(referral_id, "waiting")
        self._person(entry, person_id)
        self.store.declined(referral_id, person_id)
        if any(not a.declined for a in self.store.asks().get(referral_id, ())):
            return self._done(self.store.get(referral_id))
        return self._done(self.store.update(referral_id, state="ended", end_reason="declined"))

    def submitted(self, referral_id: int, person_id: int) -> Referral:
        """The person handed in the application. The caller has recorded it as applied."""
        self._in(referral_id, "waiting", "referred")
        return self._done(self.store.update(referral_id, state="ended", end_reason="submitted",
                                            referrer_id=person_id))

    def can_be_submitted(self, referral_id: int, person_id: int) -> Referral:
        entry = self._in(referral_id, "waiting", "referred")
        self._person(entry, person_id)
        return entry

    # -- the owner's texts ----------------------------------------------------------

    def texts(self) -> dict[str, str]:
        return {name: self.store.text(name) or t(f"referrals.default.{name}") for name in TEXTS}

    def save_texts(self, texts: Mapping[str, object]) -> dict[str, str]:
        for value in texts.values():
            if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
                raise ValueError("text")
        for name in TEXTS:
            if name in texts:
                self.store.set_text(name, str(texts[name]).strip())
        self._changed()
        return self.texts()

    # -- the screen -------------------------------------------------------------------

    def overview(self) -> dict[str, Any]:
        """Everything the Apply page shows about referrals."""
        people, asks, texts = self.store.people(), self.store.asks(), self.texts()
        config = self.config_loader()
        me = config.profile.first_name if config else ""
        background = self._background()
        items = []
        for entry in self.store.list_all():
            stage = self.stage(entry)
            if stage is None:
                continue
            item = self.queue_store.get(entry.queue_id)
            sent = {a.person_id: a for a in asks.get(entry.id, ())}
            items.append({
                "id": entry.id, "queue_id": entry.queue_id, "company": entry.company,
                "title": entry.title, "url": web_url(item.apply_url), "state": entry.state,
                "stage": stage, "suggested": bool(entry.picked_on), "asked_at": entry.asked_at,
                "reason": t(f"common.reason.{entry.item_reason}") if (
                    stage == "gone" and entry.item_reason) else None,
                "searches": _searches(entry.company, background) if stage != "gone" else [],
                "can_ask": len(sent) < MOST_ASKED,
                "people": [self._shown(p, sent.get(p.id), entry, item, texts, me)
                           for p in people.get(company_key(entry.company), ())],
            })
        order = ("gone", "decide", "remind", "find", "waiting")
        items.sort(key=lambda i: order.index(i["stage"]))
        return {"items": items, "texts": texts, "per_day": PER_DAY}

    def stage(self, entry: Referral) -> str | None:
        """find | waiting | remind | decide | gone (not in the queue any more); None if
        there is nothing to show."""
        if entry.state not in ("open", "waiting") or entry.item_state == ItemState.APPLIED:
            return None
        if entry.item_state != ItemState.PREPARED:
            told = entry.item_reason not in (None, "applied_by_hand")     # not the owner's doing
            return "gone" if entry.state == "waiting" and told else None
        if entry.state == "open":
            return "find"
        now = self.now()
        since = when(entry.asked_at) or now
        if now - (when(entry.waited_at) or since) >= DECIDE_AFTER:
            return "decide"
        return "remind" if not entry.reminded_at and now - since >= REMIND_AFTER else "waiting"

    def to_do(self) -> int:
        """How many need the owner now."""
        return sum(self.stage(e) in ("find", "remind", "decide", "gone")
                   for e in self.store.list_all())

    def notes(self) -> dict[int, dict[str, Any]]:
        """{queue item id: state, who referred the owner and what was agreed}."""
        names = {p.id: p.name for group in self.store.people().values() for p in group}
        return {e.queue_id: {
            "id": e.id, "state": e.state, "link": e.link, "by": names.get(e.referrer_id or 0),
            "name_agreed": bool(e.name_agreed)} for e in self.store.list_all()
            if e.state != "ended"}

    # -- helpers ------------------------------------------------------------------------

    def _in(self, referral_id: int, *states: str) -> Referral:
        entry = self.store.get(referral_id)
        if entry.state not in states:
            raise ReferralError("referral_state")
        return entry

    def _person(self, entry: Referral, person_id: int) -> Person:
        person = self.store.person(person_id)
        if person.company_key != company_key(entry.company):
            raise NotFound("person")
        return person

    def _done(self, entry: Referral) -> Referral:
        logger.info("Referral %s is %s", entry.id, entry.state)
        self._changed()
        return entry

    def _changed(self) -> None:
        self.bus.publish("queue_updated", {"id": None, "state": None, "reason_code": None})

    def _background(self) -> list[tuple[str, str]]:
        """The owner's school and past employers, from Stored info."""
        known = known_answers(self.answers.list_all(), "")
        found = []
        school = known.get("shared.school")
        if school and str(school.value).strip():
            found.append(("school", str(school.value).strip()))
        listed = known.get(derived.COMPANIES)
        values = listed.value if listed and isinstance(listed.value, (list, tuple)) else []
        found += [("employer", str(v)) for v in values if str(v) != derived.NONE_OF_THESE][:_BACKGROUND]
        return found

    @staticmethod
    def _shown(person: Person, ask: Ask | None, entry: Referral, item: QueueItem,
               texts: Mapping[str, str], me: str) -> dict[str, Any]:
        words = {"name": person.name.split()[0], "company": entry.company, "title": entry.title,
                 "link": item.apply_url, "me": me}
        return {
            "id": person.id, "name": person.name, "profile_url": person.profile_url,
            "relation": person.relation, "asked": ask is not None,
            "asked_at": ask.asked_at if ask else None, "declined": bool(ask and ask.declined),
            **{name: _filled(texts[name], words) for name in TEXTS},
        }


def _filled(text: str, words: Mapping[str, str]) -> str:
    """{name} and the like replaced, once: a value is never read as a placeholder."""
    return re.sub(r"\{(\w+)\}", lambda m: words.get(m.group(1), m.group(0)), text)


def _searches(company: str, background: Sequence[tuple[str, str]]) -> list[dict[str, str]]:
    """Links to LinkedIn's own people search. The owner opens them; the app never does."""
    def url(words: str, network: str | None = None) -> str:
        query = {"keywords": words}
        if network:
            query["network"] = f'["{network}"]'
        return _SEARCH + urlencode(query)

    found = [{"kind": "connections", "name": company, "url": url(company, "F")}]
    found += [{"kind": kind, "name": name, "url": url(f"{company} {name}")}
              for kind, name in background if company_key(name) != company_key(company)]
    return found
