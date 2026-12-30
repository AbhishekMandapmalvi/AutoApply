"""Request guard tests. No network: a fake transport, or a fake socket."""

from __future__ import annotations

import gzip
import io
import logging
import socket
import ssl
import threading
import time
import zlib
from datetime import timedelta
from email.utils import format_datetime
from urllib.parse import urlsplit

import pytest

from core import request_guard as rg
from core.clock import FakeClock, SystemClock
from core.request_guard import (
    BlockedAddress,
    ChallengeBlocked,
    DisallowedByRules,
    GuardResponse,
    RequestFailed,
    RequestGuard,
    ResponseTooLarge,
    RulesUnavailable,
)
from tests.real_fixtures import load_fixture, manifest_entry

PUBLIC_IP = "93.184.216.34"
ALLOW_ALL = (200, {}, b"User-agent: *\nAllow: /\n")
OK = (200, {}, b"ok")


class FakeTransport:
    """Answers by exact URL. A list is consumed in order, its last item repeating.
    An unknown robots.txt allows everything; any other unknown URL answers 200."""

    def __init__(self, routes=None, clock=None):
        self.routes = dict(routes or {})
        self.calls = []
        self.times = []
        self.clock = clock

    def __call__(self, url, headers, timeout, max_bytes):
        self.calls.append((url, dict(headers), timeout, max_bytes))
        if self.clock:
            self.times.append(self.clock.monotonic())
        answer = self.routes.get(url, ALLOW_ALL if url.endswith("/robots.txt") else OK)
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    @property
    def urls(self):
        return [c[0] for c in self.calls]


def make(routes=None, resolve=None):
    clock = FakeClock()
    transport = FakeTransport(routes, clock)
    guard = RequestGuard(transport=transport, clock=clock,
                         resolve_host=resolve or (lambda host: [PUBLIC_IP]))
    return guard, transport, clock


def saved_robots(platform, name):
    """The saved robots.txt response, as (origin, transport answer)."""
    entry = manifest_entry(platform, name)
    parts = urlsplit(entry["url"])
    body = load_fixture(platform, name).encode("utf-8")
    kind = "text/html" if entry["file"].endswith(".html") else "text/plain"
    return (f"{parts.scheme}://{parts.netloc}",
            (entry["http_status"], {"Content-Type": kind}, body))


def guard_for(platform, name):
    origin, answer = saved_robots(platform, name)
    guard, transport, clock = make({f"{origin}/robots.txt": answer})
    return origin, guard, transport, clock


def rules(text, path):
    guard, _, _ = make({"https://a.example/robots.txt": (200, {}, text.encode())})
    return guard.check(f"https://a.example{path}")


# -- clock ------------------------------------------------------------------

def test_fake_clock_advances_on_sleep():
    clock = FakeClock()
    start = clock.now()
    clock.sleep(2)
    clock.advance(3)
    assert clock.sleeps == [2]
    assert clock.monotonic() == 5
    assert clock.now() - start == timedelta(seconds=5)


def test_system_clock():
    clock = SystemClock()
    before = clock.monotonic()
    clock.sleep(-1)
    assert clock.monotonic() >= before
    assert clock.now().tzinfo is not None


# -- saved real robots files ------------------------------------------------

@pytest.mark.parametrize("platform,name,path,allowed", [
    ("greenhouse", "robots_api", "/v1/boards/figma/jobs", True),
    ("greenhouse", "robots_api", "/embed/job_app?for=figma", False),
    ("greenhouse", "robots_boards", "/figma", True),
    ("greenhouse", "robots_boards", "/embed/job_board", False),
    ("greenhouse", "robots_job_boards", "/figma/jobs/6238015004", True),
    ("ashby", "robots_jobs", "/linear", True),
    ("ashby", "robots_jobs", "/api/non-user-graphql", False),
    ("ashby", "robots_jobs", "/meeting/x", False),
    ("lever", "robots_api", "/v0/postings/spotify?mode=json", True),
    ("lever", "robots_jobs", "/spotify", True),
    ("workday", "robots_salesforce", "/External_Career_Site/job/x", True),
    ("workday", "robots_salesforce", "/refreshFacet/x", False),
    ("workday", "robots_salesforce", "/External_Career_Site/../refreshFacet/x", False),
    ("workday", "robots_salesforce", "/External_Career_Site/%2e%2e/refreshFacet/x", False),
    ("workday", "robots_salesforce", "/External_Career_Site/..%2frefreshFacet/x", False),
    ("workday", "robots_salesforce", "//refreshFacet/x", False),
    ("smartrecruiters", "robots_api", "/v1/companies/x/postings", False),
])
def test_saved_rules(platform, name, path, allowed):
    origin, guard, transport, _ = guard_for(platform, name)
    assert guard.check(origin + path).allowed is allowed
    assert transport.urls == [f"{origin}/robots.txt"]


