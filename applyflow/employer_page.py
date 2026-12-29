"""Whether a page belongs to the application being prepared or watched.

Stored answers are personal data: they are typed only into, and a confirmation is
believed only from, the job board's page for this posting or the employer's own
site as named by the posting's apply address.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

logger = logging.getLogger(__name__)

_GREENHOUSE_HOST = re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io")
# One host for every employer, with addresses /{board}/{posting}/...
_SHARED_HOST = re.compile(r"jobs\.ashbyhq\.com|jobs(?:\.eu)?\.lever\.co")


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
