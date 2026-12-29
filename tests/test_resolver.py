"""Platform resolver (#136): real request guard, saved responses, no network."""

from __future__ import annotations

import json

import pytest

from core.clock import FakeClock
from core.request_guard import RequestGuard
from monitor.models import Platform
from monitor.resolver import InvalidTarget, Resolver
from tests.real_fixtures import load_fixture

GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{}"
LEVER = "https://api.lever.co/v0/postings/{}?mode=json"
ALL = frozenset({"greenhouse", "ashby", "lever"})


def _body(platform, name):
    data = load_fixture(platform, name)
    return (data if isinstance(data, str) else json.dumps(data)).encode()


ROBOTS = {
    "https://boards-api.greenhouse.io/robots.txt": (200, _body("greenhouse", "robots_api")),
    "https://api.ashbyhq.com/robots.txt": (401, _body("ashby", "robots_api")),
    "https://api.lever.co/robots.txt": (200, _body("lever", "robots_api")),
}
# Starting boards with no saved list of their own answer with another saved list of
# the same platform: the resolver reads only the shape and the number of postings.
BOARDS = {
    **{GH.format(b): _body("greenhouse", "jobs_figma")
       for b in ("figma", "stripe", "databricks", "coinbase")},
    GH.format("anthropic"): _body("greenhouse", "jobs_anthropic"),
    ASHBY.format("openai"): _body("ashby", "jobs_notion"),
    ASHBY.format("notion"): _body("ashby", "jobs_notion"),
    ASHBY.format("linear"): _body("ashby", "jobs_linear"),
    LEVER.format("palantir"): _body("lever", "jobs_palantir"),
    LEVER.format("spotify"): _body("lever", "jobs_spotify"),
}


class Web:
    """Fake transport: saved responses, 404 for everything else."""

    def __init__(self, **overrides):
        self.responses = {**ROBOTS, **{u: (200, b) for u, b in BOARDS.items()}}
        self.responses.update(overrides.get("responses", {}))
        self.requests: list[str] = []

    def __call__(self, url, headers, timeout, max_bytes):
        self.requests.append(url)
        status, body = self.responses.get(url, (404, b'{"ok": false}'))
        kind = "text/plain" if url.endswith("robots.txt") else "application/json"
        return status, {"content-type": kind}, body

    @property
    def feeds(self):
        return [u for u in self.requests if not u.endswith("robots.txt")]


def make(web=None, supported=ALL):
    web = web or Web()
    guard = RequestGuard(transport=web, clock=FakeClock(),
                         resolve_host=lambda host: ["93.184.216.34"])
    return Resolver(guard, supported), web


def summary(result):
    return (result.platform, result.board_id, result.status, result.needs_sign_in,
            result.reason_code, result.found_by)


FEED_COMPANIES = [
    ("Stripe", "https://job-boards.greenhouse.io/stripe", Platform.GREENHOUSE, "stripe"),
    ("Anthropic", "https://boards.greenhouse.io/anthropic", Platform.GREENHOUSE, "anthropic"),
    ("Databricks", GH.format("databricks"), Platform.GREENHOUSE, "databricks"),
    ("Coinbase", "https://boards.greenhouse.io/embed/job_board?for=coinbase",
     Platform.GREENHOUSE, "coinbase"),
    ("Figma", "https://job-boards.greenhouse.io/figma/jobs/6238015004",
     Platform.GREENHOUSE, "figma"),
    ("OpenAI", "https://jobs.ashbyhq.com/openai", Platform.ASHBY, "openai"),
    ("Notion", "jobs.ashbyhq.com/notion", Platform.ASHBY, "notion"),
    ("Linear", load_fixture("ashby", "jobs_linear")["jobs"][0]["jobUrl"],
     Platform.ASHBY, "linear"),
    ("Palantir", "https://jobs.lever.co/palantir/", Platform.LEVER, "palantir"),
]


