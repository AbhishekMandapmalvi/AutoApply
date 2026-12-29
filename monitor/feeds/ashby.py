"""Reader for Ashby's public job-board feed (#138, SAD-TASK-032 section 5.3).

A board arrives as one document of several megabytes that holds every
description twice, as HTML and as plain text. The HTML copy is dropped while
the document is being parsed, so each description is kept once.

A board is read completely or not at all: a partial list would make the
missing postings look closed.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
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

FEED_URL = "https://api.ashbyhq.com/posting-api/job-board/{board}"
TIMEOUT = 90.0
MAX_BYTES = 32 * 1024 * 1024

_BLOCK_TAGS = frozenset({"br", "div", "h1", "h2", "h3", "h4", "h5", "h6",
                         "li", "ol", "p", "table", "tr", "ul"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def _drop_html_copy(obj: dict[str, Any]) -> dict[str, Any]:
    """json object hook: free the HTML description as soon as a posting is parsed."""
    plain = obj.get("descriptionPlain")
    if isinstance(plain, str) and plain.strip():
        obj.pop("descriptionHtml", None)
    return obj


def _text(job: dict[str, Any], key: str) -> str:
    value = job.get(key)
    return value.strip() if isinstance(value, str) else ""


def _is_web_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        logger.debug("ashby posting has a web address that cannot be read")
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _utc(value: str) -> str | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        logger.debug("ignoring an ashby publishedAt that cannot be read")
        return None


def _locations(job: dict[str, Any]) -> str:
    """The main location and every secondary one, joined with "; "."""
    secondary = job.get("secondaryLocations")
    names = [_text(job, "location")]
    if isinstance(secondary, list):
        names += [_text(item, "location") for item in secondary if isinstance(item, dict)]
    return "; ".join(dict.fromkeys(name for name in names if name))


def _record(board_id: str, job: dict[str, Any]) -> PostingRecord:
    posting_id, title, url = _text(job, "id"), _text(job, "title"), _text(job, "jobUrl")
    apply_url = _text(job, "applyUrl") or url
    if not (posting_id and title and _is_web_url(url) and _is_web_url(apply_url)):
        raise FeedFormatError("a posting is missing its id, title or web address")
    remote = job.get("isRemote")
    description = _text(job, "descriptionPlain")
    if not description:
        description = _html_to_text(_text(job, "descriptionHtml"))
    return PostingRecord(
        platform=Platform.ASHBY,
        board_id=board_id,
        posting_id=posting_id,
        title=title,
        url=url,
        apply_url=apply_url,
        location=_locations(job),
        department=_text(job, "department") or _text(job, "team"),
        published_at=_utc(_text(job, "publishedAt")),
        description_text=description,
        remote=remote if isinstance(remote, bool) else None,
    )


def _parse(board_id: str, content: str) -> tuple[PostingRecord, ...]:
    try:
        data = json.loads(content, object_hook=_drop_html_copy)
    except (ValueError, RecursionError) as exc:
        raise FeedFormatError("the feed is not complete JSON") from exc
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise FeedFormatError("the feed has no list of jobs")
    records = []
    for job in jobs:
        if not isinstance(job, dict):
            raise FeedFormatError("a posting is not an object")
        if job.get("isListed") is False:
            continue
        records.append(_record(board_id, job))
    return tuple(records)


class AshbyReader:
    platform = Platform.ASHBY

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        """Read a board. Raises BoardNotFound or FeedFormatError; GuardError passes through."""
        if board_id in ("", ".", ".."):
            logger.warning("ashby board name is not usable board=%r", board_id)
            raise BoardNotFound("not a board name")
        url = FEED_URL.format(board=quote(board_id, safe=""))
        try:
            response = self.guard.get(url, etag=etag, last_modified=last_modified,
                                      timeout=TIMEOUT, max_bytes=MAX_BYTES)
        except RequestFailed as exc:
            if exc.status == 404:
                logger.warning("ashby board not found board=%r", board_id)
                raise BoardNotFound(f"no Ashby board {board_id!r}") from exc
            logger.warning("ashby feed request failed board=%r code=%s", board_id, exc.code)
            raise
        new_etag = response.headers.get("etag")
        new_modified = response.headers.get("last-modified")
        if response.not_modified:
            logger.debug("ashby board unchanged board=%r", board_id)
            return FeedResult(not_modified=True, etag=new_etag or etag,
                              last_modified=new_modified or last_modified)
        try:
            content = response.content.decode("utf-8-sig")
            del response                        # the raw bytes are not needed while parsing
            postings = _parse(board_id, content)
        except UnicodeDecodeError as exc:
            logger.warning("ashby feed is not UTF-8 board=%r", board_id)
            raise FeedFormatError("the feed is not UTF-8") from exc
        except FeedFormatError as exc:
            logger.warning("ashby feed rejected board=%r reason=%s", board_id, exc)
            raise
        if not postings:
            logger.info("ashby board has no listed postings board=%r", board_id)
        return FeedResult(postings=postings, etag=new_etag, last_modified=new_modified)


def create_reader(guard: RequestGuard) -> AshbyReader:
    return AshbyReader(guard)
