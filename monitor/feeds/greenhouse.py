"""Read a company's public Greenhouse job board (SAD-TASK-032 section 5.3).

Every request goes through the request guard. A response that cannot be read in
full raises; a partial list is never returned, because postings missing from it
would be closed. Feed text is untrusted and is returned as plain text.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urlsplit

from core.request_guard import RequestFailed, RequestGuard
from monitor.models import (
    BoardNotFound,
    FeedFormatError,
    FeedResult,
    Platform,
    PostingRecord,
)

logger = logging.getLogger(__name__)

_FEED_URL = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"

_BLOCK_TAGS = frozenset({
    "address", "article", "blockquote", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "li", "ol", "p", "pre", "section", "table", "tr", "ul",
})
_SKIPPED_TAGS = frozenset({"script", "style"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def _plain_text(content: str) -> str:
    """The feed sends its HTML entity-escaped: unescape once, then drop the tags."""
    extractor = _TextExtractor()
    extractor.feed(unescape(content))
    extractor.close()
    lines = (re.sub(r"\s+", " ", line).strip() for line in "".join(extractor.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def _utc(value: Any) -> str | None:
    """An offset timestamp as UTC 'YYYY-MM-DDTHH:MM:SSZ', or None if it cannot be read."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError("no time zone")
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError):
        logger.debug("ignoring a timestamp that cannot be read")
        return None


def _string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _is_web_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        logger.debug("a posting address cannot be parsed")
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _posting(board_id: str, job: Any) -> PostingRecord:
    if not isinstance(job, dict):
        raise FeedFormatError("a job is not an object")
    posting_id = job.get("id")
    if not isinstance(posting_id, int | str) or isinstance(posting_id, bool) or posting_id == "":
        raise FeedFormatError("a job has no id")
    title = _string(job.get("title"))
    url = _string(job.get("absolute_url"))
    if not title or not _is_web_url(url):
        raise FeedFormatError(f"job {posting_id} has no title or web address")

    location = job.get("location")
    location_name = _string(location.get("name")) if isinstance(location, dict) else ""
    departments = job.get("departments")
    names = [
        _string(item.get("name"))
        for item in (departments if isinstance(departments, list) else [])
        if isinstance(item, dict)
    ]
    return PostingRecord(
        platform=Platform.GREENHOUSE,
        board_id=board_id,
        posting_id=str(posting_id),
        title=title,
        url=url,
        apply_url=url,
        location=location_name,
        department=", ".join(name for name in names if name),
        published_at=_utc(job.get("first_published")),
        updated_at=_utc(job.get("updated_at")),
        description_text=_plain_text(_string(job.get("content"))),
        remote=True if "remote" in location_name.lower() else None,
    )


class GreenhouseReader:
    platform = Platform.GREENHOUSE

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        """Raises BoardNotFound or FeedFormatError; GuardError passes through."""
        # An empty or dot segment would address a different path, not a board.
        if board_id.strip() in ("", ".", ".."):
            logger.warning("greenhouse board name is not usable")
            raise BoardNotFound("unusable board name")
        url = _FEED_URL.format(board=quote(board_id, safe=""))
        try:
            response = self.guard.get(url, etag=etag, last_modified=last_modified)
        except RequestFailed as exc:
            if exc.status != 404:
                raise
            logger.warning("greenhouse board not found board=%s", board_id)
            raise BoardNotFound(f"no Greenhouse board {board_id}") from exc

        new_etag = response.headers.get("etag")
        new_modified = response.headers.get("last-modified")
        if response.not_modified:
            logger.info("greenhouse board unchanged board=%s", board_id)
            return FeedResult(not_modified=True, etag=new_etag or etag,
                              last_modified=new_modified or last_modified)

        try:
            data = response.json()
            jobs = data.get("jobs") if isinstance(data, dict) else None
            if not isinstance(jobs, list):
                raise FeedFormatError("no job list in the response")
            postings = tuple(_posting(board_id, job) for job in jobs)
        except (ValueError, RecursionError) as exc:
            logger.warning("greenhouse response is not JSON board=%s", board_id)
            raise FeedFormatError("response is not JSON") from exc
        except FeedFormatError as exc:
            logger.warning("greenhouse response is malformed board=%s reason=%s", board_id, exc)
            raise

        logger.info("greenhouse board read board=%s postings=%d", board_id, len(postings))
        return FeedResult(postings=postings, etag=new_etag, last_modified=new_modified)


def create_reader(guard: RequestGuard) -> GreenhouseReader:
    return GreenhouseReader(guard)
