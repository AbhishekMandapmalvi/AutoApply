"""Lever job-board feed reader (SAD-TASK-032 section 5.3).

Reads ``api.lever.co/v0/postings/{board}?mode=json`` through the request guard,
which applies the host's bot rules, its crawl delay and the retries. Feed text is
untrusted: it is converted to plain text and never interpreted.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote

from core.request_guard import RequestFailed, RequestGuard
from monitor.models import (
    BoardNotFound,
    FeedFormatError,
    FeedResult,
    Platform,
    PostingRecord,
)

logger = logging.getLogger(__name__)

_FEED_URL = "https://api.lever.co/v0/postings/{board}?mode=json"
_BLOCK_TAGS = frozenset({"br", "div", "p", "li", "ul", "ol", "tr", "h1", "h2", "h3",
                         "h4", "h5", "h6"})
_REMOTE = {"remote": True, "hybrid": False, "onsite": False, "on-site": False}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)


def _tidy(text: str) -> str:
    """Collapse runs of spaces and blank lines."""
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return _tidy("".join(parser.parts))


def _string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _plain_or_html(item: Mapping[str, Any], plain_key: str, html_key: str) -> str:
    plain = _string(item.get(plain_key))
    return _tidy(plain) if plain else _html_to_text(_string(item.get(html_key)))


def _description(item: Mapping[str, Any]) -> str:
    """Intro, the headed lists (requirements and so on) and the closing text."""
    sections = [_plain_or_html(item, "descriptionPlain", "description")]
    lists = item.get("lists")
    for entry in lists if isinstance(lists, list) else []:
        if isinstance(entry, dict):
            heading = _string(entry.get("text"))
            body = _html_to_text(_string(entry.get("content")))
            sections.append("\n".join(part for part in (heading, body) if part))
    sections.append(_plain_or_html(item, "additionalPlain", "additional"))
    return "\n\n".join(section for section in sections if section)


def _location(categories: Mapping[str, Any]) -> str:
    """The main location first, then any others the posting lists."""
    others = categories.get("allLocations")
    names = [categories.get("location"), *(others if isinstance(others, list) else [])]
    return "; ".join(dict.fromkeys(n for n in map(_string, names) if n))


def _salary(item: Mapping[str, Any]) -> str | None:
    salary = item.get("salaryRange")
    if isinstance(salary, dict):
        amounts = [f"{v:,.0f}" for v in (salary.get("min"), salary.get("max"))
                   if isinstance(v, int | float) and not isinstance(v, bool) and v > 0]
        if amounts:
            interval = _string(salary.get("interval")).removesuffix("-salary").replace("-", " ")
            parts = (_string(salary.get("currency")), " - ".join(amounts), interval)
            return " ".join(part for part in parts if part)
    return _tidy(_string(item.get("salaryDescriptionPlain"))) or None


def _timestamp(milliseconds: Any) -> str | None:
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, int | float):
        return None
    try:
        moment = datetime.fromtimestamp(milliseconds / 1000, UTC)
    except (OverflowError, OSError, ValueError):
        logger.debug("ignoring a posting date that is out of range")
        return None
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _web_url(value: Any) -> str:
    url = _string(value)
    return url if url.lower().startswith(("https://", "http://")) else ""


def _record(board_id: str, item: Any) -> PostingRecord:
    if not isinstance(item, dict):
        raise FeedFormatError("a posting is not an object")
    posting_id, title = _string(item.get("id")), _string(item.get("text"))
    url = _web_url(item.get("hostedUrl"))
    if not (posting_id and title and url):
        raise FeedFormatError("a posting has no id, title or web address")
    raw = item.get("categories")
    categories: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
    return PostingRecord(
        platform=Platform.LEVER,
        board_id=board_id,
        posting_id=posting_id,
        title=title,
        url=url,
        apply_url=_web_url(item.get("applyUrl")) or url,
        location=_location(categories),
        department=_string(categories.get("department")) or _string(categories.get("team")),
        published_at=_timestamp(item.get("createdAt")),
        description_text=_description(item),
        salary_text=_salary(item),
        remote=_REMOTE.get(_string(item.get("workplaceType")).lower()),
    )


class LeverReader:
    platform = Platform.LEVER

    def __init__(self, guard: RequestGuard) -> None:
        self.guard = guard

    def fetch(self, board_id: str, *, etag: str | None = None,
              last_modified: str | None = None) -> FeedResult:
        """Raises BoardNotFound (404 or an empty list), FeedFormatError; other
        GuardError passes through unchanged."""
        if board_id in ("", ".", ".."):
            raise BoardNotFound("not a board name")
        url = _FEED_URL.format(board=quote(board_id, safe=""))
        try:
            response = self.guard.get(url, etag=etag, last_modified=last_modified)
        except RequestFailed as exc:
            if exc.status == 404:
                raise BoardNotFound("no such Lever board") from exc
            raise
        if response.not_modified:
            return FeedResult(
                not_modified=True,
                etag=response.headers.get("etag") or etag,
                last_modified=response.headers.get("last-modified") or last_modified,
            )
        try:
            items = response.json()
        except (ValueError, RecursionError) as exc:
            raise FeedFormatError("the feed is not valid JSON") from exc
        if not isinstance(items, list):
            raise FeedFormatError("the feed is not a list")
        if not items:
            # Lever answers an unknown or unused company with an empty list.
            raise BoardNotFound("Lever returned an empty list")
        postings = tuple(_record(board_id, item) for item in items)
        logger.debug("Lever feed parsed: %d postings", len(postings))
        return FeedResult(
            postings=postings,
            etag=response.headers.get("etag"),
            last_modified=response.headers.get("last-modified"),
        )


def create_reader(guard: RequestGuard) -> LeverReader:
    return LeverReader(guard)