@pytest.mark.parametrize("name,url,platform,board", FEED_COMPANIES)
def test_starting_company_by_url(name, url, platform, board):
    resolver, web = make()
    assert summary(resolver.resolve(url)) == (platform, board, "supported", False, None, "url")
    assert len(web.feeds) == 1


@pytest.mark.parametrize("name,url,platform,board", FEED_COMPANIES)
def test_starting_company_by_name_is_marked_as_a_guess(name, url, platform, board):
    resolver, _ = make()
    assert summary(resolver.resolve(name)) == (
        platform, board, "supported", False, None, "name_guess")


@pytest.mark.parametrize("url,board", [
    ("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/",
     "nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"),
    ("https://adobe.wd5.myworkdayjobs.com/en-US/external_experienced/job/x_R1",
     "adobe.wd5.myworkdayjobs.com/external_experienced"),
    ("https://wd5.myworkdaysite.com/recruiting/acme/Careers",
     "wd5.myworkdaysite.com/recruiting/acme/Careers"),
    ("https://acme.wd1.myworkdayjobs.com/", None),
])
def test_workday_needs_sign_in_and_is_never_requested(url, board):
    resolver, web = make()
    assert summary(resolver.resolve(url)) == (
        Platform.WORKDAY, board, "not_yet_supported", True, "workday_from_m6", "url")
    assert web.requests == []


@pytest.mark.parametrize("url", [
    "https://example.com/careers",
    "https://jobs.eu.lever.co/acme",
    "https://jobs.lever.co/",
    "https://boards.greenhouse.io/embed/job_board",
    "https://api.ashbyhq.com/other/thing",
    "https://jobs.ashbyhq.com/%2e%2e",
    "https://boards.greenhouse.io.example.com/stripe",
])
def test_other_sites_are_not_fetched(url):
    resolver, web = make()
    result = resolver.resolve(url)
    assert (result.status, result.reason_code, result.platform) == (
        "not_yet_supported", "unknown_platform", None)
    assert web.requests == []


def test_a_url_is_never_replaced_by_a_guess():
    resolver, web = make()
    result = resolver.resolve("https://boards.greenhouse.io/nosuchboard")
    assert summary(result) == (Platform.GREENHOUSE, "nosuchboard", "not_yet_supported",
                               False, "request_failed", "url")
    assert web.feeds == [GH.format("nosuchboard")]


def test_guess_order_and_word_joining():
    resolver, web = make()
    result = resolver.resolve("Acme  Labs, Inc")
    assert (result.status, result.reason_code, result.found_by) == (
        "not_yet_supported", "unknown_platform", "")
    assert web.feeds == [url.format(b) for url in (GH, ASHBY, LEVER)
                         for b in ("acmelabsinc", "acme-labs-inc")]


@pytest.mark.parametrize("name", ["Spotify", "???"])
def test_lever_empty_list_or_unusable_name_is_no_board(name):
    resolver, _ = make()
    assert resolver.resolve(name).reason_code == "unknown_platform"
    assert resolver.resolve("https://jobs.lever.co/spotify").reason_code == "request_failed"


def test_a_board_with_postings_beats_an_empty_one():
    empty = (200, b'{"jobs": []}')
    resolver, _ = make(Web(responses={GH.format("linear"): empty}))
    assert resolver.resolve("Linear").platform == Platform.ASHBY

    resolver, _ = make(Web(responses={GH.format("quiet"): empty}))
    assert summary(resolver.resolve("Quiet")) == (
        Platform.GREENHOUSE, "quiet", "supported", False, None, "name_guess")


def test_only_supported_platforms_are_tried():
    resolver, web = make(supported={"ashby"})
    result = resolver.resolve("https://jobs.lever.co/palantir")
    assert (result.platform, result.status) == (Platform.LEVER, "not_yet_supported")
    assert resolver.resolve("Figma").status == "not_yet_supported"
    assert web.feeds == [ASHBY.format("figma")]


