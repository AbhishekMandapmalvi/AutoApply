"""Read a Workday employer's postings from its sitemap (SAD-TASK-032 section 13.3).

Only the sitemap that the employer's own robots.txt names for the watched site is
read; no JSON endpoint and no search page is called. Every request goes through
the request guard, and a human check or a 401/403 ends monitoring.

A real sitemap holds page addresses only (no title, date or location element), so
the title and the place are read back from the address: punctuation is lost, the
place is the primary one only and there is no description.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import SplitResult, unquote, urlsplit

from core.request_guard import (
    ChallengeBlocked,
    DisallowedByRules,
    GuardResponse,
    RequestFailed,
    RequestGuard,
)
from monitor.models import FeedError, FeedFormatError, FeedResult, Platform, PostingRecord

logger = logging.getLogger(__name__)

_DOMAINS = ("myworkdayjobs.com", "myworkdaysite.com")
_HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")
_POSSIBLE_LIMIT = 100
_MAX_CHILDREN = 10


class TenantRefused(DisallowedByRules):
    """The tenant will not be read. `code` becomes the company's reason_code."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code          # challenge_page | request_failed


def _split_board(board_id: str) -> tuple[str, str]:
    """(host, "/path/of/the/site") of ``host/site`` or ``host/recruiting/tenant/site``.

    The whole path identifies the employer: myworkdaysite.com hosts are shared.
    """
    host, *path = board_id.strip().strip("/").split("/")
    host = host.lower()
    if (not path or any(part in ("", ".", "..") for part in path) or not _HOST.fullmatch(host)
            or not any(host == d or host.endswith("." + d) for d in _DOMAINS)):
        logger.warning("workday board is not usable")
        raise FeedError("unusable Workday board")
    return host, "/" + "/".join(path)


def _on_host(url: str, host: str) -> SplitResult | None:
    """The parts of an https address on `host`, or None."""
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname != host or parts.port not in (None, 443):
            return None
    except ValueError:
        logger.debug("an address in a Workday file cannot be parsed")
        return None
    return parts


def _sitemap_url(rules: str, host: str, site_path: str) -> str:
    wanted = f"{site_path}/sitemap.xml".casefold()
    for line in rules.splitlines():
        field, colon, value = line.partition(":")
        if not colon or field.strip().lstrip("\ufeff").lower() != "sitemap":
            continue
        url = value.strip()
        parts = _on_host(url, host)
        if parts is not None and parts.path.casefold().endswith(wanted):
            return url
    logger.warning("workday robots.txt names no sitemap for the site host=%s", host)
    raise DisallowedByRules(f"no sitemap for this site in the rules of {host}")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse(content: bytes) -> ET.Element:
    """Entity declarations are refused. NUL bytes are refused too, so a UTF-16
    document cannot hide one from the byte check."""
    upper = content.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper or b"\x00" in content:
        raise FeedFormatError("the sitemap has a document type or is not UTF-8")
    try:
        return ET.fromstring(content)
    except (ET.ParseError, ValueError, LookupError) as exc:
        raise FeedFormatError("the sitemap is not XML") from exc


def _entries(root: ET.Element, tag: str) -> Iterator[tuple[str, str]]:
    """(loc, lastmod) of every `tag` element directly below the root."""
    for element in root:
        if _local(element.tag) != tag:
            continue
        values = {_local(child.tag): (child.text or "").strip() for child in element}
        if values.get("loc"):
            yield values["loc"], values.get("lastmod", "")


def _utc(value: str) -> str | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        logger.debug("ignoring a lastmod that cannot be read")
        return None


def _words(slug: str) -> str:
    """``---`` stood for " - ", any other run of ``-`` for one break between words."""
    parts = unquote(slug).split("---")
    return " - ".join(" ".join(part.replace("-", " ").split()) for part in parts).strip(" -")


