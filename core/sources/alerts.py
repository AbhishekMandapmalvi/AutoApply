"""Read links and visible job titles from locally supplied alert emails."""

from __future__ import annotations

import re
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

from core.sources.links import is_posting_link, normalize_link, reference

MAX_ALERT_BYTES = 1_000_000
_MAX_JOBS = 50
_URL = re.compile(r"""https://[^\s<>"'\x00-\x1f]+""", re.I)
_GENERIC_TITLES = {
    "alerta de vagas", "apply", "apply now", "candidatar-se", "candidate-se", "click here", "clique aqui",
    "open job", "saiba mais", "see job", "ver", "ver detalhes", "ver vaga", "view job",
}


def _title(value: str) -> str:
    title = " ".join(value.strip(" \t:-[]").split())
    if (
        3 <= len(title) <= 160 and not _URL.search(title) and "@" not in title
        and title.casefold() not in _GENERIC_TITLES
    ):
        return title
    return ""


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self._href = ""
        self._title = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._title = []

    def handle_data(self, data):
        if self._href:
            self._title.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.links.append((self._href, _title(" ".join(self._title))))
            self._href = ""
            self._title = []


def _plain_links(text):
    previous = ""
    for line in text.splitlines():
        matches = list(_URL.finditer(line))
        for match in matches:
            prefix = line[:match.start()]
            markdown_label = re.search(r"\[([^\]]+)\]\($", prefix)
            yield match[0].rstrip(".,);]>"), _title(markdown_label[1] if markdown_label else prefix) or previous
        if matches:
            previous = ""
        elif line.strip():
            previous = _title(line)


def extract_alert(data: str | bytes, *, eml: bool = False) -> list[dict]:
    """Parse the supplied body and retain specific job links without requesting them."""
    body = data.encode("utf-8") if isinstance(data, str) else data
    if not isinstance(body, bytes) or len(body) > MAX_ALERT_BYTES:
        raise ValueError("Envie um alerta de até 1 MB.")
    if eml:
        message = BytesParser(policy=policy.default).parsebytes(body)
        part = message.get_body(preferencelist=("html", "plain"))
        if part is None:
            return []
        try:
            text = part.get_content()
        except (LookupError, UnicodeError):
            text = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
        is_html = part.get_content_type() == "text/html"
    else:
        text = body.decode("utf-8", errors="replace")
        is_html = bool(re.search(r"<a\b[^>]*href\s*=", text, re.I))
    if is_html:
        parser = _Links()
        parser.feed(text)
        pairs = parser.links
    else:
        pairs = _plain_links(text)
    jobs = {}
    for raw_url, title in pairs:
        url = normalize_link(raw_url)
        if not is_posting_link(url):
            continue
        key = reference(url) or url
        if key in jobs:
            jobs[key]["title"] = jobs[key]["title"] or title
            continue
        if len(jobs) >= _MAX_JOBS:
            continue
        jobs[key] = {
            "url": url, "title": title, "company": "", "location": "",
            "description": "", "description_status": "missing", "work_mode": "",
            "published_at": "", "is_direct": True, "external_id": key,
        }
    return list(jobs.values())
