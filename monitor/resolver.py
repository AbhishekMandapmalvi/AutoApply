"""Work out which hiring platform and job board a company uses (SAD-TASK-032 5.3).

A careers URL that names a board is trusted over any guess. A bare company name
is guessed as a board id, which can hit an unrelated company that happens to use
the same id, so every result says how it was found (`ResolvedBoard.found_by`).

Only the published job feeds are requested, always through the request guard.
Company careers pages and Workday are never fetched.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

from core.request_guard import (
    GuardError,
    RequestFailed,
    RequestGuard,
    ResponseTooLarge,
    RulesUnavailable,
)
from monitor.models import FOUND_BY_NAME_GUESS, FOUND_BY_URL, Platform, Resolution

logger = logging.getLogger(__name__)

_MAX_NAME = 200
_MAX_URL = 2000
_ASHBY_TIMEOUT = 90.0

_FEEDS = {
    Platform.GREENHOUSE: "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    Platform.ASHBY: "https://api.ashbyhq.com/posting-api/job-board/{}",
    Platform.LEVER: "https://api.lever.co/v0/postings/{}?mode=json",
}
# Public hosts whose first path segment is the board id.
_BOARD_HOSTS = {
    "boards.greenhouse.io": Platform.GREENHOUSE,
    "job-boards.greenhouse.io": Platform.GREENHOUSE,
    "jobs.ashbyhq.com": Platform.ASHBY,
    "jobs.lever.co": Platform.LEVER,
}
# Feed hosts: the path in front of the board id.
_API_HOSTS = {
    "boards-api.greenhouse.io": (Platform.GREENHOUSE, ("v1", "boards")),
    "api.ashbyhq.com": (Platform.ASHBY, ("posting-api", "job-board")),
    "api.lever.co": (Platform.LEVER, ("v0", "postings")),
}
_WORKDAY_DOMAINS = ("myworkdayjobs.com", "myworkdaysite.com")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal")

_BOARD_ID = re.compile(r"(?!\.+$)[A-Za-z0-9_.-]{1,100}")
_LANGUAGE = re.compile(r"[A-Za-z]{2}-[A-Za-z]{2}")
# "scheme:" directly followed by text; "Name: Something" stays a company name.
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:(?!\s)")


class InvalidTarget(ValueError):
    code = "invalid_url"


class _LocalTarget(InvalidTarget):
    """A private or loopback address."""


@dataclass(frozen=True)
class ResolvedBoard(Resolution):
    """A Resolution that also says how the board was found."""
    found_by: str = ""      # FOUND_BY_URL, FOUND_BY_NAME_GUESS, or "" if not found
    retryable: bool = False     # the failure can pass: worth looking up again


def _can_pass(error: GuardError) -> bool:
    """Whether a failure is temporary. A refusal by the site's rules, a human
    check, a blocked address and an answer that will not change are not."""
    if isinstance(error, RulesUnavailable):
        return True
    if not isinstance(error, RequestFailed) or isinstance(error, ResponseTooLarge):
        return False
    return error.status is None or error.status in (408, 429) or error.status >= 500


def _unsupported(reason: str, platform: Platform | None = None,
                 board_id: str | None = None, found_by: str = "",
                 retryable: bool = False) -> ResolvedBoard:
    return ResolvedBoard(platform, board_id, "not_yet_supported",
                         reason_code=reason, found_by=found_by, retryable=retryable)


def _is_local(host: str) -> bool:
    """A loopback or private address literal, or a name that only means this network."""
    host = unicodedata.normalize("NFKC", host).rstrip(".").lower()
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
        return True
    address: ipaddress.IPv4Address | ipaddress.IPv6Address
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        # Short, octal, hex and integer spellings of IPv4 (127.1, 0x7f000001).
        if not re.fullmatch(r"(0x[0-9a-f]+|\d+)(\.(0x[0-9a-f]+|\d+)){0,3}", host):
            return False
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            logger.debug("a numeric host is not a valid address")
            return True
    address = getattr(address, "ipv4_mapped", None) or address
    return not address.is_global or address.is_multicast


def _split_url(value: str) -> SplitResult | None:
    """The parts of `value` if it is a URL (with or without scheme), None for a name."""
    if _SCHEME.match(value):
        url = value
    else:
        head = re.split(r"[/?#]", value, maxsplit=1)[0]
        looks_like_url = not any(c.isspace() for c in value) and (
            head.lower() in _BOARD_HOSTS
            or _is_local(head.split(":", 1)[0])
            or ("." in head and head != value)
        )
        if not looks_like_url:
            return None
        url = "https://" + value
    if any(c <= " " or c == "\x7f" or c == "\\" for c in url):
        raise InvalidTarget("invalid characters in URL")
    try:
        parts = urlsplit(url)
        _ = parts.port      # raises for a bad port
    except ValueError:
        raise InvalidTarget("invalid URL") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise InvalidTarget("only http and https URLs are accepted")
    if not parts.hostname or "@" in parts.netloc:
        raise InvalidTarget("invalid host")
    return parts


def _from_url(parts: SplitResult) -> tuple[Platform | None, str | None]:
    """(platform, board id) named by a URL, without any request."""
    host = (parts.hostname or "").rstrip(".").lower()
    path = [unquote(p) for p in parts.path.split("/") if p]

    if host in _WORKDAY_DOMAINS or host.endswith(tuple("." + d for d in _WORKDAY_DOMAINS)):
        if path and _LANGUAGE.fullmatch(path[0]):
            path = path[1:]
        # myworkdaysite.com/recruiting/{tenant}/{site} shares a host between employers.
        size = 3 if path[:1] == ["recruiting"] else 1
        site = path[:size]
        named = len(site) == size and all(_BOARD_ID.fullmatch(s) for s in site)
        return Platform.WORKDAY, "/".join([host, *site]) if named else None

    platform: Platform | None = None
    board: str | None = None
    if host in _BOARD_HOSTS:
        platform = _BOARD_HOSTS[host]
        if platform == Platform.GREENHOUSE and path[:1] == ["embed"]:
            board = parse_qs(parts.query).get("for", [None])[0]
        elif path:
            board = path[0]
    elif host in _API_HOSTS:
        platform, prefix = _API_HOSTS[host]
        if tuple(path[:len(prefix)]) == prefix and len(path) > len(prefix):
            board = path[len(prefix)]

    if board is None or not _BOARD_ID.fullmatch(board):
        return None, None
    return platform, board


def _guesses(name: str) -> list[str]:
    """Board ids a company name may use: words joined, then hyphenated."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain.replace("'", ""))
    joined = "".join(words)
    if not joined or len(joined) > 100:
        return []
    return list(dict.fromkeys((joined, "-".join(words)[:100])))