def test_disallowed_path_is_refused_before_any_call_and_logged(caplog):
    origin, guard, transport, _ = guard_for("greenhouse", "robots_boards")
    with caplog.at_level(logging.INFO, "autoapply.guard"), pytest.raises(DisallowedByRules):
        guard.get(f"{origin}/embed/job_app?token=secret-value")
    assert transport.urls == [f"{origin}/robots.txt"]
    assert "path=/embed/job_app rule=Disallow: /embed/ outcome=refused" in caplog.text
    assert "host=boards.greenhouse.io" in caplog.text
    assert "secret-value" not in caplog.text


def test_401_robots_allows():
    origin, guard, _, _ = guard_for("ashby", "robots_api")
    decision = guard.check(f"{origin}/posting-api/job-board/linear")
    assert (decision.allowed, decision.rule) == (True, "robots_4xx")
    assert guard.get(f"{origin}/posting-api/job-board/linear").content == b"ok"


@pytest.mark.parametrize("name", ["robots_nvidia", "robots_adobe"])
def test_workday_challenge_refuses_the_host_for_24_hours(name):
    origin, guard, transport, clock = guard_for("workday", name)
    url = f"{origin}/Careers/job/x"
    with pytest.raises(ChallengeBlocked):
        guard.get(url)
    assert guard.check(url).rule == "challenge"
    with pytest.raises(ChallengeBlocked):
        guard.wait_turn(url)
    clock.advance(23 * 3600)
    with pytest.raises(ChallengeBlocked):
        guard.require(url)
    assert len(transport.calls) == 1 and clock.sleeps == []
    clock.advance(3601)
    with pytest.raises(ChallengeBlocked):
        guard.require(url)
    assert len(transport.calls) == 2


@pytest.mark.parametrize("status", [403, 429, 503])
def test_saved_challenge_page_on_a_normal_request_is_not_retried(status):
    _, (_, headers, body) = saved_robots("workday", "robots_nvidia")
    guard, transport, clock = make({"https://a.example/job": (status, headers, body)})
    with pytest.raises(ChallengeBlocked):
        guard.get("https://a.example/job")
    assert transport.urls.count("https://a.example/job") == 1
    assert clock.sleeps == [1.0]
    with pytest.raises(ChallengeBlocked):
        guard.get("https://a.example/other")
    assert len(transport.calls) == 2


@pytest.mark.parametrize("answer", [
    (200, {"Cf-Mitigated": "challenge"}, b"User-agent: *\nAllow: /\n"),
    (404, {"cf-mitigated": "Challenge"}, b""),
    (403, {"content-type": "text/html"}, b"<title>Just a moment...</title>"),
    (429, {}, b"<html>slow down</html>"),
])
def test_challenge_on_robots(answer):
    guard, _, _ = make({"https://a.example/robots.txt": answer})
    with pytest.raises(ChallengeBlocked):
        guard.require("https://a.example/x")


def test_200_page_with_captcha_widget_is_not_a_challenge():
    body = b'<html><script src="https://challenges.cloudflare.com/turnstile"></script></html>'
    guard, _, _ = make({"https://a.example/apply": (200, {}, body)})
    assert guard.get("https://a.example/apply").content == body


def test_both_lever_star_groups_are_merged():
    origin, (status, headers, body) = saved_robots("lever", "robots_jobs")
    assert body.count(b"User-agent: *") == 2
    # Raise the delay in the second group and add a rule there, so both are visible.
    changed = body.replace(b"Crawl-delay: 1", b"Crawl-delay: 7\nDisallow: /private")
    guard, _, clock = make({f"{origin}/robots.txt": (status, headers, changed)})
    assert guard.check(f"{origin}/spotify").crawl_delay == 7
    assert not guard.check(f"{origin}/private").allowed
    guard.get(f"{origin}/spotify")
    guard.get(f"{origin}/palantir")
    assert clock.sleeps == [7.0, 7.0]


