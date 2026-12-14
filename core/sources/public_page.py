"""Read public JobPosting metadata with bounded, DNS-pinned HTTPS requests."""

from __future__ import annotations

import ipaddress
import json
import socket
import ssl
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from threading import Timer
from urllib.parse import urljoin, urlsplit

from core.job_discovery import plain_text
from core.sources.links import is_posting_link, normalize_link, reference

_MAX_BYTES = 1_500_000
_TIMEOUT = 8.0
_REDIRECT_CODES = {301, 302, 303, 307, 308}
_DIRECT_FETCH_EXCLUDED = {"linkedin", "lnkd", "indeed", "glassdoor", "gupy"}
_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "application/ld+json"}
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_DNS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="public-job-dns")
_SSL = ssl.create_default_context()


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _public_ip(value: str) -> bool:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            address = address.ipv4_mapped
        elif address.scope_id or address.sixtofour or address.teredo or any(address in net for net in _NAT64):
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def _resolve(host: str, deadline: float) -> str:
    future = _DNS.submit(socket.getaddrinfo, host, 443, type=socket.SOCK_STREAM)
    try:
        addresses = [row[4][0] for row in future.result(timeout=_remaining(deadline))]
    finally:
        future.cancel()
    if not addresses or any(not _public_ip(address) for address in addresses):
        raise ValueError("O destino da vaga precisa ser público.")
    return addresses[0]


class _PinnedHTTPS(HTTPSConnection):
    def __init__(self, host: str, address: str, deadline: float):
        super().__init__(host, 443, timeout=_remaining(deadline), context=_SSL)
        self._address = address
        self._deadline = deadline
        self._active_socket = None

    def connect(self):
        raw = socket.create_connection((self._address, 443), _remaining(self._deadline))
        self._active_socket = raw
        try:
            self._active_socket = self.sock = _SSL.wrap_socket(raw, server_hostname=self.host)
            self.sock.settimeout(_remaining(self._deadline))
        except BaseException:
            raw.close()
            raise

    def interrupt(self):
        if self._active_socket:
            try:
                self._active_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _get(url: str, deadline: float) -> tuple[int, str, str, bytes]:
    parsed = urlsplit(url)
    host = parsed.hostname
    address = _resolve(host, deadline)
    connection = _PinnedHTTPS(host, address, deadline)
    timer = Timer(_remaining(deadline), connection.interrupt)
    timer.daemon = True
    timer.start()
    try:
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        connection.request("GET", path, headers={
            "Accept": "text/html, application/xhtml+xml, application/ld+json",
            "Accept-Encoding": "identity",
            "User-Agent": "AutoApply/2.4 (public job metadata)",
        })
        with connection.getresponse() as response:
            if response.status in _REDIRECT_CODES:
                return response.status, response.getheader("Location", ""), "", b""
            content_type = response.headers.get_content_type()
            if response.status != 200 or content_type not in _CONTENT_TYPES:
                return response.status, "", "", b""
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                return response.status, "", "", b""
            length = response.getheader("Content-Length", "")
            if length.isascii() and length.isdigit() and (len(length) > 10 or int(length) > _MAX_BYTES):
                raise ValueError("A página da vaga excedeu o limite de leitura.")
            data = bytearray()
            while True:
                _remaining(deadline)
                piece = response.read1(min(16384, _MAX_BYTES + 1 - len(data)))
                if not piece:
                    break
                data.extend(piece)
                if len(data) > _MAX_BYTES:
                    raise ValueError("A página da vaga excedeu o limite de leitura.")
            return response.status, "", content_type, bytes(data)
    finally:
        timer.cancel()
        connection.close()


class _JobScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self._parts = None
        self.documents = []
        self.meta = {}

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            kind = dict(attrs).get("type") or ""
            if kind.split(";", 1)[0].strip().casefold() == "application/ld+json":
                self._parts = []
        elif tag == "meta":
            fields = dict(attrs)
            key = (fields.get("property") or fields.get("name") or "").casefold()
            if key in {"og:title", "og:description", "og:url", "description"} and fields.get("content"):
                self.meta.setdefault(key, fields["content"])

    def handle_data(self, data):
        if self._parts is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._parts is not None:
            self.documents.append("".join(self._parts))
            self._parts = None


