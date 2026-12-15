"""Shared, bounded HTTP and page cache for the paid search providers."""

from __future__ import annotations

import hashlib
import http.client
import json
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from urllib.parse import urlencode, urlsplit

MAX_JSON_BYTES = 2 * 1024 * 1024
PAGE_TTL = 15 * 60
QUOTA_TTL = 90
MAX_CACHED_PAGES = 128


class ProviderError(RuntimeError):
    """Messages from this exception are safe to display in the search summary."""


def get_json(host, path, params, *, headers=None, timeout=15):
    """Send TLS requests directly to fixed provider hosts without logging request targets."""
    connection = http.client.HTTPSConnection(host, timeout=timeout)
    end = time.monotonic() + timeout
    try:
        route = path + ("?" + urlencode(params) if params else "")
        connection.request("GET", route, headers={"Accept": "application/json", **(headers or {})})
        with connection.getresponse() as response:
            if response.status in {401, 403}:
                raise ProviderError("Chave recusada ou plano sem acesso a esta fonte.")
            if response.status == 429:
                raise ProviderError("A fonte atingiu o limite de uso ou frequência.")
            if response.status != 200:
                raise ProviderError(f"A fonte respondeu com HTTP {response.status}.")
            body = bytearray()
            while chunk := response.read1(32 * 1024):
                body.extend(chunk)
                if len(body) > MAX_JSON_BYTES:
                    raise ProviderError("A resposta da fonte excedeu o limite de tamanho.")
                if time.monotonic() >= end:
                    raise ProviderError("A fonte excedeu o tempo de resposta.")
        payload = json.loads(body)
    except TimeoutError:
        raise ProviderError("A fonte excedeu o tempo de resposta.") from None
    except (ValueError, RecursionError, http.client.HTTPException):
        raise ProviderError("A fonte devolveu uma resposta inválida.") from None
    except OSError:
        raise ProviderError("Falha de conexão com a fonte.") from None
    finally:
        connection.close()
    if not isinstance(payload, dict):
        raise ProviderError("A fonte devolveu uma resposta inválida.")
    return payload


def string(value, limit=200):
    return value.strip()[:limit] if isinstance(value, str) else ""


def description_fields(value):
    text = string(value, 40_000)
    if not text:
        return {"description": "", "description_status": "missing"}
    status = "snippet" if len(value.strip()) > len(text) or text.endswith(("...", "…")) else "full"
    return {"description": text, "description_status": status}


def public_link(value):
    link = string(value, 4096)
    try:
        parsed = urlsplit(link)
        host = parsed.hostname or ""
        if (
            not link
            or any(char.isspace() for char in link)
            or "\\" in link
            or parsed.scheme != "https"
            or not host
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
            or "." not in host
            or host in {"google.com", "www.google.com", "serpapi.com", "api.openwebninja.com"}
        ):
            return ""
    except ValueError:
        return ""
    return link


def query_text(query, *, location=False):
    title = string(query.get("title"), 120)
    keywords = [string(term, 45) for term in (query.get("keywords") or [])[:3]]
    terms = list(dict.fromkeys(filter(None, (title, *keywords))))
    levels = query.get("levels") or []
    contracts = query.get("contracts") or []
    for choices in (levels, contracts):
        if len(choices) == 1 and (term := string(choices[0], 40)):
            if not any(term.casefold() in word.casefold() for word in terms):
                terms.append(term)
    modes = set(query.get("work_modes") or [])
    if modes == {"remote"}:
        terms.append("remoto")
    elif modes == {"hybrid"}:
        terms.append("híbrido")
    if location:
        place = query_location(query)
        if place:
            terms.extend(("em", place))
    return " ".join(terms)


def query_location(query):
    return ", ".join(filter(None, (
        string(query.get("city"), 100),
        string(query.get("region"), 80),
        string(query.get("country_name"), 100),
    )))


class PageCache:
    def __init__(self, load_page, load_quota):
        self._load_page = load_page
        self._load_quota = load_quota
        self._lock = threading.Lock()
        self._search_lock = threading.Lock()
        self._pages = OrderedDict()
        self._quota = OrderedDict()

    @staticmethod
    def _account(credential):
        return hashlib.sha256(credential.encode()).digest()

    def quota_remaining(self, *, credential, cached_only=True):
        if not credential:
            return None
        account = self._account(credential)
        with self._lock:
            expires, value = self._quota.get(account, (0, None))
        if expires > time.monotonic():
            return value
        if cached_only:
            return None
        try:
            value = self._load_quota(credential)
        except ProviderError:
            value = None
        with self._lock:
            self._quota[account] = (time.monotonic() + QUOTA_TTL, value)
            self._quota.move_to_end(account)
            if len(self._quota) > 16:
                self._quota.popitem(last=False)
        return value

    def _debit(self, credential, quota):
        if quota is None:
            return None
        remaining = max(0, quota - 1)
        account = self._account(credential)
        with self._lock:
            expires, _ = self._quota.get(account, (0, None))
            self._quota[account] = (expires, remaining)
        return remaining

    def _page(self, key):
        with self._lock:
            cached = self._pages.get(key)
            if cached and cached[0] > time.monotonic():
                self._pages.move_to_end(key)
                return cached[1]
            self._pages.pop(key, None)
            return None

    @staticmethod
    def _status(state, message="", *, quota=None, cached=False, cursor=None, received=0, discarded=()):
        return {
            "state": state, "message": message, "quota_remaining": quota, "cached": cached,
            "has_more": bool(cursor), "next_cursor": cursor, "received": received,
            "discarded": list(discarded),
        }

    def search(self, params, *, credential, page=1, limit=10, cursor=None):
        if not credential:
            return [], self._status("skipped", "Configure a chave desta fonte.")
        account = self._account(credential)
        query = json.dumps(params, ensure_ascii=False, sort_keys=True)
        key = (account, query, page)
        with self._search_lock:
            if cached := self._page(key):
                rows, next_cursor, rejected = deepcopy(cached)
                return rows[:limit], self._status(
                    "ok", quota=self.quota_remaining(credential=credential), cached=True,
                    cursor=next_cursor, received=len(rows) + len(rejected), discarded=rejected,
                )
            if page > 1 and not cursor:
                previous = self._page((account, query, page - 1))
                cursor = previous[1] if previous else None
                if not cursor:
                    return [], self._status("skipped", "Esta consulta não tem outra página.")
            quota = self.quota_remaining(credential=credential, cached_only=False)
            if quota == 0:
                return [], self._status("skipped", "A cota desta fonte está esgotada.", quota=0)
            try:
                rows, next_cursor, rejected = self._load_page(params, cursor, credential)
            except ProviderError as error:
                return [], self._status("error", str(error), quota=quota)
            quota = self._debit(credential, quota)
            if next_cursor == cursor:
                next_cursor = None
            with self._lock:
                self._pages[key] = (time.monotonic() + PAGE_TTL, deepcopy((rows, next_cursor, rejected)))
                if len(self._pages) > MAX_CACHED_PAGES:
                    self._pages.popitem(last=False)
        return rows[:limit], self._status(
            "ok", quota=quota, cursor=next_cursor, received=len(rows) + len(rejected),
            discarded=rejected,
        )
