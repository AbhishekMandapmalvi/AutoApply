"""Search over the postings by role, place, level, sponsorship and limits (#210, #216).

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
from core.job_facets import LEVELS, LIMITS, SPONSORSHIP, Facets, Place, read_facets
from db.connection import connect

logger = logging.getLogger(__name__)

UNSTATED = "unstated"
_READ_CHUNK = 500


@dataclass(frozen=True)
class JobFilter:
    """A posting fits if it has any of the values of every filter; an empty one does not
    filter. Places are paths, so that the same name in two places is told apart:
    'US', 'US/Oregon', 'US/Oregon/Portland', and 'DE//Berlin' where no region is known.
    A region narrows only its own country, and a city only its own region (or its country
    where no region is chosen): US, CA and 'US/Oregon' are Oregon and all of Canada."""

    texts: frozenset[str] = frozenset()
    countries: frozenset[str] = frozenset()      # ISO codes, or 'unstated'
    regions: frozenset[str] = frozenset()
    cities: frozenset[str] = frozenset()
    levels: frozenset[str] = frozenset()
    sponsorship: str = ""                        # offered | refused | unstated | not_refused
    remote: bool = False
    companies: frozenset[int] = frozenset()
    hidden: frozenset[str] = frozenset()         # LIMITS whose postings do not fit

    @property
    def active(self) -> bool:
        return self != JobFilter()

    def as_json(self) -> dict[str, Any]:
        return {
            "q": sorted(self.texts), "country": sorted(self.countries),
            "region": sorted(self.regions), "city": sorted(self.cities),
            "level": [v for v in LEVELS if v in self.levels], "sponsorship": self.sponsorship,
            "remote": self.remote, "company_id": sorted(self.companies),
            "hide": [v for v in LIMITS if v in self.hidden],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> JobFilter:
        """Also reads the first version, which kept one value for each filter."""
        country, region, city = data["country"], data["region"], data["city"]
        if isinstance(country, str):
            region, city = (
                f"{country}/{region}" if isinstance(region, str) and region else region,
                f"{country}/{region}/{city}" if isinstance(city, str) and city else city)

        def several(value: Any) -> frozenset[Any]:
            return frozenset(value if isinstance(value, list) else [value] if value else [])

        return cls(
            texts=several(data["q"]), countries=several(country), regions=several(region),
            cities=several(city), levels=frozenset(data["level"]),
            sponsorship=data["sponsorship"], remote=data["remote"],
            companies=several(data["company_id"]),
            hidden=frozenset(data.get("hide", ())),       # not in filters saved before #216
        )


def region_path(place: Place) -> str:
    return f"{place.country}/{place.region}"


def city_path(place: Place) -> str:
    return f"{place.country}/{place.region or ''}/{place.city}"


@dataclass(frozen=True)
class _Row:
    id: int
    company_id: int
    company_name: str
    title: str
    facets: Facets


class _Wanted:
    """A JobFilter made ready for many comparisons."""

    def __init__(self, wanted: JobFilter) -> None:
        self.filter = wanted
        self.texts = [words for text in wanted.texts if (words := _words(text))]
        self.by_country: dict[str, set[str]] = {}        # country -> its chosen regions
        for path in wanted.regions:
            self.by_country.setdefault(path.split("/")[0], set()).add(path)
        self.narrowed: set[str] = set()                  # regions and countries with a city
        for path in wanted.cities:
            country, region, _ = path.split("/", 2)
            self.narrowed |= {country, f"{country}/{region}"}

    def has_place(self, place: Place) -> bool:
        if place.country is None or place.country not in self.filter.countries:
            return False
        regions = self.by_country.get(place.country)
        if regions and region_path(place) not in regions:
            return False
        scope = f"{place.country}/{place.region or ''}" if regions else place.country
        return scope not in self.narrowed or city_path(place) in self.filter.cities

    def places_fit(self, places: tuple[Place, ...]) -> bool:
        if not self.filter.countries:
            return True
        if UNSTATED in self.filter.countries and all(p.country is None for p in places):
            return True
        return any(self.has_place(place) for place in places)

    def fits(self, row: _Row) -> bool:
        wanted, facets = self.filter, row.facets
        if wanted.companies and row.company_id not in wanted.companies:
            return False
        if wanted.remote and not facets.remote:
            return False
        if wanted.hidden & facets.limits:
            return False
        if wanted.levels and facets.level not in wanted.levels:
            return False
        if wanted.sponsorship == "not_refused":
            if facets.sponsorship == "refused":
                return False
        elif wanted.sponsorship and facets.sponsorship != wanted.sponsorship:
            return False
        return self.places_fit(facets.places) and (
            not self.texts or any(_text_fits(row.title, text) for text in self.texts))


def _text_fits(title: str, wanted: list[str]) -> bool:
    """Every word typed starts a word of the title: "prog man" finds "Program Manager"."""
    words = _words(title)
    return all(any(word.startswith(w) for word in words) for w in wanted)


class PostingsSearch:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._read: dict[int, tuple[tuple[Any, ...], Facets]] = {}

    def ids(self, clause: str, params: list[Any], order: str, wanted: JobFilter,
            conn: sqlite3.Connection | None = None) -> list[int]:
        """Row ids of the postings that fit, in `order`. `clause` is SQL over `p`. With
        `conn`, as its open transaction sees them."""
        view = _Wanted(wanted)
        return [row.id for row in self._rows(clause, params, order, conn) if view.fits(row)]

    def options(self, clause: str, params: list[Any], wanted: JobFilter) -> dict[str, Any]:
        """What each filter can be set to, with counts. The count of a choice is how many
        postings have it, among those that fit the other filters. Regions are those of the
        chosen countries; cities those of the chosen regions, or of a country without one."""
        rows = self._rows(clause, params, "p.id")

        def fitting(**cleared: Any) -> list[_Row]:
            view = _Wanted(replace(wanted, **cleared))
            return [row for row in rows if view.fits(row)]

        none: frozenset[str] = frozenset()
        by_country = fitting(countries=none, regions=none, cities=none)
        countries = Counter(c for row in by_country
                            for c in {p.country for p in row.facets.places if p.country})
        unstated = sum(all(p.country is None for p in r.facets.places) for r in by_country)
        regions = cities = Counter[str]()
        if wanted.countries:
            in_country = _Wanted(JobFilter(countries=wanted.countries))
            regions = Counter(path for row in fitting(regions=none, cities=none) for path in {
                region_path(p) for p in row.facets.places if p.region and in_country.has_place(p)})
            in_region = _Wanted(replace(in_country.filter, regions=wanted.regions))
            cities = Counter(path for row in fitting(cities=none) for path in {
                city_path(p) for p in row.facets.places if p.city and in_region.has_place(p)})
        levels = Counter(r.facets.level for r in fitting(levels=frozenset()))
        sponsorship = Counter(r.facets.sponsorship for r in fitting(sponsorship=""))
        limits = Counter(v for r in fitting(hidden=none) for v in r.facets.limits)
        by_company = fitting(companies=frozenset())
        names = {r.company_id: r.company_name for r in by_company}
        companies = Counter(r.company_id for r in by_company)
        return {
            "countries": _listed(countries) + (
                [{"value": UNSTATED, "count": unstated}] if unstated else []),
            "regions": _listed(regions),
            "cities": _listed(cities),
            "levels": [{"value": v, "count": levels[v]} for v in LEVELS],
            "sponsorship": [{"value": v, "count": sponsorship[v]} for v in SPONSORSHIP],
            "limits": [{"value": v, "count": limits[v]} for v in LIMITS],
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
            logger.debug("Read what the texts say of %d postings", len(ids))


def _listed(counts: Counter[str]) -> list[dict[str, Any]]:
    return [{"value": v, "count": n}
            for v, n in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]


__all__ = ["UNSTATED", "JobFilter", "PostingsSearch"]
