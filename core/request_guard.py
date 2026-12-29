"""The only way out to the network (SAD-TASK-032 section 2.1).

Every outbound request is checked against the host's robots.txt, paced per host
and refused when in doubt. This module is the compliance boundary of the
product: nothing here may solve, defeat or hide from a human check.

The default transport connects directly (no proxy) to an address it has just
verified, so a host cannot pass the check with one DNS answer and be reached
through another.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import math
import re
import socket
import ssl
import threading
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Protocol
from urllib.parse import SplitResult, urljoin, urlsplit

from core.clock import Clock, SystemClock

logger = logging.getLogger("autoapply.guard")

USER_AGENT = "job-feed-probe/0.1"
ROBOTS_TOKEN = "job-feed-probe"

_CONNECT_TIMEOUT = 10.0
_DEFAULT_TIMEOUT = 30.0
_DEFAULT_MAX_BYTES = 32 * 1024 * 1024
# Error pages are read at least this far, so a small caller limit cannot hide a human check.
_MIN_READ_LIMIT = 1024 * 1024
_ROBOTS_READ_LIMIT = 8 * 1024 * 1024
_ROBOTS_PARSE_LIMIT = 500 * 1024
_ROBOTS_TTL = 24 * 3600.0
_FAILURE_TTL = 300.0
_CHALLENGE_TTL = 24 * 3600.0
_MIN_INTERVAL = 1.0
_MAX_REDIRECTS = 5
_RETRY_WAITS = (2.0, 4.0)
_MAX_RETRY_AFTER = 60.0

_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_PORTS = {"http": 80, "https": 443}
_CHALLENGE_MARKERS = (
    b"challenges.cloudflare.com",
    b"cf-chl",
    b"cf_chl",
    b"just a moment",
    b'data-automation-id="cloudflare_error"',
)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")


class GuardError(Exception):
    """Base. `code` is a translation key suffix under common.errors."""
    code = "request_failed"


class DisallowedByRules(GuardError):
    code = "disallowed_by_rules"


class RulesUnavailable(GuardError):
    code = "rules_unavailable"


class BlockedAddress(GuardError):
    code = "blocked_address"


class ChallengeBlocked(GuardError):
    """The host answered with a human check. Never retried or worked around."""
    code = "challenge_page"


class RequestFailed(GuardError):
    code = "request_failed"

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class ResponseTooLarge(RequestFailed):
    code = "response_too_large"


@dataclass(frozen=True)
class Decision:
    url: str
    host: str
    path: str
    allowed: bool
    rule: str        # matched rule text, or "no_rule", "robots_4xx", "robots_unavailable",
    #                  "challenge"
    crawl_delay: float


@dataclass(frozen=True)
class GuardResponse:
    status: int                      # 2xx or 304
    url: str                         # final URL after redirects
    headers: Mapping[str, str]       # keys lower-cased
    content: bytes
    not_modified: bool = False

    def text(self) -> str:
        match = re.search(r"charset=\"?([\w.:-]+)", self.headers.get("content-type", ""), re.I)
        try:
            return self.content.decode(match.group(1) if match else "utf-8-sig", "replace")
        except LookupError:
            return self.content.decode("utf-8", "replace")

    def json(self) -> Any:
        """Raises ValueError."""
        return json.loads(self.content.decode("utf-8-sig"))


class Transport(Protocol):
    """One HTTP GET without redirects: (status, headers, body). Injected in tests."""
    def __call__(self, url: str, headers: Mapping[str, str], timeout: float,
                 max_bytes: int) -> tuple[int, Mapping[str, str], bytes]: ...


# ---------------------------------------------------------------------------
# URLs and addresses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Url:
    scheme: str
    host: str        # lower case, ASCII, no brackets
    port: int
    netloc: str
    path: str        # normalised, never empty
    query: str | None

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.netloc}"

    @property
    def target(self) -> str:
        return self.path if self.query is None else f"{self.path}?{self.query}"

    @property
    def full(self) -> str:
        return self.origin + self.target


def _normalise_escapes(value: str) -> str:
    """RFC 9309 2.2.2: decode escaped unreserved characters, escape non-ASCII."""
    def replace(match: re.Match[str]) -> str:
        if match.group(1) is None:
            return "".join(f"%{byte:02X}" for byte in match.group(0).encode("utf-8", "replace"))
        char = chr(int(match.group(1), 16))
        if char.isascii() and (char.isalnum() or char in "-._~"):
            return char
        return "%" + match.group(1).upper()

    return re.sub(r"%([0-9A-Fa-f]{2})|[^\x00-\x7f]+", replace, value)


def _remove_dot_segments(path: str) -> str:
    out: list[str] = []
    segments = path.split("/")[1:]
    for index, segment in enumerate(segments):
        if segment in (".", ".."):
            if segment == ".." and out:
                out.pop()
            if index == len(segments) - 1:
                out.append("")
        else:
            out.append(segment)
    return "/" + "/".join(out)


def _parse_url(url: str) -> _Url:
    """Normalised URL, so that the path checked is the path requested."""
    url = url.strip()
    if any(c <= " " or c == "\x7f" or c == "\\" for c in url):
        raise BlockedAddress("invalid characters in URL")
    try:
        parts: SplitResult = urlsplit(url)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").rstrip(".")
        port = parts.port
        if not host.isascii():
            host = host.encode("idna").decode("ascii").lower()
    except ValueError:  # UnicodeError is a ValueError
        raise BlockedAddress("invalid URL") from None
    if scheme not in _PORTS:
        raise BlockedAddress("only http and https are allowed")
    if "@" in parts.netloc or port == 0 or not re.fullmatch(r"[a-z0-9_.-]+|[0-9a-f:.]+", host):
        raise BlockedAddress("invalid host")
    port = port or _PORTS[scheme]
    netloc = f"[{host}]" if ":" in host else host
    if port != _PORTS[scheme]:
        netloc = f"{netloc}:{port}"
    path = _remove_dot_segments(_normalise_escapes(parts.path or "/"))
    has_query = "?" in url.split("#", 1)[0]
    query = _normalise_escapes(parts.query) if has_query else None
    return _Url(scheme, host, port, netloc, path, query)


def _is_public(address: str) -> bool:
    try:
        ip: Any = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        # IPv6 forms that carry an IPv4 address are judged by that address.
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip not in _GLOBAL_V6:
            return False
    return ip.is_global and not (ip.is_private or ip.is_loopback or ip.is_link_local
                                 or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _system_resolve(host: str) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]


def _public_addresses(host: str, resolve: Callable[[str], list[str]]) -> list[str]:
    """Every address of `host`, all public. Raises BlockedAddress, or OSError if unresolved."""
    try:
        ipaddress.ip_address(host)
        addresses = [host]
    except ValueError:
        try:
            addresses = resolve(host)
        except UnicodeError:
            raise BlockedAddress("invalid host") from None
    if not addresses:
        raise OSError("host did not resolve")
    if not all(_is_public(a) for a in addresses):
        raise BlockedAddress(f"{host} resolves to a non-public address")
    return addresses


# ---------------------------------------------------------------------------
# Default transport
# ---------------------------------------------------------------------------

def _is_challenge_header(headers: Mapping[str, str]) -> bool:
    return headers.get("cf-mitigated", "").strip().lower() == "challenge"


def _read_body(response: http.client.HTTPResponse, encoding: str, max_bytes: int,
               deadline: float, monotonic: Callable[[], float]) -> bytes:
    """Stream the body, decompressing as it arrives, and stop at `max_bytes`."""
    wbits = {"gzip": 16 + zlib.MAX_WBITS, "x-gzip": 16 + zlib.MAX_WBITS,
             "deflate": zlib.MAX_WBITS}.get(encoding, 0)
    decoder = zlib.decompressobj(wbits) if wbits else None
    out = bytearray()
    received = 0
    while True:
        chunk = response.read1(65536)
        if not chunk:
            break
        received += len(chunk)
        if monotonic() > deadline:
            raise TimeoutError("response took too long")
        if decoder is None:
            out += chunk
        while decoder is not None and chunk:
            if decoder.eof:                      # another gzip member, or padding
                if not chunk.strip(b"\0"):
                    break
                decoder = zlib.decompressobj(wbits)
            out += decoder.decompress(chunk, max_bytes - len(out) + 1)
            if len(out) > max_bytes:
                break
            chunk = decoder.unused_data if decoder.eof else decoder.unconsumed_tail
        if received > max_bytes or len(out) > max_bytes:
            raise ResponseTooLarge("response body is over the size limit")
    # read1() does not report a connection that closed early.
    if response.length or (decoder is not None and received and not decoder.eof):
        raise ConnectionError("response body was cut short")
    return bytes(out)


class _PinnedTransport:
    def __init__(self, resolve: Callable[[str], list[str]], clock: Clock) -> None:
        self._resolve = resolve
        self._clock = clock
        self._context: ssl.SSLContext | None = None

    def _tls(self) -> ssl.SSLContext:
        if self._context is None:
            context = ssl.create_default_context()
            try:
                import certifi
                context.load_verify_locations(certifi.where())
            except ImportError:
                logger.debug("certifi not installed; using system certificates only")
            self._context = context
        return self._context

    def _connect(self, host: str, port: int, timeout: float) -> socket.socket:
        # Resolved and checked here, and the connection goes to the checked address.
        error: OSError | None = None
        for address in _public_addresses(host, self._resolve):
            try:
                return socket.create_connection((address, port), timeout)
            except OSError as exc:
                logger.debug("connect to one address of %s failed: %s", host, type(exc).__name__)
                error = exc
        raise error or OSError("no address to connect to")

    def __call__(self, url: str, headers: Mapping[str, str], timeout: float,
                 max_bytes: int) -> tuple[int, Mapping[str, str], bytes]:
        parts = _parse_url(url)
        deadline = self._clock.monotonic() + max(60.0, timeout * 4)
        connect_timeout = min(_CONNECT_TIMEOUT, timeout)
        sock = self._connect(parts.host, parts.port, connect_timeout)
        try:
            if parts.scheme == "https":
                sock = self._tls().wrap_socket(sock, server_hostname=parts.host)
            sock.settimeout(timeout)
            connection = http.client.HTTPConnection(parts.host, parts.port)
            connection.sock = sock
            connection.request("GET", parts.target, headers={**headers, "Host": parts.netloc})
            response = connection.getresponse()
            out: dict[str, str] = {}
            for name, value in response.getheaders():
                key = name.lower()
                out[key] = f"{out[key]}, {value}" if key in out else value
            status = response.status
            if _is_challenge_header(out):
                return status, out, b""          # refused whatever the body says
            encoding = out.get("content-encoding", "").strip().lower()
            if encoding not in ("", "identity", "gzip", "x-gzip", "deflate"):
                if 200 <= status < 300:
                    raise RequestFailed("unsupported content encoding", status)
                encoding = ""
            body = _read_body(response, encoding, max_bytes, deadline, self._clock.monotonic)
            out.pop("content-encoding", None)
            return status, out, body
        finally:
            sock.close()


# ---------------------------------------------------------------------------
# robots.txt
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Rule:
    allow: bool
    pattern: str     # normalised
    text: str        # as written, for the decision log


@dataclass(frozen=True)
class _Robots:
    rules: tuple[_Rule, ...] = ()
    crawl_delay: float = 0.0
    failure: str = ""          # "robots_unavailable" or "challenge": refuse everything
    status_4xx: bool = False
    expires: float = 0.0       # monotonic
    expires_at: float = 0.0    # wall clock, for machines that slept


def _parse_robots(text: str) -> tuple[tuple[_Rule, ...], float]:
    """Rules and crawl delay of every group that applies to us, merged."""
    groups: list[tuple[set[str], list[_Rule], list[float]]] = []
    naming_agents = False
    for line in text.lstrip("\ufeff").splitlines():
        field, colon, value = line.split("#", 1)[0].partition(":")
        field, value = field.strip().lower(), value.strip()
        if not colon:
            continue
        if field == "user-agent":
            if not naming_agents:
                groups.append((set(), [], []))
                naming_agents = True
            token = re.match(r"\*|[A-Za-z_-]+", value)
            if token:
                groups[-1][0].add(token.group(0).lower())
            continue
        if field not in ("allow", "disallow", "crawl-delay"):
            continue                              # unknown lines are ignored
        naming_agents = False
        if not groups or not value:
            continue
        if field == "crawl-delay":
            try:
                delay = float(value)
            except ValueError:
                logger.debug("ignoring a Crawl-delay that is not a number")
                continue
            if math.isfinite(delay) and delay > 0:
                groups[-1][2].append(delay)
            continue
        allow = field == "allow"
        pattern = value
        if not pattern.startswith(("/", "*")):
            if allow:
                continue                          # malformed: never widens access
            pattern = "/" + pattern
        anchor = "$" if pattern.endswith("$") else ""
        body = pattern[:len(pattern) - len(anchor)].replace("$", "%24")
        groups[-1][1].append(
            _Rule(allow, _normalise_escapes(body) + anchor, f"{field.title()}: {value}"))

    selected = ([g for g in groups if ROBOTS_TOKEN in g[0]]
                or [g for g in groups if "*" in g[0]])
    rules = tuple(rule for group in selected for rule in group[1])
    return rules, max((d for group in selected for d in group[2]), default=0.0)


def _matches(pattern: str, target: str) -> bool:
    """`*` and `$` matching in linear time (no regex backtracking)."""
    anchored = pattern.endswith("$")
    first, *rest = pattern.removesuffix("$").split("*")
    if not target.startswith(first):
        return False
    position = len(first)
    if not rest:
        return not anchored or position == len(target)
    for piece in rest[:-1]:
        found = target.find(piece, position)
        if found < 0:
            return False
        position = found + len(piece)
    last = rest[-1]
    if anchored:
        return len(target) - len(last) >= position and target.endswith(last)
    return target.find(last, position) >= 0


def _match_rules(rules: tuple[_Rule, ...], url: _Url) -> tuple[bool, str]:
    """Longest match wins, Allow wins a tie. Other readings of the path a server
    might take (doubled or escaped slashes) must be allowed too."""
    query = "" if url.query is None else "?" + url.query
    collapsed = re.sub("/{2,}", "/", url.path)
    decoded = re.sub("%2F|%5C", "/", url.path, flags=re.I)
    decoded = re.sub("/{2,}", "/", _remove_dot_segments(re.sub("/{2,}", "/", decoded)))
    answer = (True, "no_rule")
    for index, path in enumerate(dict.fromkeys((url.path, collapsed, decoded))):
        target = (path + query).replace("*", "%2A").replace("$", "%24")
        hits = [r for r in rules if _matches(r.pattern, target)]
        best = max(hits, key=lambda r: (len(r.pattern), r.allow), default=None)
        if best is not None and not best.allow:
            return False, best.text
        if index == 0 and best is not None:
            answer = (True, best.text)
    return answer


def _is_html(headers: Mapping[str, str], body: bytes) -> bool:
    if "html" in headers.get("content-type", "").lower():
        return True
    return body.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<")


def _is_challenge(status: int, headers: Mapping[str, str], body: bytes,
                  *, robots: bool = False) -> bool:
    if _is_challenge_header(headers):
        return True
    if 200 <= status < 300 or not _is_html(headers, body):
        return False
    if robots and status == 429:
        return True
    lowered = body.lower()
    return any(marker in lowered for marker in _CHALLENGE_MARKERS)


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------

class RequestGuard:
    def __init__(
        self,
        *,
        transport: Transport | None = None,
        clock: Clock | None = None,
        resolve_host: Callable[[str], list[str]] | None = None,
    ) -> None:
        self._clock: Clock = clock or SystemClock()
        self._resolve = resolve_host or _system_resolve
        self._transport: Transport = transport or _PinnedTransport(self._resolve, self._clock)
        self._lock = threading.Lock()                       # guards the dicts below
        self._robots: dict[str, _Robots] = {}               # by origin
        self._robots_locks: dict[str, threading.Lock] = {}  # by origin
        self._host_locks: dict[str, threading.Lock] = {}    # the queue for each host
        self._delays: dict[str, dict[str, float]] = {}      # host -> origin -> crawl delay
        self._last_hit: dict[str, float] = {}
        self._not_before: dict[str, float] = {}             # back-off shared by all threads
        self._challenged: dict[str, tuple[float, float]] = {}

    # -- decisions ----------------------------------------------------------

    def check(self, url: str) -> Decision:
        """Decide from robots rules. Fetches them if needed. Never raises for a refusal
        by rules; raises BlockedAddress for a bad scheme or address."""
        parts = self._parse(url)
        if self._is_challenged(parts.host):
            return self._decide(parts, False, "challenge")
        try:
            _public_addresses(parts.host, self._resolve)
            robots = self._rules_for(parts)
        except BlockedAddress:
            self._log(parts.host, parts.path, "blocked_address", "refused")
            raise
        except OSError as exc:
            logger.debug("%s did not resolve: %s", parts.host, type(exc).__name__)
            return self._decide(parts, False, "robots_unavailable")
        delay = robots.crawl_delay
        if robots.failure:
            return self._decide(parts, False, robots.failure, delay)
        if robots.status_4xx:
            return self._decide(parts, True, "robots_4xx", delay)
        allowed, rule = _match_rules(robots.rules, parts)
        return self._decide(parts, allowed, rule, delay)

    def require(self, url: str) -> Decision:
        """check(), raising DisallowedByRules, RulesUnavailable or ChallengeBlocked."""
        decision = self.check(url)
        if decision.allowed:
            return decision
        where = f"{decision.host}{decision.path}"
        if decision.rule == "challenge":
            raise ChallengeBlocked(f"human check at {where}")
        if decision.rule == "robots_unavailable":
            raise RulesUnavailable(f"rules unavailable for {where}")
        raise DisallowedByRules(f"disallowed: {where}")

    def wait_turn(self, url: str) -> None:
        """Block until this host may be hit again. Call before browser navigation."""
        parts = self._parse(url)
        with self._lock:
            queue = self._host_locks.setdefault(parts.host, threading.Lock())
        with queue:
            while True:
                if self._is_challenged(parts.host):
                    self._log(parts.host, parts.path, "challenge", "refused")
                    raise ChallengeBlocked(f"human check at {parts.host}{parts.path}")
                with self._lock:
                    interval = max(_MIN_INTERVAL, *self._delays.get(parts.host, {}).values(), 0.0)
                    last = self._last_hit.get(parts.host)
                    due = self._not_before.get(parts.host, 0.0)
                    if last is not None:
                        due = max(due, last + interval)
                    now = self._clock.monotonic()
                    if now >= due - 1e-6:
                        self._last_hit[parts.host] = now
                        return
                self._clock.sleep(due - now)

    # -- requests -----------------------------------------------------------

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
        max_bytes: int = _DEFAULT_MAX_BYTES,
    ) -> GuardResponse:
        """require + wait_turn + request. A challenge raises ChallengeBlocked; any other
        status >= 400 raises RequestFailed(status)."""
        send = {k: v for k, v in (headers or {}).items()
                if k.lower() not in ("user-agent", "host", "accept-encoding")}
        send.update({"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
        if etag:
            send["If-None-Match"] = etag
        if last_modified:
            send["If-Modified-Since"] = last_modified

        current = self._parse(url)
        for _hop in range(_MAX_REDIRECTS + 1):
            status, received, body = self._attempts(current, send, timeout, max_bytes)
            where = f"{current.host}{current.path}"
            if status in _REDIRECTS and received.get("location"):
                target = self._parse(self._join(current, received["location"]))
                if target.origin != current.origin:
                    send = {k: v for k, v in send.items()
                            if k.lower() not in ("authorization", "cookie")}
                current = target
                continue
            if status == 304:
                return GuardResponse(304, current.full, received, b"", not_modified=True)
            if 200 <= status < 300:
                if len(body) > max_bytes:
                    raise ResponseTooLarge(f"response from {where} is too large", status)
                return GuardResponse(status, current.full, received, body)
            raise RequestFailed(f"HTTP {status} from {where}", status)
        raise RequestFailed(f"too many redirects at {current.host}{current.path}", status)

    def _attempts(self, url: _Url, headers: Mapping[str, str], timeout: float,
                  max_bytes: int) -> tuple[int, Mapping[str, str], bytes]:
        """One hop, retrying 429, 5xx and network errors."""
        where = f"{url.host}{url.path}"
        attempts = len(_RETRY_WAITS) + 1
        for attempt in range(1, attempts + 1):
            self.require(url.full)
            self.wait_turn(url.full)
            wait = _RETRY_WAITS[min(attempt, len(_RETRY_WAITS)) - 1]
            try:
                status, received, body = self._send(
                    url, headers, timeout, max(max_bytes, _MIN_READ_LIMIT))
            except GuardError:
                raise
            except Exception as exc:
                # Only the type is kept: the message of a transport error can hold the query.
                logger.warning("network error host=%s path=%s attempt=%d error=%s",
                               url.host, url.path, attempt, type(exc).__name__)
                if attempt == attempts:
                    raise RequestFailed(f"network error at {where}") from None
                self._back_off(url.host, wait)
                continue
            if _is_challenge(status, received, body):
                self._block(url)
                raise ChallengeBlocked(f"human check at {where}")
            if status != 429 and not 500 <= status <= 599:
                return status, received, body
            asked = self._retry_after(received)
            self._back_off(url.host, wait if asked is None else asked)
            logger.warning("retryable status host=%s path=%s status=%d attempt=%d",
                           url.host, url.path, status, attempt)
        raise RequestFailed(f"HTTP {status} from {where}", status)

    def _send(self, url: _Url, headers: Mapping[str, str], timeout: float,
              max_bytes: int) -> tuple[int, Mapping[str, str], bytes]:
        status, received, body = self._transport(url.full, dict(headers), timeout, max_bytes)
        lowered = {k.lower(): v for k, v in received.items()}
        if len(body) > max_bytes:
            raise ResponseTooLarge(f"response from {url.host}{url.path} is too large", status)
        return status, lowered, body

    def _retry_after(self, headers: Mapping[str, str]) -> float | None:
        value = headers.get("retry-after", "").strip()
        if not value:
            return None
        try:
            if value.isdigit():
                seconds = float(value)
            else:
                seconds = (parsedate_to_datetime(value) - self._clock.now()).total_seconds()
        except (TypeError, ValueError):
            logger.debug("ignoring a Retry-After that cannot be read")
            return None
        return min(max(seconds, 0.0), _MAX_RETRY_AFTER)

    def _back_off(self, host: str, seconds: float) -> None:
        with self._lock:
            due = self._clock.monotonic() + seconds
            self._not_before[host] = max(due, self._not_before.get(host, 0.0))

    # -- robots -------------------------------------------------------------

    def _expired(self, expires: float, expires_at: float) -> bool:
        return (self._clock.monotonic() >= expires
                or self._clock.now().timestamp() >= expires_at)

    def _cached(self, origin: str) -> _Robots | None:
        with self._lock:
            entry = self._robots.get(origin)
        if entry is None or self._expired(entry.expires, entry.expires_at):
            return None
        return entry

    def _rules_for(self, url: _Url) -> _Robots:
        entry = self._cached(url.origin)
        if entry is not None:
            return entry
        with self._lock:
            fetching = self._robots_locks.setdefault(url.origin, threading.Lock())
        with fetching:                       # one thread fetches, the others wait for it
            entry = self._cached(url.origin)
            if entry is not None:
                return entry
            rules, delay, failure, status_4xx = self._fetch_robots(url)
            ttl = _FAILURE_TTL if failure else _ROBOTS_TTL
            entry = _Robots(rules, delay, failure, status_4xx,
                            self._clock.monotonic() + ttl,
                            self._clock.now().timestamp() + ttl)
            with self._lock:
                self._robots[url.origin] = entry
                self._delays.setdefault(url.host, {})[url.origin] = delay
            return entry

    def _fetch_robots(self, url: _Url) -> tuple[tuple[_Rule, ...], float, str, bool]:
        """(rules, crawl delay, failure, rules answered 4xx). One attempt, no retry."""
        refuse: tuple[tuple[_Rule, ...], float, str, bool] = ((), 0.0, "robots_unavailable",
                                                              False)
        current = _parse_url(url.origin + "/robots.txt")
        headers = {"User-Agent": USER_AGENT, "Accept": "text/plain",
                   "Accept-Encoding": "gzip"}
        for hop in range(_MAX_REDIRECTS + 1):
            try:
                if hop:
                    _public_addresses(current.host, self._resolve)
                self.wait_turn(current.full)
                status, received, body = self._send(
                    current, headers, _DEFAULT_TIMEOUT, _ROBOTS_READ_LIMIT)
                if _is_challenge(status, received, body, robots=True):
                    self._block(current)
                    self._block(url)
                    return (), 0.0, "challenge", False
                if status in _REDIRECTS and received.get("location"):
                    try:
                        current = _parse_url(self._join(current, received["location"]))
                    except BlockedAddress:
                        logger.warning("robots.txt of %s has an unusable redirect", url.host)
                        return refuse
                    continue
            except ChallengeBlocked:
                return (), 0.0, "challenge", False
            except BlockedAddress:
                if hop == 0:
                    raise
                logger.warning("robots.txt of %s redirects to a blocked address", url.host)
                return refuse
            except Exception as exc:
                logger.warning("robots.txt fetch failed host=%s error=%s",
                               url.host, type(exc).__name__)
                return refuse
            if status == 429:
                return refuse
            if 400 <= status <= 499:
                return (), 0.0, "", True
            if not 200 <= status <= 299 or _is_html(received, body):
                return refuse
            if len(body) > _ROBOTS_PARSE_LIMIT:
                # Drop the cut line: half an Allow line would allow more than was written.
                body = body[:_ROBOTS_PARSE_LIMIT]
                body = body[:max(body.rfind(b"\n"), body.rfind(b"\r")) + 1]
            rules, delay = _parse_robots(body.decode("utf-8", "replace"))
            return rules, delay, "", False
        return refuse

    # -- helpers ------------------------------------------------------------

    def _parse(self, url: str) -> _Url:
        try:
            return _parse_url(url)
        except BlockedAddress:
            self._log("-", "-", "blocked_address", "refused")
            raise

    def _join(self, base: _Url, location: str) -> str:
        try:
            return urljoin(base.full, location.strip())
        except ValueError:
            raise BlockedAddress("invalid redirect") from None

    def _block(self, url: _Url) -> None:
        with self._lock:
            self._challenged[url.host] = (self._clock.monotonic() + _CHALLENGE_TTL,
                                          self._clock.now().timestamp() + _CHALLENGE_TTL)
        self._log(url.host, url.path, "challenge", "refused")

    def _is_challenged(self, host: str) -> bool:
        with self._lock:
            entry = self._challenged.get(host)
        return entry is not None and not self._expired(*entry)

    def _decide(self, url: _Url, allowed: bool, rule: str, delay: float = 0.0) -> Decision:
        self._log(url.host, url.path, rule, "allowed" if allowed else "refused")
        return Decision(url.full, url.host, url.path, allowed, rule, delay)

    @staticmethod
    def _log(host: str, path: str, rule: str, outcome: str) -> None:
        logger.info("decision host=%s path=%s rule=%s outcome=%s", host, path, rule, outcome)