# -- rule matching ----------------------------------------------------------

@pytest.mark.parametrize("text,path,allowed", [
    ("User-agent: *\nDisallow: /a\nAllow: /a/b\n", "/a/b", True),
    ("User-agent: *\nDisallow: /a\nAllow: /a/b\n", "/a/c", False),
    ("User-agent: *\nDisallow: /a\nAllow: /a\n", "/a", True),
    ("User-agent: *\nDisallow: /*.pdf$\n", "/x/y.pdf", False),
    ("User-agent: *\nDisallow: /*.pdf$\n", "/x/y.pdf?v=1", True),
    ("User-agent: *\nDisallow: /*?q=\n", "/search?q=1", False),
    ("User-agent: *\nDisallow: /a*b*c\n", "/a1b2c3", False),
    ("User-agent: *\nDisallow: /a*b*c\n", "/a1c2", True),
    ("User-agent: *\nDisallow: /exact$\n", "/exact", False),
    ("User-agent: *\nDisallow: /exact$\n", "/exactly", True),
    ("User-agent: *\nDisallow: /a*a$\n", "/a", True),
    ("User-agent: *\nDisallow: /caf\u00e9\n", "/caf%c3%a9", False),
    ("User-agent: *\nDisallow: /%61dmin\n", "/admin", False),
    ("User-agent: *\nDisallow: /a%2A\n", "/a*", False),
    ("User-agent: *\nDisallow: /pay$now\n", "/pay$now", False),
    ("User-agent: *\nDisallow: admin\n", "/admin", False),
    ("User-agent: *\nDisallow: /\nAllow: admin\n", "/admin", False),
    ("User-agent: *\nDisallow:\n", "/x", True),
    ("Disallow: /\n", "/x", True),
    ("User-agent: other\nDisallow: /\n", "/x", True),
    ("User-agent: *\nDisallow: /\nUser-agent: Job-Feed-Probe/0.1\nDisallow: /b\n", "/x", True),
    ("User-agent: a\nUser-agent: job-feed-probe\n\nDisallow: /x\n", "/x", False),
    ("\ufeffUser-agent: * # all\r\nDisallow: /x # no\r\nnonsense\r\n", "/x", False),
    ("User-agent: *\nContent-Signal: search=yes\nDisallow: /x\n", "/x", False),
    ("User-agent: *\nDisallow: /x\n", "/robots.txt", True),
])
def test_rule_matching(text, path, allowed):
    assert rules(text, path).allowed is allowed


@pytest.mark.parametrize("value,delay", [("2.5", 2.5), ("abc", 0), ("-3", 0), ("inf", 0)])
def test_crawl_delay_values(value, delay):
    assert rules(f"User-agent: *\nCrawl-delay: {value}\n", "/").crawl_delay == delay


def test_wildcards_do_not_backtrack():
    pattern = "/" + "*a" * 200 + "$"
    started = time.monotonic()
    assert rules(f"User-agent: *\nDisallow: {pattern}\n", "/" + "a" * 5000 + "b").allowed
    assert time.monotonic() - started < 2


# -- robots.txt fetching ----------------------------------------------------

@pytest.mark.parametrize("answer", [
    (500, {}, b""), (503, {}, b""), (429, {}, b"later"),
    TimeoutError(), ConnectionError(), RuntimeError(),
    (200, {"content-type": "text/html"}, b"hello"),
    (200, {}, b"  <!DOCTYPE html><html></html>"),
    (304, {}, b""), (302, {}, b""), (101, {}, b""),
    (302, {"location": "http://127.0.0.1/robots.txt"}, b""),
    (302, {"location": "file:///etc/passwd"}, b""),
])
def test_unclear_robots_refuses(answer):
    guard, transport, clock = make({"https://a.example/robots.txt": answer})
    with pytest.raises(RulesUnavailable):
        guard.get("https://a.example/x")
    assert transport.urls == ["https://a.example/robots.txt"]  # one attempt, no retry


@pytest.mark.parametrize("status", [400, 401, 403, 404, 410])
def test_robots_4xx_allows(status):
    guard, _, _ = make({"https://a.example/robots.txt": (status, {}, b"<html>no</html>")})
    assert guard.check("https://a.example/x").allowed