def test_workday_with_a_reader_is_supported():
    resolver, _ = make(supported={"workday"})
    result = resolver.resolve("https://acme.wd1.myworkdayjobs.com/site")
    assert (result.status, result.needs_sign_in, result.reason_code) == (
        "supported", True, None)


@pytest.mark.parametrize("target", ["https://jobs.ashbyhq.com/linear", "Linear"])
def test_disallowed_path_is_never_requested(target):
    closed = (200, b"User-agent: *\nDisallow: /\n")
    web = Web(responses={url: closed for url in ROBOTS})
    resolver, _ = make(web)
    result = resolver.resolve(target)
    assert (result.status, result.reason_code) == ("not_yet_supported", "disallowed_by_rules")
    assert web.feeds == []


def test_a_guard_refusal_stops_guessing():
    web = Web(responses={"https://boards-api.greenhouse.io/robots.txt": (503, b"")})
    resolver, _ = make(web)
    assert resolver.resolve("Linear").reason_code == "rules_unavailable"
    assert web.feeds == []


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"other": 1}'])
def test_an_answer_that_is_not_a_feed(body):
    web = Web(responses={GH.format("figma"): (200, body)})
    resolver, _ = make(web)
    result = resolver.resolve("Figma")
    assert (result.status, result.reason_code) == ("not_yet_supported", "request_failed")
    assert web.feeds == [GH.format("figma")]


def test_never_raises():
    class Broken:
        def get(self, url, **kwargs):
            raise RuntimeError("boom")

    result = Resolver(Broken(), ALL).resolve("Figma")
    assert (result.status, result.reason_code) == ("not_yet_supported", "request_failed")


@pytest.mark.parametrize("value,expected", [
    ("  Figma  ", "Figma"),
    ("Monday.com", "Monday.com"),
    ("Acme: Robotics", "Acme: Robotics"),
    ("3M", "3M"),
    ("http://example.com/jobs", "http://example.com/jobs"),
    ("jobs.lever.co/palantir", "jobs.lever.co/palantir"),
])
def test_validate_accepts(value, expected):
    assert Resolver.validate(value) == expected


@pytest.mark.parametrize("value", [
    "", "   ", None, "x" * 201, "https://example.com/" + "x" * 2000,
    "ftp://example.com/x", "file:///etc/passwd", "javascript:alert(1)", "mailto:a@b.c",
    "https://", "https://user@example.com/", "https://example.com:99999/",
    "https://exa mple.com/", "https://example.com\\@10.0.0.1/", "https://[::1/",
])
def test_validate_refuses(value):
    with pytest.raises(InvalidTarget) as error:
        Resolver.validate(value)
    assert error.value.code == "invalid_url"


@pytest.mark.parametrize("value", [
    "http://localhost:5000/", "http://app.localhost/", "http://printer.local/",
    "http://127.0.0.1/", "http://127.1/", "http://2130706433/", "http://0x7f000001/",
    "http://10.0.0.8/", "https://192.168.1.1/jobs", "http://169.254.169.254/latest",
    "http://0.0.0.0/", "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://[fd00::1]/",
    "127.0.0.1", "localhost", "192.168.1.1/careers", "http://999.999.999.999/",
])
def test_private_and_loopback_are_refused_without_requests(value):
    with pytest.raises(InvalidTarget):
        Resolver.validate(value)
    resolver, web = make()
    result = resolver.resolve(value)
    assert (result.status, result.reason_code) == ("not_yet_supported", "blocked_address")
    assert web.requests == []


def test_invalid_input_resolves_without_requests():
    resolver, web = make()
    assert resolver.resolve("ftp://example.com").reason_code == "unknown_platform"
    assert web.requests == []


def test_feed_host_that_resolves_privately_is_blocked():
    web = Web()
    guard = RequestGuard(transport=web, clock=FakeClock(),
                         resolve_host=lambda host: ["10.0.0.1"])
    assert Resolver(guard, ALL).resolve("Figma").reason_code == "blocked_address"
    assert web.requests == []
