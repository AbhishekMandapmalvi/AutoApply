"""Whether a page belongs to the application being prepared or watched.

Stored answers are personal data: they are typed only into, and a confirmation is
believed only from, the job board's page for this posting or the employer's own
site as named by the posting's apply address.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

logger = logging.getLogger(__name__)

_GREENHOUSE_HOST = re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io")
# One host for every employer, with addresses /{board}/{posting}/...
_SHARED_HOST = re.compile(r"jobs\.ashbyhq\.com|jobs(?:\.eu)?\.lever\.co")
_LOCALE = re.compile(r"[a-z]{2}-[a-z]{2}")  # Workday's optional first path segment


def _on_workday_site(page: SplitResult, board_id: str) -> bool:
    """The tenant host of the board (``host/site`` or ``host/recruiting/tenant/site``)
    and inside that whole site path: several employers can share one host."""
    host, *site = board_id.strip().strip("/").casefold().split("/")
    try:
        port = page.port
    except ValueError:
        logger.debug("an address has an unusable port")
        return False
    if not site or page.scheme != "https" or port not in (None, 443) or page.hostname != host:
        return False
    path = [unquote(part).casefold() for part in page.path.split("/") if part]
    if any(part in (".", "..") or "/" in part or "\\" in part for part in path):
        return False
    if path and _LOCALE.fullmatch(path[0]) and path[0] != site[0]:
        path = path[1:]
    return path[:len(site)] == site


def is_employer_page(url: str, item: Any) -> bool:
    """`item` needs platform, board_id, external_id and apply_url (a QueueItem)."""
    try:
        page, own = urlsplit(url), urlsplit(item.apply_url)
    except ValueError:
        logger.debug("an address cannot be parsed")
        return False
    host = (page.hostname or "").rstrip(".")
    if page.scheme not in ("http", "https") or not host:
        return False
    if item.platform == "workday":
        return _on_workday_site(page, item.board_id)
    if item.platform == "greenhouse" and _GREENHOUSE_HOST.fullmatch(host):
        # A shared host: the path has to name this board and this job.
        board, job = item.board_id.casefold(), str(item.external_id)
        path = [unquote(part).casefold() for part in page.path.split("/") if part]
        if path[:2] == ["embed", "job_app"]:
            query = parse_qs(page.query)
            return (query.get("for", [""])[0].casefold() == board
                    and query.get("token", [""])[0] == job)
        return path[:3] == [board, "jobs", job]
    if _SHARED_HOST.fullmatch(host):
        path = [unquote(part).casefold() for part in page.path.split("/") if part]
        return path[:2] == [item.board_id.casefold(), str(item.external_id).casefold()]
    employer = (own.hostname or "").rstrip(".")
    if _GREENHOUSE_HOST.fullmatch(employer) or _SHARED_HOST.fullmatch(employer):
        return False
    return bool(employer) and host.removeprefix("www.") == employer.removeprefix("www.")