def test_failure_is_cached_five_minutes_then_refetched():
    guard, transport, clock = make(
        {"https://a.example/robots.txt": [(500, {}, b""), ALLOW_ALL]})
    url = "https://a.example/x"
    assert not guard.check(url).allowed
    clock.advance(299)
    assert not guard.check(url).allowed
    assert len(transport.calls) == 1
    clock.advance(2)
    assert guard.check(url).allowed


def test_rules_are_cached_a_day_and_expired_rules_never_allow():
    guard, transport, clock = make(
        {"https://a.example/robots.txt": [ALLOW_ALL, (500, {}, b"")]})
    url = "https://a.example/x"
    assert guard.check(url).allowed
    clock.advance(24 * 3600 - 1)
    assert guard.check(url).allowed
    assert len(transport.calls) == 1
    clock.advance(2)
    assert not guard.check(url).allowed


def test_robots_is_per_origin():
    guard, transport, _ = make()
    for url in ("https://a.example/", "http://a.example/", "https://a.example:8443/",
                "https://A.Example.:443/again"):
        guard.check(url)
    assert transport.urls == ["https://a.example/robots.txt", "http://a.example/robots.txt",
                              "https://a.example:8443/robots.txt"]


def test_robots_redirects_are_followed_up_to_five():
    hop = {f"https://a.example/r{i}": (301, {"location": f"/r{i + 1}"}, b"") for i in range(1, 5)}
    hop["https://a.example/robots.txt"] = (301, {"location": "/r1"}, b"")
    hop["https://a.example/r5"] = (200, {}, b"User-agent: *\nDisallow: /x\n")
    guard, _, _ = make(hop)
    assert not guard.check("https://a.example/x").allowed

    hop["https://a.example/r5"] = (301, {"location": "/r6"}, b"")
    guard, _, _ = make(hop)
    assert guard.check("https://a.example/y").rule == "robots_unavailable"


def test_challenge_after_a_robots_redirect_blocks_both_hosts():
    guard, _, _ = make({
        "https://a.example/robots.txt": (301, {"location": "https://b.example/robots.txt"}, b""),
        "https://b.example/robots.txt": (403, {"cf-mitigated": "challenge"}, b""),
    })
    assert guard.check("https://a.example/x").rule == "challenge"
    assert guard.check("https://b.example/x").rule == "challenge"


def test_only_the_first_500_kib_are_parsed_and_the_cut_line_is_dropped():
    head = b"User-agent: *\nDisallow: /x\n"
    padding = b"#" * (500 * 1024 - len(head) - len(b"\nAllow: /x/y")) + b"\n"
    body = head + padding + b"Allow: /x/yzzz\nDisallow: /late\n"
    guard, _, _ = make({"https://a.example/robots.txt": (200, {}, body)})
    assert not guard.check("https://a.example/x/yes").allowed
    assert guard.check("https://a.example/late").allowed


def test_oversized_robots_refuses():
    body = b"#" * (8 * 1024 * 1024 + 1)
    guard, _, _ = make({"https://a.example/robots.txt": (200, {}, body)})
    assert guard.check("https://a.example/x").rule == "robots_unavailable"


# -- addresses and URLs -----------------------------------------------------

@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "0.0.0.0",
    "100.64.0.1", "224.0.0.1", "240.0.0.1", "255.255.255.255", "::1", "::", "fe80::1%eth0",
    "fc00::1", "fec0::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::127.0.0.1",
    "64:ff9b::7f00:1", "2002:c0a8:101::", "2001:db8::1", "not-an-address",
])
def test_non_public_addresses_are_refused(address):
    guard, transport, _ = make(resolve=lambda host: [PUBLIC_IP, address])
    with pytest.raises(BlockedAddress):
        guard.check("https://a.example/x")
    assert transport.calls == []


@pytest.mark.parametrize("address", [PUBLIC_IP, "2606:4700::1111", "::ffff:93.184.216.34",
                                     "64:ff9b::5db8:d822"])
def test_public_addresses_are_allowed(address):
    guard, _, _ = make(resolve=lambda host: [address])
    assert guard.check("https://a.example/x").allowed