def _text(value: object, limit: int = 200) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _posting_nodes(documents):
    for document in documents:
        try:
            queue = deque([json.loads(document)])
        except (ValueError, RecursionError):
            continue
        while queue:
            node = queue.popleft()
            if isinstance(node, list):
                queue.extend(node)
                continue
            if isinstance(node, dict):
                kind = node.get("@type")
                types = kind if isinstance(kind, list) else [kind]
                if any(_text(t).rstrip("/").split("/")[-1] == "JobPosting" for t in types):
                    yield node
                if "@graph" in node:
                    queue.append(node["@graph"])
                if "mainEntity" in node:
                    queue.append(node["mainEntity"])


def _location(posting) -> str:
    locations = posting.get("jobLocation", [])
    if isinstance(locations, dict):
        locations = [locations]
    if not isinstance(locations, list):
        return ""
    labels = []
    for location in locations[:4]:
        address = location.get("address") if isinstance(location, dict) else None
        if isinstance(address, str):
            label = _text(address)
        elif isinstance(address, dict):
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            label = ", ".join(part for part in (
                _text(address.get("addressLocality")), _text(address.get("addressRegion")),
                _text(country),
            ) if part)
        else:
            continue
        if label:
            labels.append(label)
    return " / ".join(dict.fromkeys(labels))


def _same_posting(first: str, second: str) -> bool:
    return first == second or bool(reference(first) and reference(first) == reference(second))


def _page_summary(meta: dict, url: str) -> dict:
    title = _text(meta.get("og:title"))
    summary = plain_text(_text(meta.get("og:description") or meta.get("description"), 4000))
    declared = _text(meta.get("og:url"), 4096)
    if (
        not title or not summary or not is_posting_link(url)
        or (declared and not _same_posting(normalize_link(urljoin(url, declared)), url))
    ):
        return {}
    return {
        "url": url, "title": title, "description": summary,
        "description_status": "snippet", "is_direct": True,
    }


def parse_job_page(data: bytes, url: str, content_type: str = "text/html") -> dict:
    """Select the JobPosting for the visited page, using only its published metadata."""
    decoded = data.decode("utf-8-sig", errors="replace")
    meta = {}
    if content_type == "application/ld+json":
        documents = [decoded]
    else:
        parser = _JobScripts()
        parser.feed(decoded)
        documents = parser.documents
        meta = parser.meta
    postings = list(_posting_nodes(documents))
    node = next((posting for posting in postings
                 if (declared := _text(posting.get("url"), 4096))
                 and _same_posting(normalize_link(urljoin(url, declared)), url)), None)
    if node is None and len(postings) == 1 and not _text(postings[0].get("url"), 4096):
        node = postings[0]
    if node is None:
        return _page_summary(meta, url)
    title = _text(node.get("title"))
    if not title:
        return {}
    organization = node.get("hiringOrganization")
    company = _text(organization.get("name") if isinstance(organization, dict) else organization)
    description = plain_text(_text(node.get("description"), 100_000))
    identifier = node.get("identifier")
    posted = _text(node.get("datePosted"), 40)
    try:
        date.fromisoformat(posted[:10])
    except ValueError:
        posted = ""
    return {
        "url": url,
        "title": title,
        "company": company,
        "location": _location(node),
        "description": description,
        "description_status": "full" if description else "missing",
        "work_mode": "remote" if _text(node.get("jobLocationType")).upper() == "TELECOMMUTE" else "",
        "published_at": posted,
        "is_direct": True,
        "external_id": _text(identifier.get("value") if isinstance(identifier, dict) else identifier),
    }


def read_page(url: str) -> tuple[int, str, str, bytes]:
    """Read only public HTTPS and return status, final URL, media type and body."""
    deadline = time.monotonic() + _TIMEOUT
    target = normalize_link(url)
    if not target:
        raise ValueError("Informe um link HTTPS público para a vaga.")
    try:
        for _ in range(4):
            if _DIRECT_FETCH_EXCLUDED.intersection((urlsplit(target).hostname or "").split(".")):
                return 0, target, "", b""
            status, location, content_type, data = _get(target, deadline)
            if status not in _REDIRECT_CODES:
                return status, target, content_type, data
            if not location or not (target := normalize_link(urljoin(target, location))):
                raise ValueError("O redirecionamento da vaga não aponta para HTTPS público.")
    except (HTTPException, OSError):
        raise ValueError("Não foi possível ler a página pública da vaga. Você pode colar a descrição.") from None
    raise ValueError("A página da vaga excedeu o limite de redirecionamentos.")


def fetch_job(url: str) -> dict:
    """Fetch a public posting without cookies, login, proxies, or cross-host trust."""
    _, target, content_type, data = read_page(url)
    return parse_job_page(data, target, content_type) if data else {}
