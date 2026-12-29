"""Search over the postings by role, place, level and sponsorship (#210).

What a posting says is read from its text (core/job_facets.py), so these filters cannot run
in SQL. What was read is kept in memory and read again only when a posting's text changes.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from core.filter import _words
from core.job_facets import LEVELS, SPONSORSHIP, Facets, Place, read_facets
from db.connection import connect

logger = logging.getLogger(__name__)

UNSTATED = "unstated"
_READ_CHUNK = 500


@dataclass(frozen=True)
class JobFilter:
    """An empty value does not filter. Country, region and city must fit one same place."""

    text: str = ""
    country: str = ""                        # ISO code, or 'unstated'
    region: str = ""
    city: str = ""
    levels: frozenset[str] = frozenset()
    sponsorship: str = ""                    # offered | refused | unstated | not_refused
    remote: bool = False
    company_id: int | None = None

    @property
    def active(self) -> bool:
        return self != JobFilter()

    def as_json(self) -> dict[str, Any]:
        return {
            "q": self.text, "country": self.country, "region": self.region, "city": self.city,
            "level": [v for v in LEVELS if v in self.levels], "sponsorship": self.sponsorship,
            "remote": self.remote, "company_id": self.company_id,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> JobFilter:
        return cls(
            text=data["q"], country=data["country"], region=data["region"], city=data["city"],
            levels=frozenset(data["level"]), sponsorship=data["sponsorship"],
            remote=data["remote"], company_id=data["company_id"],
        )


@dataclass(frozen=True)
class _Row:
    id: int
    company_id: int
    company_name: str
    title: str
    facets: Facets


def _place_fits(facets: Facets, wanted: JobFilter) -> bool:
    if not (wanted.country or wanted.region or wanted.city):
        return True
    if wanted.country == UNSTATED:
        return all(p.country is None for p in facets.places)
    return any(
        wanted.country in ("", p.country) and wanted.region in ("", p.region)
        and wanted.city in ("", p.city)
        for p in facets.places
    )


def _text_fits(title: str, wanted: list[str]) -> bool:
    """Every word typed starts a word of the title: "prog man" finds "Program Manager"."""
    words = _words(title)
    return all(any(word.startswith(w) for word in words) for w in wanted)


def _fits(row: _Row, wanted: JobFilter, text: list[str]) -> bool:
    facets = row.facets
    if wanted.company_id is not None and row.company_id != wanted.company_id:
        return False
    if wanted.remote and not facets.remote:
        return False
    if wanted.levels and facets.level not in wanted.levels:
        return False
    if wanted.sponsorship == "not_refused":
        if facets.sponsorship == "refused":
            return False
    elif wanted.sponsorship and facets.sponsorship != wanted.sponsorship:
        return False
    return _place_fits(facets, wanted) and (not text or _text_fits(row.title, text))


class PostingsSearch:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._read: dict[int, tuple[tuple[Any, ...], Facets]] = {}

    def ids(self, clause: str, params: list[Any], order: str, wanted: JobFilter,
            conn: sqlite3.Connection | None = None) -> list[int]:
        """Row ids of the postings that fit, in `order`. `clause` is SQL over `p`. With
        `conn`, as its open transaction sees them."""
        text = _words(wanted.text)
        return [row.id for row in self._rows(clause, params, order, conn)
                if _fits(row, wanted, text)]

    def options(self, clause: str, params: list[Any], wanted: JobFilter) -> dict[str, Any]:
        """What each filter can be set to, with counts. The count of a choice is what the
        list would hold if it were chosen and the other filters stayed as they are."""
        text = _words(wanted.text)
        rows = self._rows(clause, params, "p.id")

        def fitting(**cleared: Any) -> list[_Row]:
            view = replace(wanted, **cleared)
            return [row for row in rows if _fits(row, view, text)]

        def places(found: list[_Row], name: str, within: JobFilter) -> Counter[str]:
            counts: Counter[str] = Counter()
            for row in found:
                counts.update({
                    getattr(p, name) for p in row.facets.places
                    if getattr(p, name) and _place_fits(replace(row.facets, places=(p,)), within)
                })
            return counts

        by_country = fitting(country="", region="", city="")
        countries = places(by_country, "country", JobFilter())
        unstated = sum(all(p.country is None for p in r.facets.places) for r in by_country)
        regions = cities = Counter[str]()
        if wanted.country and wanted.country != UNSTATED:
            in_country = JobFilter(country=wanted.country)
            regions = places(fitting(region="", city=""), "region", in_country)
            cities = places(fitting(city=""), "city", replace(in_country, region=wanted.region))
        levels = Counter(r.facets.level for r in fitting(levels=frozenset()))
        sponsorship = Counter(r.facets.sponsorship for r in fitting(sponsorship=""))
        by_company = fitting(company_id=None)
        names = {r.company_id: r.company_name for r in by_company}
        companies = Counter(r.company_id for r in by_company)
        return {
            "countries": _listed(countries) + (
                [{"value": UNSTATED, "count": unstated}] if unstated else []),
            "regions": _listed(regions),
            "cities": _listed(cities),
            "levels": [{"value": v, "count": levels[v]} for v in LEVELS],
            "sponsorship": [{"value": v, "count": sponsorship[v]} for v in SPONSORSHIP],
            "remote": sum(r.facets.remote for r in fitting(remote=False)),
            "companies": [
                {"value": i, "label": names[i], "count": companies[i]}
                for i in sorted(names, key=lambda i: names[i].casefold())
            ],
        }

    def _rows(self, clause: str, params: list[Any], order: str,
              inside: sqlite3.Connection | None = None) -> list[_Row]:
        with nullcontext(inside) if inside is not None else connect(self.db_path) as conn:
            if inside is None:
                conn.execute("BEGIN")       # one snapshot for the list and the texts
            found = conn.execute(
                "SELECT p.id, p.company_id, c.name AS company_name, p.title, p.location, p.remote,"
                " length(p.description_text) AS size, p.updated_at FROM postings p"
                f" JOIN watched_companies c ON c.id=p.company_id{clause} ORDER BY {order}",
                params,
            ).fetchall()
            with self._lock:
                self._refresh(conn, found)
                return [
                    _Row(r["id"], r["company_id"], r["company_name"], r["title"],
                         self._read[r["id"]][1])
                    for r in found
                ]

    def _refresh(self, conn: Any, found: list[Any]) -> None:
        """Read the texts of the postings that are new or changed."""
        stale = {}
        for row in found:
            key = (row["title"], row["location"], row["remote"], row["size"], row["updated_at"])
            known = self._read.get(row["id"])
            if known is None or known[0] != key:
                stale[row["id"]] = key
        ids = list(stale)
        for start in range(0, len(ids), _READ_CHUNK):
            chunk = ids[start:start + _READ_CHUNK]
            for row in conn.execute(
                "SELECT id, title, location, remote, description_text FROM postings"
                f" WHERE id IN ({', '.join('?' * len(chunk))})", chunk,
            ):
                remote = None if row["remote"] is None else bool(row["remote"])
                self._read[row["id"]] = (stale[row["id"]], read_facets(
                    row["title"], row["location"], remote, row["description_text"]))
        if ids:
            logger.debug("Read place, level and sponsorship of %d postings", len(ids))


def _listed(counts: Counter[str]) -> list[dict[str, Any]]:
    return [{"value": v, "count": n}
            for v, n in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]


__all__ = ["UNSTATED", "JobFilter", "Place", "PostingsSearch"]