@pytest.mark.parametrize("url", [
    "ftp://a.example/", "file:///etc/passwd", "https://", "a.example/x",
    "https://user:pw@a.example/", "https://a.example:99999/", "https://a.example:0/",
    "https://a.example\\@127.0.0.1/", "https://a.exa mple/", "https://a.example/\r\nHost: x",
    "https://a%2eexample/", "http://127.0.0.1/", "http://[::1]/", "http://[::ffff:7f00:1]/",
])
def test_bad_urls_are_refused(url):
    guard, transport, _ = make()
    with pytest.raises(BlockedAddress):
        guard.check(url)
    assert transport.calls == []


def test_non_ascii_host_is_checked_in_its_ascii_form():
    seen = []

    def resolve(host):
        seen.append(host)
        return [PUBLIC_IP]

    guard, _, _ = make(resolve=resolve)
    guard.check("https://b\u00fccher.example/")
    assert seen[0] == "xn--bcher-kva.example"


@pytest.mark.parametrize("resolve", [lambda host: [], None])
def test_unresolvable_host_refuses(resolve):
    def fail(host):
        raise socket.gaierror()

    guard, transport, _ = make(resolve=resolve or fail)
    with pytest.raises(RulesUnavailable):
        guard.get("https://a.example/x")
    assert transport.calls == []


# -- get() ------------------------------------------------------------------

def test_user_agent_is_fixed_and_conditional_headers_are_sent():
    guard, transport, _ = make({"https://a.example/feed": (304, {"ETag": "v2"}, b"")})
    response = guard.get("https://a.example/feed", etag="v1", last_modified="yesterday",
                         headers={"user-agent": "someone", "Host": "x", "Accept": "text/json"},
                         timeout=90)
    assert response == GuardResponse(304, "https://a.example/feed", {"etag": "v2"}, b"", True)
    url, headers, timeout, _ = transport.calls[1]
    assert headers == {"Accept": "text/json", "User-Agent": "job-feed-probe/0.1",
                       "Accept-Encoding": "gzip", "If-None-Match": "v1",
                       "If-Modified-Since": "yesterday"}
    assert timeout == 90
    assert transport.calls[0][1]["User-Agent"] == rg.USER_AGENT == "job-feed-probe/0.1"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 300, 301, 600])
def test_other_statuses_fail_fast(status):
    guard, transport, clock = make({"https://a.example/x": (status, {}, b"no")})
    with pytest.raises(RequestFailed) as caught:
        guard.get("https://a.example/x?key=secret-value")  # default 200
        guard.get("https://a.example/x")
    assert caught.value.status == status
    assert "secret-value" not in str(caught.value)


@pytest.mark.parametrize("failure", [(429, {}, b""), (500, {}, b""), (599, {}, b""),
                                     TimeoutError("https://a.example/x?secret-value")])
def test_retries_three_times_with_backoff(failure, caplog):
    guard, transport, clock = make({"https://a.example/x": failure})
    with caplog.at_level(logging.DEBUG), pytest.raises(RequestFailed) as caught:
        guard.get("https://a.example/x")
    assert transport.urls.count("https://a.example/x") == 3
    assert clock.sleeps == [1.0, 2.0, 4.0]
    assert caught.value.status == (None if isinstance(failure, Exception) else failure[0])
    assert "secret-value" not in caplog.text
    assert caught.value.__cause__ is None


def test_retry_succeeds():
    guard, _, _ = make({"https://a.example/x": [(503, {}, b""), OK]})
    assert guard.get("https://a.example/x").status == 200


@pytest.mark.parametrize("value,wait", [("7", 7.0), ("3600", 60.0), ("junk", 2.0), ("0", None)])
def test_retry_after(value, wait):
    guard, _, clock = make({"https://a.example/x": [(429, {"Retry-After": value}, b""), OK]})
    guard.get("https://a.example/x")
    assert clock.sleeps == [1.0, wait or 1.0]  # never below the host interval


def test_retry_after_date():
    guard, _, clock = make()
    when = format_datetime(clock.now() + timedelta(seconds=30), usegmt=True)
    guard, transport, clock = make(
        {"https://a.example/x": [(429, {"retry-after": when}, b""), OK]})
    guard.get("https://a.example/x")
    assert clock.sleeps == [1.0, 29.0]


def test_back_off_after_a_final_429_applies_to_the_next_caller():
    guard, _, clock = make({"https://a.example/x": (429, {"retry-after": "50"}, b"")})
    with pytest.raises(RequestFailed):
        guard.get("https://a.example/x")
    clock.sleeps.clear()
    guard.get("https://a.example/y")
    assert clock.sleeps == [50.0]


