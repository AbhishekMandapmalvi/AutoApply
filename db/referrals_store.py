"""People who may refer the owner, and the jobs they were asked about (#256).

Names and links are personal data of others: they stay in this database, are never logged
and never put into events, and the owner can delete them.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from db.connection import connect, utcnow
from db.errors import NotFound

RELATIONS = ("colleague", "classmate", "friend", "other")
_FIELDS = frozenset({"state", "end_reason", "picked_on", "asked_at", "reminded_at", "waited_at",
                     "link", "referrer_id", "name_agreed"})


@dataclass(frozen=True)
class Person:
    id: int
    company_key: str
    name: str
    profile_url: str | None
    relation: str
    created_at: str


@dataclass(frozen=True)
class Ask:
    person_id: int
    asked_at: str
    declined: bool


@dataclass(frozen=True)
class Referral:
    id: int
    queue_id: int
    state: str                       # open | waiting | referred | ended
    end_reason: str | None
    picked_on: str | None            # the owner's day on which the app suggested it
    asked_at: str | None             # the latest message
    reminded_at: str | None
    waited_at: str | None            # the owner chose to wait longer
    link: str | None
    referrer_id: int | None
    name_agreed: int                 # that person said the owner may give their name
    created_at: str
    updated_at: str
    # From the queue item.
    company: str
    title: str
    item_state: str
    item_reason: str | None


_SELECT = ("SELECT r.*, q.company, q.title, q.state AS item_state, q.reason_code AS item_reason"
           " FROM referrals r JOIN application_queue q ON q.id = r.queue_id")


def _referral(row: sqlite3.Row) -> Referral:
    return Referral(**dict(row))


class ReferralsStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    # -- jobs -------------------------------------------------------------------

    def list_all(self) -> list[Referral]:
        with connect(self.db_path) as conn:
            return [_referral(r) for r in conn.execute(f"{_SELECT} ORDER BY r.id")]

    def get(self, referral_id: int) -> Referral:                    # NotFound
        with connect(self.db_path) as conn:
            row = conn.execute(f"{_SELECT} WHERE r.id = ?", (referral_id,)).fetchone()
        if row is None:
            raise NotFound(f"referral {referral_id}")
        return _referral(row)

    def for_item(self, queue_id: int) -> Referral | None:
        with connect(self.db_path) as conn:
            row = conn.execute(f"{_SELECT} WHERE r.queue_id = ?", (queue_id,)).fetchone()
        return _referral(row) if row else None

    def waiting(self) -> set[int]:
        """Queue item ids that wait for someone's answer."""
        with connect(self.db_path) as conn:
            return {row["queue_id"] for row in conn.execute(
                "SELECT queue_id FROM referrals WHERE state = 'waiting'")}

    def open(self, queue_id: int, picked_on: str | None = None) -> Referral:
        """Start, or start again after it ended. One in progress stays as it is."""
        now = utcnow()
        with connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT id, state FROM referrals WHERE queue_id = ?",
                               (queue_id,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO referrals (queue_id, state, picked_on, created_at, updated_at)"
                    " VALUES (?, 'open', ?, ?, ?)", (queue_id, picked_on, now, now))
            elif row["state"] == "ended":
                conn.execute("DELETE FROM referral_asks WHERE referral_id = ?", (row["id"],))
                conn.execute(
                    "UPDATE referrals SET state = 'open', end_reason = NULL, picked_on = ?,"
                    " asked_at = NULL, reminded_at = NULL, waited_at = NULL, link = NULL,"
                    " referrer_id = NULL, name_agreed = 0, updated_at = ? WHERE id = ?",
                    (picked_on, now, row["id"]))
            return _referral(conn.execute(
                f"{_SELECT} WHERE r.queue_id = ?", (queue_id,)).fetchone())

    def update(self, referral_id: int, **fields: object) -> Referral:
        if not fields or not set(fields) <= _FIELDS:
            raise ValueError("unknown field")
        columns = ", ".join(f"{name} = ?" for name in fields)
        with connect(self.db_path) as conn:
            conn.execute(
                f"UPDATE referrals SET {columns}, updated_at = ? WHERE id = ?",  # noqa: S608
                (*fields.values(), utcnow(), referral_id))
        return self.get(referral_id)

    # -- messages ---------------------------------------------------------------

    def asks(self) -> dict[int, list[Ask]]:
        """By referral, in the order they were sent."""
        found: dict[int, list[Ask]] = {}
        with connect(self.db_path) as conn:
            for row in conn.execute("SELECT * FROM referral_asks ORDER BY asked_at, person_id"):
                found.setdefault(row["referral_id"], []).append(
                    Ask(row["person_id"], row["asked_at"], bool(row["declined"])))
        return found

    def asked(self, referral_id: int, person_id: int, at: str) -> Referral:
        with connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO referral_asks (referral_id, person_id, asked_at) VALUES (?, ?, ?)"
                " ON CONFLICT (referral_id, person_id) DO UPDATE"
                " SET asked_at = excluded.asked_at, declined = 0", (referral_id, person_id, at))
        return self.update(referral_id, state="waiting", asked_at=at, reminded_at=None,
                           waited_at=None)

    def declined(self, referral_id: int, person_id: int) -> None:
        with connect(self.db_path) as conn:
            conn.execute("UPDATE referral_asks SET declined = 1"
                         " WHERE referral_id = ? AND person_id = ?", (referral_id, person_id))

    # -- people -----------------------------------------------------------------

    def people(self) -> dict[str, list[Person]]:
        """By company key, in the order they were added."""
        found: dict[str, list[Person]] = {}
        with connect(self.db_path) as conn:
            for row in conn.execute("SELECT * FROM referral_people ORDER BY id"):
                found.setdefault(row["company_key"], []).append(Person(**dict(row)))
        return found

    def person(self, person_id: int) -> Person:                     # NotFound
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM referral_people WHERE id = ?",
                               (person_id,)).fetchone()
        if row is None:
            raise NotFound(f"person {person_id}")
        return Person(**dict(row))

    def add_person(self, company_key: str, name: str, profile_url: str | None,
                   relation: str) -> Person:
        with connect(self.db_path) as conn:
            person_id = conn.execute(
                "INSERT INTO referral_people (company_key, name, profile_url, relation,"
                " created_at) VALUES (?, ?, ?, ?, ?)",
                (company_key, name, profile_url, relation, utcnow())).lastrowid
        assert person_id is not None
        return self.person(person_id)

    def delete_person(self, person_id: int) -> None:                # NotFound
        with connect(self.db_path) as conn:
            conn.execute("UPDATE referrals SET name_agreed = 0 WHERE referrer_id = ?", (person_id,))
            if not conn.execute("DELETE FROM referral_people WHERE id = ?", (person_id,)).rowcount:
                raise NotFound(f"person {person_id}")

    # -- the owner's texts ------------------------------------------------------

    def text(self, name: str) -> str | None:
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT value FROM app_kv WHERE key = ?",
                               (f"referrals.{name}",)).fetchone()
        return row["value"] if row else None

    def set_text(self, name: str, value: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute("INSERT INTO app_kv (key, value) VALUES (?, ?)"
                         " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (f"referrals.{name}", value))
