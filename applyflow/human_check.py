"""Name the human-verification system on a loaded application form (TASK-032 M5.1).

Detection only. This module reads frame URLs, markup and a few window names; it
never clicks, types, scrolls, sends a request or changes anything on the page.

The submit gate may one day read ``None`` as "safe to submit unattended", so
``None`` means one thing only: every frame was read, an application form was
there and no sign of a check was found. A page that cannot be read, or that
shows no application form, is answered with ``UNKNOWN``.

A check counts when the page loads or configures it, whether or not it has shown
a challenge: an invisible check runs when the form is submitted.
"""

from __future__ import annotations

import logging
import re
from html.parser import HTMLParser
from typing import Any

logger = logging.getLogger(__name__)

UNKNOWN = "unknown"


def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(text, re.IGNORECASE)


# Ordered: when a page has several, the first one is reported.
_SYSTEMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("challenge", _pattern(r"cdn-cgi/challenge-platform|_cf_chl|cf-chl|challenge-error-text"
                           r"|\bchallenge-form\b")),
    ("recaptcha", _pattern(r"(?:google\.com|gstatic\.com|recaptcha\.net)/recaptcha|g-?recaptcha"
                           r"|recaptcha[a-z_]{0,40}?(?:site_?key|_key|endpoint)")),
    ("hcaptcha", _pattern(r"hcaptcha\.com|h-captcha|hcaptcha[a-z_]{0,40}?(?:site_?key|_key)")),
    ("turnstile", _pattern(r"challenges\.cloudflare\.com|cf-turnstile"
                           r"|turnstile[a-z_]{0,40}?[\"']?\s*(?::\s*\{\s*[\"']?)?site_?key")),
    ("arkose", _pattern(r"arkoselabs\.com|funcaptcha")),
    ("datadome", _pattern(r"js\.datadome\.co|captcha-delivery\.com")),
    ("perimeterx", _pattern(r"px-captcha|client\.perimeterx\.|px-cdn\.net")),
    ("geetest", _pattern(r"geetest\.com|geetest_")),
    ("friendlycaptcha", _pattern(r"friendlycaptcha|frc-captcha")),
)
_ORDER = tuple(name for name, _ in _SYSTEMS)

# A check we cannot name: "captcha" in an element's own attributes or in an address.
_OTHER_ATTRIBUTE = _pattern(r"captcha")
_OTHER_ADDRESS = _pattern(r"https?://[^\s\"'<>]*captcha")

_CHALLENGE_TITLE = _pattern(r"just a moment|verify (?:that )?you are (?:a )?human"
                            r"|attention required")

_GLOBALS = {"grecaptcha": "recaptcha", "hcaptcha": "hcaptcha", "turnstile": "turnstile"}
_GLOBALS_JS = "names => names.filter(name => name in window)"


class _Markup(HTMLParser):
    """What can show a check: element attributes and code, never the visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.attributes: list[str] = []
        self.code: list[str] = []
        self.title = ""
        self.has_form = False
        self._inside: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag in ("script", "style", "title"):
            self._inside = tag
        keys = ["class", "id", "name", "src", "action"]
        if tag == "link":
            keys.append("href")          # preload and preconnect; <a href> is only text
        self.attributes += [values[k] for k in keys if values.get(k)]
        if "data-sitekey" in values:
            self.attributes.append("data-sitekey captcha")
        if tag == "input":
            kind = values.get("type", "").lower()
            named = f"{values.get('id', '')} {values.get('name', '')}".lower()
            if kind in ("file", "email") or (kind != "hidden" and "email" in named):
                self.has_form = True

    def handle_endtag(self, tag: str) -> None:
        if tag == self._inside:
            self._inside = None

    def handle_data(self, data: str) -> None:
        if self._inside == "title":
            self.title += data
        elif self._inside:
            self.code.append(data)


def _read_markup(html: str) -> _Markup:
    markup = _Markup()
    markup.feed(html)
    markup.close()
    return markup


def _named(text: str) -> set[str]:
    return {name for name, pattern in _SYSTEMS if pattern.search(text)}


def _signs(markup: _Markup) -> set[str]:
    attributes = "\n".join(markup.attributes)
    # Addresses inside JSON are often written with escaped slashes.
    code = re.sub(r"\\u002[fF]|\\/", "/", "\n".join(markup.code))
    found = _named(f"{attributes}\n{code}")
    if _CHALLENGE_TITLE.search(markup.title):
        found.add("challenge")
    if not found and (_OTHER_ATTRIBUTE.search(attributes) or _OTHER_ADDRESS.search(code)):
        found.add(UNKNOWN)
    return found


def _ordered(found: set[str]) -> tuple[str, ...]:
    named = tuple(name for name in _ORDER if name in found)
    return named or ((UNKNOWN,) if UNKNOWN in found else ())


def find_human_checks(html: str) -> tuple[str, ...]:
    """Every check the markup shows, most important first.

    An empty result says only that this markup shows none; use
    :func:`detect_human_check` to decide about a page.
    """
    return _ordered(_signs(_read_markup(html)))


def detect_human_check(page: Any) -> str | None:
    """The name of the check on a loaded Playwright page, ``UNKNOWN``, or None.

    Never raises: anything that stops the page from being read is ``UNKNOWN``.
    """
    found: set[str] = set()
    has_form = False
    readable = True
    try:
        frames = list(page.frames)
    except Exception as e:
        logger.warning("Page could not be read for a human check: %s", type(e).__name__)
        return UNKNOWN
    for frame in frames:
        try:
            address = str(frame.url)
            found |= _named(address)
            if _OTHER_ADDRESS.search(address) and not _named(address):
                found.add(UNKNOWN)
            markup = _read_markup(frame.content())
            found |= _signs(markup)
            has_form = has_form or markup.has_form
            found |= {_GLOBALS[n] for n in frame.evaluate(_GLOBALS_JS, list(_GLOBALS))}
        except Exception as e:
            logger.warning("A frame could not be read for a human check: %s", type(e).__name__)
            readable = False
    ordered = _ordered(found)
    if ordered:
        return ordered[0]
    if not readable or not has_form:
        logger.info("No readable application form; counted as a possible human check")
        return UNKNOWN
    return None