def test_redirect_is_followed_and_checked():
    guard, transport, _ = make({
        "https://a.example/x": (302, {"Location": "https://b.example/y?z=1"}, b""),
    })
    response = guard.get("https://a.example/x",
                         headers={"Authorization": "t", "Cookie": "c", "Accept": "a"})
    assert response.url == "https://b.example/y?z=1"
    assert transport.urls == ["https://a.example/robots.txt", "https://a.example/x",
                              "https://b.example/robots.txt", "https://b.example/y?z=1"]
    assert "Authorization" not in transport.calls[-1][1]
    assert "Cookie" not in transport.calls[-1][1]
    assert transport.calls[-1][1]["Accept"] == "a"


def test_redirect_to_a_disallowed_path_is_not_requested():
    origin, answer = saved_robots("greenhouse", "robots_boards")
    guard, transport, _ = make({
        f"{origin}/robots.txt": answer,
        f"{origin}/figma": (301, {"location": "/embed/job_board?for=figma"}, b""),
    })
    with pytest.raises(DisallowedByRules):
        guard.get(f"{origin}/figma")
    assert transport.urls == [f"{origin}/robots.txt", f"{origin}/figma"]


@pytest.mark.parametrize("location", [
    "http://127.0.0.1/", "//[::1]/", "https://private.example/", "file:///etc/passwd",
    "https://[bad/",
])
def test_redirect_to_a_blocked_address_is_not_requested(location):
    guard, transport, _ = make(
        {"https://a.example/x": (302, {"location": location}, b"")},
        resolve=lambda host: ["10.0.0.1" if host == "private.example" else PUBLIC_IP])
    with pytest.raises(BlockedAddress):
        guard.get("https://a.example/x")
    assert len(transport.calls) == 2


def test_at_most_five_redirects():
    guard, transport, _ = make({"https://a.example/x": (307, {"location": "/x"}, b"")})
    with pytest.raises(RequestFailed):
        guard.get("https://a.example/x")
    assert transport.urls.count("https://a.example/x") == 6


def test_body_limit():
    guard, transport, _ = make({"https://a.example/x": (200, {}, b"12345")})
    assert guard.get("https://a.example/x", max_bytes=5).content == b"12345"
    with pytest.raises(ResponseTooLarge):
        guard.get("https://a.example/x", max_bytes=4)
    guard.get("https://a.example/y")
    assert transport.calls[-1][3] == 32 * 1024 * 1024
    transport.routes["https://a.example/big"] = (200, {}, b"x" * (1024 * 1024 + 1))
    with pytest.raises(ResponseTooLarge):
        guard.get("https://a.example/big", max_bytes=10)


def test_small_limit_does_not_hide_a_challenge():
    _, answer = saved_robots("workday", "robots_nvidia")
    guard, _, _ = make({"https://a.example/x": answer})
    with pytest.raises(ChallengeBlocked):
        guard.get("https://a.example/x", max_bytes=10)


def test_response_helpers():
    response = GuardResponse(200, "u", {"content-type": "a; charset=latin-1"}, b"\xe9")
    assert response.text() == "\u00e9"
    assert GuardResponse(200, "u", {"content-type": "a; charset=zz"}, b"a").text() == "a"
    assert GuardResponse(200, "u", {}, b'\xef\xbb\xbf{"a": 1}').json() == {"a": 1}
    with pytest.raises(ValueError):
        GuardResponse(200, "u", {}, b"<").json()


def test_saved_feed_round_trip():
    origin, guard, transport, _ = guard_for("greenhouse", "robots_api")
    url = f"{origin}/v1/boards/figma/jobs"
    body = gzip.compress(b"")  # the fake transport hands bytes through unchanged
    transport.routes[url] = (200, {}, body)
    assert guard.get(url).content == body


# -- pacing across threads --------------------------------------------------

def test_first_request_waits_after_robots_and_hosts_are_independent():
    guard, _, clock = make()
    guard.get("https://a.example/1")
    guard.get("https://a.example/2")
    assert clock.sleeps == [1.0, 1.0]
    clock.sleeps.clear()
    clock.advance(10)
    guard.wait_turn("https://a.example/3")
    guard.wait_turn("https://b.example/")
    assert clock.sleeps == []


