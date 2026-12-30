"""The human-check detector (#181), on saved real pages wherever one exists."""

# ruff: noqa: F401, F811  (imported fixtures are used as parameters)

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from applyflow import human_check
from applyflow.human_check import UNKNOWN, detect_human_check, find_human_checks
from tests.real_fixtures import load_fixture
from tests.ui_harness import ui_browser

GREENHOUSE = load_fixture("greenhouse", "application_page_figma")
ASHBY = load_fixture("ashby", "application_page_linear")

# The saved Greenhouse form with every script and the Turnstile slot taken out: a real
# form that shows no check. No saved real page is free of one.
NO_CHECK = re.sub(r"<script\b.*?</script>", "", GREENHOUSE, flags=re.S).replace(
    '<div class="application--turnstile"></div>', "")


@pytest.mark.parametrize("platform, name, expected", [
    ("greenhouse", "application_page_figma", ("recaptcha", "turnstile")),
    ("ashby", "application_page_linear", ("recaptcha",)),
    ("workday", "robots_nvidia", ("challenge",)),
    ("workday", "robots_adobe", ("challenge",)),
])
def test_saved_real_pages(platform, name, expected):
    assert find_human_checks(load_fixture(platform, name)) == expected


@pytest.mark.parametrize("markup, expected", [
    ('<div class="h-captcha"></div>', ("hcaptcha",)),
    ('<script src="https://js.hcaptcha.com/1/api.js"></script>', ("hcaptcha",)),
    ('<div class="cf-turnstile"></div>', ("turnstile",)),
    ('<iframe src="https://client-api.arkoselabs.com/fc"></iframe>', ("arkose",)),
    ('<script src="https://js.datadome.co/tags.js"></script>', ("datadome",)),
    ('<div id="px-captcha"></div>', ("perimeterx",)),
    ('<script>load("https:\\/\\/www.google.com\\/recaptcha\\/api.js")</script>',
     ("recaptcha",)),
    ('<div class="acme-captcha"></div>', (UNKNOWN,)),
    ('<div data-sitekey="x"></div>', (UNKNOWN,)),
    ('<script src="https://api.acme.example/captcha.js"></script>', (UNKNOWN,)),
    ("<title>Just a moment...</title>", ("challenge",)),
])
def test_markers(markup, expected):
    assert find_human_checks(markup) == expected


def test_words_in_the_text_of_a_posting_are_not_a_check():
    markup = ("<p>You will improve our reCAPTCHA and hCaptcha products.</p>"
              '<a href="https://hcaptcha.com/about">captcha</a>'
              '<meta content="We build Turnstile">')
    assert find_human_checks(markup) == ()


class _Frame:
    def __init__(self, html="", url="https://example.test/apply", names=(), error=None):
        self.html, self.url, self.names, self.error = html, url, list(names), error

    def content(self):
        if self.error:
            raise self.error
        return self.html

    def evaluate(self, script, arg):
        return self.names


class _Page:
    def __init__(self, *frames):
        self.frames = list(frames)


FORM = '<form><input type="file"></form>'


def test_a_readable_form_without_a_check_is_none():
    assert detect_human_check(_Page(_Frame(NO_CHECK))) is None


@pytest.mark.parametrize("page", [
    object(),                                              # not a page at all
    _Page(),                                               # no frames
    _Page(_Frame("")),                                     # empty
    _Page(_Frame("<h1>Not found</h1>")),                   # no application form
    _Page(_Frame(error=RuntimeError("closed"))),           # unreadable
    _Page(_Frame(FORM), _Frame(error=RuntimeError("x"))),  # one frame unreadable
], ids=["object", "no-frames", "empty", "no-form", "closed", "one-frame"])
def test_an_unknown_or_unreadable_page_counts_as_a_check(page):
    assert detect_human_check(page) == UNKNOWN


@pytest.mark.parametrize("frame, expected", [
    (_Frame(url="https://newassets.hcaptcha.com/captcha/v1/x"), "hcaptcha"),
    (_Frame(url="https://challenges.cloudflare.com/turnstile/v0/x"), "turnstile"),
    (_Frame(url="https://api.acme.example/captcha"), UNKNOWN),
    (_Frame(names=["grecaptcha"]), "recaptcha"),
], ids=["hcaptcha", "turnstile", "other", "window-name"])
def test_a_check_in_another_frame_or_in_the_window_is_found(frame, expected):
    assert detect_human_check(_Page(_Frame(FORM), frame)) == expected


def test_a_named_check_wins_over_an_unreadable_frame():
    page = _Page(_Frame(ASHBY), _Frame(error=RuntimeError("detached")))
    assert detect_human_check(page) == "recaptcha"


@pytest.mark.parametrize("html, expected", [
    (GREENHOUSE, "recaptcha"), (ASHBY, "recaptcha"), (NO_CHECK, None),
], ids=["greenhouse", "ashby", "no-check"])
def test_in_a_real_browser_reading_only(ui_browser, html, expected):
    context = ui_browser.new_context()
    try:
        url = "https://job-boards.greenhouse.io/figma/jobs/1"
        context.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html")
                      if route.request.url == url else route.abort())
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded")
        before = page.content()
        assert detect_human_check(page) == expected
        assert page.content() == before
    finally:
        context.close()


def test_the_module_only_reads():
    """Nothing in it can act on a page or reach the network."""
    tree = ast.parse(Path(human_check.__file__).read_text(encoding="utf-8"))
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    acting = {
        "click", "dblclick", "tap", "fill", "type", "press", "check", "uncheck", "hover",
        "focus", "select_option", "set_input_files", "dispatch_event", "goto", "reload",
        "route", "add_init_script", "add_script_tag", "set_content", "mouse", "keyboard",
    }
    assert not used & acting
    imported = {
        name.name for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)
        for name in node.names
    }
    assert imported == {"annotations", "logging", "re", "HTMLParser", "Any"}
    assert human_check._GLOBALS_JS == "names => names.filter(name => name in window)"