class Resolver:
    def __init__(self, guard: RequestGuard, supported: Collection[str]) -> None:
        """`supported` = platform names that have a feed reader. A detected platform
        not in it is 'not_yet_supported' (Workday: needs_sign_in=True,
        reason 'workday_from_m6'). Unknown sites: reason 'unknown_platform'."""
        self.guard = guard
        self.supported = supported

    @staticmethod
    def validate(name_or_url: str) -> str:
        """Pure, no network: trimmed input, or InvalidTarget for a non-http(s) URL,
        a private/loopback literal, or an empty or over-long value."""
        value = name_or_url.strip() if isinstance(name_or_url, str) else ""
        if not value:
            raise InvalidTarget("empty value")
        if len(value) > _MAX_URL:
            raise InvalidTarget("value is too long")
        parts = _split_url(value)
        if parts is None:
            if len(value) > _MAX_NAME:
                raise InvalidTarget("name is too long")
        elif _is_local(parts.hostname or ""):
            raise _LocalTarget("private or loopback address")
        return value

    def resolve(self, name_or_url: str) -> Resolution:
        """Network; never raises. A URL is parsed first; a bare name is tried as a board slug on
        Greenhouse, Ashby, Lever in that order. GuardError: status
        'not_yet_supported', reason = the error's code."""
        try:
            result = self._resolve(name_or_url)
        except Exception:
            logger.exception("resolving failed")
            result = _unsupported("request_failed")
        logger.info("resolved platform=%s status=%s reason=%s found_by=%s",
                    result.platform, result.status, result.reason_code, result.found_by or "-")
        return result

    def _resolve(self, name_or_url: str) -> ResolvedBoard:
        try:
            value = self.validate(name_or_url)
        except InvalidTarget as exc:
            logger.warning("target refused: %s", exc)
            local = isinstance(exc, _LocalTarget)
            return _unsupported("blocked_address" if local else "unknown_platform")
        parts = _split_url(value)
        if parts is None:
            return self._guess(value)

        platform, board = _from_url(parts)
        if platform == Platform.WORKDAY:
            reason = None
            if platform.value not in self.supported:
                reason = "workday_from_m6"
            elif board is None:
                reason = "workday_needs_url"    # the address names no careers site
            return ResolvedBoard(platform, board,
                                 "not_yet_supported" if reason else "supported",
                                 needs_sign_in=True, reason_code=reason,
                                 found_by=FOUND_BY_URL)
        if platform is None or board is None:
            return _unsupported("unknown_platform")
        if platform.value not in self.supported:
            return _unsupported("unknown_platform", platform, board, FOUND_BY_URL)
        try:
            postings = self._postings(platform, board)
        except GuardError as exc:
            return _unsupported(exc.code, platform, board, FOUND_BY_URL, _can_pass(exc))
        # Lever answers an unknown board with an empty list.
        if postings is None or (platform == Platform.LEVER and not postings):
            return _unsupported("request_failed", platform, board, FOUND_BY_URL)
        return ResolvedBoard(platform, board, "supported", found_by=FOUND_BY_URL)

    def _guess(self, name: str) -> ResolvedBoard:
        """The first guessed board with postings; failing that, the first empty one."""
        empty: ResolvedBoard | None = None
        for platform in _FEEDS:
            if platform.value not in self.supported:
                continue
            for board in _guesses(name):
                try:
                    postings = self._postings(platform, board)
                except GuardError as exc:
                    # Stop: skipping an unchecked board could pick an unrelated one.
                    return _unsupported(exc.code, retryable=_can_pass(exc))
                if postings is None:
                    continue
                found = ResolvedBoard(platform, board, "supported",
                                      found_by=FOUND_BY_NAME_GUESS)
                if postings:
                    return found
                if platform != Platform.LEVER:
                    empty = empty or found
        return empty or _unsupported("unknown_platform")

    def _postings(self, platform: Platform, board: str) -> int | None:
        """Number of postings on the board, or None if there is no such board.
        Raises GuardError, including RequestFailed for an answer that is not a feed."""
        timeout = _ASHBY_TIMEOUT if platform == Platform.ASHBY else 30.0
        try:
            response = self.guard.get(_FEEDS[platform].format(board), timeout=timeout)
        except RequestFailed as exc:
            if exc.status == 404:
                return None
            raise
        try:
            data = response.json()
        except ValueError:
            raise RequestFailed("job feed is not JSON", response.status) from None
        if platform != Platform.LEVER:
            data = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(data, list):
            raise RequestFailed("job feed has an unexpected shape", response.status)
        return len(data)