def test_concurrent_callers_queue_instead_of_bursting():
    guard, transport, clock = make()
    errors = []

    def work(number):
        try:
            guard.get(f"https://a.example/{number}")
        except Exception as exc:  # reported below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    assert transport.urls.count("https://a.example/robots.txt") == 1
    assert len(clock.sleeps) == 20 and set(clock.sleeps) == {1.0}
    assert clock.monotonic() == 20


def test_concurrent_callers_real_clock(monkeypatch):
    monkeypatch.setattr(rg, "_MIN_INTERVAL", 0.05)
    stamps = []
    guard = RequestGuard(transport=FakeTransport(), resolve_host=lambda h: [PUBLIC_IP])

    def work():
        guard.wait_turn("https://a.example/")
        stamps.append(time.monotonic())

    threads = [threading.Thread(target=work) for _ in range(6)]
    started = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert time.monotonic() - started >= 0.24
    assert len(stamps) == 6


def test_waiter_is_refused_if_the_host_was_challenged_meanwhile():
    guard, _, clock = make()
    guard.wait_turn("https://a.example/")

    def sleep(seconds):
        guard._block(rg._parse_url("https://a.example/"))
        FakeClock.sleep(clock, seconds)

    clock.sleep = sleep
    with pytest.raises(ChallengeBlocked):
        guard.wait_turn("https://a.example/")


# -- default transport ------------------------------------------------------

class FakeSocket:
    def __init__(self, response):
        self.response = response
        self.sent = bytearray()
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def sendall(self, data):
        self.sent += data

    def makefile(self, *args, **kwargs):
        return io.BytesIO(self.response)

    def close(self):
        self.closed = True


def http_response(body=b"ok", status="200 OK", headers=(), length=True):
    lines = [f"HTTP/1.1 {status}", *headers]
    if length:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


@pytest.fixture
def wire(monkeypatch):
    """Replace the socket: `responses` in, `connected` and `sockets` out."""
    state = {"responses": [], "connected": [], "sockets": []}

    def connect(address, timeout):
        state["connected"].append((address, timeout))
        sock = FakeSocket(state["responses"].pop(0))
        state["sockets"].append(sock)
        return sock

    monkeypatch.setattr(rg.socket, "create_connection", connect)
    return state


def transport_for(resolve=lambda host: [PUBLIC_IP]):
    return rg._PinnedTransport(resolve, FakeClock())


def fetch(wire, response, max_bytes=1000, url="http://a.example/x?y=1"):
    wire["responses"].append(response)
    return transport_for()(url, {"User-Agent": rg.USER_AGENT}, 30.0, max_bytes)


def test_connects_to_the_checked_address_and_sends_the_host_name(wire):
    status, headers, body = fetch(wire, http_response(headers=["X-A: 1", "x-a: 2"]))
    assert (status, headers["x-a"], body) == (200, "1, 2", b"ok")
    assert wire["connected"] == [((PUBLIC_IP, 80), 10.0)]
    sent = bytes(wire["sockets"][0].sent)
    assert sent.startswith(b"GET /x?y=1 HTTP/1.1\r\n")
    assert b"Host: a.example\r\n" in sent and sent.count(b"Host:") == 1
    assert b"User-Agent: job-feed-probe/0.1\r\n" in sent
    assert wire["sockets"][0].closed


def test_tls_checks_the_certificate_against_the_host_name(wire, monkeypatch):
    names = []

    def wrap(self, sock, server_hostname=None):
        assert self.verify_mode == ssl.CERT_REQUIRED and self.check_hostname
        names.append(server_hostname)
        return sock

    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    fetch(wire, http_response(), url="https://a.example:8443/")
    assert names == ["a.example"]
    assert b"Host: a.example:8443\r\n" in wire["sockets"][0].sent


def test_dns_rebinding_is_refused_at_connect_time(wire):
    answers = iter([[PUBLIC_IP], [PUBLIC_IP], ["127.0.0.1"]])
    guard = RequestGuard(clock=FakeClock(), resolve_host=lambda host: next(answers))
    wire["responses"].append(http_response(b"User-agent: *\nAllow: /\n"))
    with pytest.raises(BlockedAddress):
        transport = guard._transport
        guard.check("http://a.example/x")
        transport("http://a.example/x", {}, 30.0, 100)
    assert len(wire["connected"]) == 1