def _posting(board_id: str, host: str, job_prefix: str,
             url: str, lastmod: str) -> PostingRecord | None:
    """The record of one job address of this site, or None for any other address."""
    parts = _on_host(url, host)
    if parts is None:
        return None
    position = parts.path.casefold().find(job_prefix)
    if position < 0:
        return None
    segments = [s for s in parts.path[position + len(job_prefix):].split("/") if s]
    if not segments:
        return None
    slug, underscore, posting_id = segments[-1].rpartition("_")
    if not underscore or not posting_id:
        slug = posting_id = segments[-1]
    return PostingRecord(
        platform=Platform.WORKDAY,
        board_id=board_id,
        posting_id=posting_id,
        title=_words(slug) or posting_id,
        url=url,
        apply_url=url,
        location=_words(segments[0]) if len(segments) > 1 else "",
        updated_at=_utc(lastmod),
    )


class WorkdayReader:
    platform = Platform.WORKDAY

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        """Raises TenantRefused, DisallowedByRules, FeedFormatError or FeedError;
        other GuardErrors pass through."""
        host, site_path = _split_board(board_id)
        try:
            return self._read(board_id, host, site_path, etag, last_modified)
        except ChallengeBlocked as exc:
            logger.warning("workday tenant shows a human check host=%s", host)
            raise TenantRefused(f"human check at {host}", "challenge_page") from exc
        except RequestFailed as exc:
            if exc.status not in (401, 403):
                raise
            logger.warning("workday tenant refused host=%s status=%s", host, exc.status)
            raise TenantRefused(f"HTTP {exc.status} from {host}", "request_failed") from exc

    def _read(self, board_id: str, host: str, site_path: str,
              etag: str | None, last_modified: str | None) -> FeedResult:
        rules = self.guard.get(f"https://{host}/robots.txt").text()
        response: GuardResponse = self.guard.get(
            _sitemap_url(rules, host, site_path), etag=etag, last_modified=last_modified)
        new_etag = response.headers.get("etag")
        new_modified = response.headers.get("last-modified")
        if response.not_modified:
            logger.info("workday sitemap unchanged board=%s", board_id)
            return FeedResult(not_modified=True, etag=new_etag or etag,
                              last_modified=new_modified or last_modified)

        root = _parse(response.content)
        if _local(root.tag) == "sitemapindex":
            entries = self._children(root, host)
            # The index can stay the same while a child changes: never ask with its validators.
            new_etag = new_modified = None
        elif _local(root.tag) == "urlset":
            entries = list(_entries(root, "url"))
        else:
            raise FeedFormatError("the response is not a sitemap")

        job_prefix = f"{site_path}/job/".casefold()
        postings: dict[str, PostingRecord] = {}
        for url, lastmod in entries:
            record = _posting(board_id, host, job_prefix, url, lastmod)
            if record is not None:
                postings.setdefault(record.posting_id, record)
        if not postings:
            # Never "all postings gone".
            logger.warning("workday sitemap lists no postings board=%s", board_id)
            raise FeedFormatError("the sitemap lists no postings")

        logger.info("workday sitemap read board=%s postings=%d", board_id, len(postings))
        # The one real sitemap seen held exactly 100 entries, so a list that long may be
        # cut off. Closing what it omits would drop postings that are still open.
        partial = len(entries) >= _POSSIBLE_LIMIT
        if partial:
            logger.info("workday sitemap may be cut off board=%s entries=%d",
                        board_id, len(entries))
        return FeedResult(postings=tuple(postings.values()), etag=new_etag,
                          last_modified=new_modified, partial=partial)

    def _children(self, root: ET.Element, host: str) -> list[tuple[str, str]]:
        """The entries of every child of a sitemap index (one level), or an error."""
        urls = [url for url, _ in _entries(root, "sitemap")]
        if not urls or len(urls) > _MAX_CHILDREN:
            raise FeedFormatError(f"the sitemap index has {len(urls)} children")
        if any(_on_host(url, host) is None for url in urls):
            raise FeedFormatError("the sitemap index points to another host")
        entries: list[tuple[str, str]] = []
        for url in urls:
            child = _parse(self.guard.get(url).content)
            if _local(child.tag) != "urlset":
                raise FeedFormatError("a child of the sitemap index is not a list of pages")
            entries.extend(_entries(child, "url"))
        return entries


def create_reader(guard: RequestGuard) -> WorkdayReader:
    return WorkdayReader(guard)