def test_next_address_is_tried_when_one_fails(monkeypatch):
    tried = []

    def connect(address, timeout):
        tried.append(address[0])
        if len(tried) == 1:
            raise ConnectionRefusedError()
        return FakeSocket(http_response())

    monkeypatch.setattr(rg.socket, "create_connection", connect)
    transport = transport_for(lambda host: [PUBLIC_IP, "1.1.1.1"])
    assert transport("http://a.example/", {}, 30.0, 10)[0] == 200
    assert tried == [PUBLIC_IP, "1.1.1.1"]

    def refuse(address, timeout):
        raise ConnectionRefusedError()

    monkeypatch.setattr(rg.socket, "create_connection", refuse)
    with pytest.raises(ConnectionRefusedError):
        transport("http://a.example/", {}, 30.0, 10)


@pytest.mark.parametrize("encoding,compress", [
    ("gzip", gzip.compress), ("deflate", zlib.compress),
    ("gzip", lambda data: gzip.compress(data[:3]) + gzip.compress(data[3:]) + b"\0\0"),
], ids=["gzip", "deflate", "two-members"])
def test_compressed_bodies_are_decoded(wire, encoding, compress):
    data = b"hello world"
    status, headers, body = fetch(
        wire, http_response(compress(data), headers=[f"Content-Encoding: {encoding}"]))
    assert body == data and "content-encoding" not in headers


@pytest.mark.parametrize("payload", [
    gzip.compress(b"\0" * 20_000_000),
    gzip.compress(b"a" * 600) + gzip.compress(b"a" * 600),
], ids=["one-member", "two-members"])
def test_gzip_bomb_is_stopped(wire, payload):
    with pytest.raises(ResponseTooLarge):
        fetch(wire, http_response(payload, headers=["Content-Encoding: gzip"]))


@pytest.mark.parametrize("length", [True, False])
def test_large_body_stops_the_stream(wire, length):
    with pytest.raises(ResponseTooLarge):
        fetch(wire, http_response(b"x" * 500_000, length=length), max_bytes=100)


@pytest.mark.parametrize("response", [
    b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc",
    http_response(gzip.compress(b"hello")[:-6], headers=["Content-Encoding: gzip"]),
    http_response(b"not gzip", headers=["Content-Encoding: gzip"]),
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nab",
], ids=["short", "cut-gzip", "not-gzip", "cut-chunk"])
def test_broken_bodies_are_errors_not_truncated(wire, response):
    with pytest.raises(Exception) as caught:
        fetch(wire, response)
    assert not isinstance(caught.value, AssertionError)
    assert wire["sockets"][0].closed


def test_unknown_encoding(wire):
    headers = ["Content-Encoding: br"]
    with pytest.raises(RequestFailed):
        fetch(wire, http_response(headers=headers))
    assert fetch(wire, http_response(status="503 No", headers=headers))[::2] == (503, b"ok")


def test_challenge_header_refuses_without_reading_the_body(wire):
    status, headers, body = fetch(wire, http_response(
        b"x" * 5000, status="403 No", headers=["Cf-Mitigated: challenge"]), max_bytes=10)
    assert (status, body) == (403, b"")
    assert rg._is_challenge(status, headers, body)


def test_slow_body_hits_the_overall_deadline(wire):
    clock = FakeClock()
    transport = rg._PinnedTransport(lambda host: [PUBLIC_IP], clock)
    ticks = iter([0.0, 1000.0])
    clock.monotonic = lambda: next(ticks)
    wire["responses"].append(http_response())
    with pytest.raises(TimeoutError):
        transport("http://a.example/", {}, 30.0, 10)


def test_end_to_end_with_the_default_transport(wire):
    wire["responses"] += [
        http_response(gzip.compress(b"User-agent: *\nDisallow: /no\n"),
                      headers=["Content-Encoding: gzip"]),
        http_response(b'{"a": 1}'),
    ]
    guard = RequestGuard(clock=FakeClock(), resolve_host=lambda host: [PUBLIC_IP])
    assert guard.get("http://a.example/yes").json() == {"a": 1}
    with pytest.raises(DisallowedByRules):
        guard.get("http://a.example/no")


def test_default_resolver(monkeypatch):
    monkeypatch.setattr(rg.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", (PUBLIC_IP, 0))])
    assert rg._system_resolve("a.example") == [PUBLIC_IP]
