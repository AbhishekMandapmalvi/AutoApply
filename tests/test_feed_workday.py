"""Workday sitemap reader (#164): real saved files, plus small inline XML for edge cases."""

from __future__ import annotations

import pytest

from core.clock import FakeClock
from core.request_guard import DisallowedByRules, RequestFailed, RequestGuard, RulesUnavailable
from monitor.feeds.workday import TenantRefused, WorkdayReader, create_reader
from monitor.models import FeedError, FeedFormatError, Platform
from tests.real_fixtures import load_fixture, manifest_entry

HOST = "salesforce.wd12.myworkdayjobs.com"
BOARD = f"{HOST}/External_Career_Site"
SITE = f"https://{BOARD}"
SITEMAP = f"{SITE}/siteMap.xml"


class FakeTransport:
    """Serves the real rules file and the given answers by address."""

    def __init__(self, answers=None, rules=None):
        self.answers = {f"https://{HOST}/robots.txt": (
            200, {"Content-Type": "text/plain"},
            (rules or load_fixture("workday", "robots_salesforce")).encode())}
        self.answers.update(answers or {})
        self.requests: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout, max_bytes):
        self.requests.append((url, dict(headers)))
        return self.answers.get(url, (404, {}, b""))


def make_reader(transport) -> WorkdayReader:
    guard = RequestGuard(transport=transport, clock=FakeClock(),
                         resolve_host=lambda host: ["93.184.216.34"])
    return create_reader(guard)


def xml(body: str, root: str = "urlset") -> tuple[int, dict, bytes]:
    text = (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</{root}>')
    return 200, {"Content-Type": "application/xml"}, text.encode()


def url(loc: str, lastmod: str = "") -> str:
    modified = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
    return f"<url><loc>{loc}</loc>{modified}</url>"


def fetch(answer, board=BOARD, **kwargs):
    return make_reader(FakeTransport({SITEMAP: answer})).fetch(board, **kwargs)


def test_saved_sitemap_parses_every_entry():
    saved = load_fixture("workday", "sitemap_salesforce")
    transport = FakeTransport({SITEMAP: (200, {}, saved.encode())})

    result = make_reader(transport).fetch(BOARD)

    assert [u for u, _ in transport.requests] == [
        f"https://{HOST}/robots.txt", f"https://{HOST}/robots.txt", SITEMAP]
    assert len(result.postings) == saved.count("<loc>") == 100
    assert len({p.posting_id for p in result.postings}) == 100
    for posting in result.postings:
        assert posting.platform is Platform.WORKDAY
        assert posting.board_id == BOARD
        assert posting.url == posting.apply_url
        assert posting.url.startswith(f"{SITE}/job/")
        assert posting.url.endswith("_" + posting.posting_id)
        assert posting.title and posting.location and "_" not in posting.title
        assert posting.published_at is None and posting.updated_at is None
        assert posting.department == posting.description_text == ""


def test_a_sitemap_at_the_possible_limit_is_marked_partial():
    saved = load_fixture("workday", "sitemap_salesforce")
    assert fetch((200, {}, saved.encode())).partial is True
    assert fetch(xml(url(f"{SITE}/job/Paris/Analyst_JR1"))).partial is False


def test_what_the_address_loses_against_the_saved_posting_page():
    """The page holds the true title; the sitemap record can only approximate it."""
    saved = load_fixture("workday", "sitemap_salesforce")
    page_url = manifest_entry("workday", "job_salesforce")["url"]
    record = next(p for p in fetch((200, {}, saved.encode())).postings if p.url == page_url)

    assert record.title == "Principal Product Designer 3rd Party Connections - Productivity"
    assert ('content="Principal Product Designer, 3rd Party Connections - Productivity"'
            in load_fixture("workday", "job_salesforce"))
    assert record.location == "California - San Francisco"
    assert record.posting_id == "JR373318"


def test_address_forms_repeated_ids_and_other_addresses():
    body = "".join([
        url(f"{SITE}/job/Site-Lead---Night_R-1-2", "2026-03-04"),
        url(f"{SITE}/job/Paris/Caf%C3%A9-Manager_R2", "2026-03-04T10:00:00+02:00"),
        url(f"{SITE}/job/Lyon/Other-Name_R2", "not a date"),
        url(f"{SITE}/job/NoRequisition"),
        url(f"{SITE}/introduceYourself"),
        url(f"https://{HOST}/Other_Site/job/Paris/Elsewhere_R3"),
        url("https://example.com/External_Career_Site/job/Paris/Foreign_R4"),
        url(f"http://{HOST}/External_Career_Site/job/Paris/Plain_R5"),
    ])

    postings = fetch(xml(body)).postings

    assert [(p.posting_id, p.title, p.location, p.updated_at) for p in postings] == [
        ("R-1-2", "Site Lead - Night", "", "2026-03-04T00:00:00Z"),
        ("R2", "Café Manager", "Paris", "2026-03-04T08:00:00Z"),
        ("NoRequisition", "NoRequisition", "", None),
    ]


def test_shared_host_board_reads_only_its_own_tenant():
    host = "wd1.myworkdaysite.com"
    board = f"{host}/recruiting/acme/Careers"
    mine = f"https://{board}/siteMap.xml"
    other = f"https://{host}/recruiting/other/Careers/siteMap.xml"
    transport = FakeTransport()
    transport.answers = {
        f"https://{host}/robots.txt": (200, {}, f"Sitemap: {other}\nsitemap: {mine}\n".encode()),
        mine: xml(url(f"https://{board}/job/Paris/Cook_R1")
                  + url(f"https://{host}/recruiting/other/Careers/job/Paris/Cook_R2")),
    }

    assert [p.posting_id for p in make_reader(transport).fetch(board).postings] == ["R1"]


@pytest.mark.parametrize("board", [
    "example.com/site", "evilmyworkdayjobs.com/site", HOST, f"{HOST}/..", "a@b.myworkdayjobs.com/s",
])
def test_unusable_board_makes_no_request(board):
    transport = FakeTransport()
    with pytest.raises(FeedError):
        make_reader(transport).fetch(board)
    assert transport.requests == []


@pytest.mark.parametrize("rules", [
    "User-agent: *\nAllow: /\n",
    f"Sitemap: https://{HOST}/Slack/siteMap.xml\n",
    "Sitemap: https://example.com/External_Career_Site/siteMap.xml\n",
    f"Sitemap: http://{HOST}/External_Career_Site/siteMap.xml\n",
])
def test_no_sitemap_named_for_the_site_is_disallowed(rules):
    with pytest.raises(DisallowedByRules) as caught:
        make_reader(FakeTransport(rules=rules)).fetch(BOARD)
    assert caught.value.code == "disallowed_by_rules"


def test_site_name_is_compared_without_case():
    result = fetch(xml(url(f"{SITE}/job/Paris/Cook_R1")), board=f"{HOST}/external_career_site")
    assert [p.posting_id for p in result.postings] == ["R1"]


def test_rules_that_forbid_the_sitemap_stop_it():
    rules = f"Sitemap: {SITEMAP}\nUser-agent: *\nDisallow: /External_Career_Site/\n"
    transport = FakeTransport(rules=rules)
    with pytest.raises(DisallowedByRules):
        make_reader(transport).fetch(BOARD)
    assert SITEMAP not in [u for u, _ in transport.requests]


@pytest.mark.parametrize("tenant", ["nvidia", "adobe"])
def test_saved_human_check_ends_monitoring_without_a_retry(tenant):
    host = f"{tenant}.wd5.myworkdayjobs.com"
    transport = FakeTransport()
    transport.answers = {f"https://{host}/robots.txt": (
        429, {"Cf-Mitigated": "challenge", "Content-Type": "text/html"},
        load_fixture("workday", f"robots_{tenant}").encode())}

    with pytest.raises(TenantRefused) as caught:
        make_reader(transport).fetch(f"{host}/site")

    assert caught.value.code == "challenge_page"
    assert isinstance(caught.value, DisallowedByRules)
    assert len(transport.requests) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_refusal_status_on_the_sitemap_ends_monitoring(status):
    with pytest.raises(TenantRefused) as caught:
        fetch((status, {}, b""))
    assert caught.value.code == "request_failed"


@pytest.mark.parametrize("status", [404, 500])
def test_other_failures_are_only_a_failed_poll(status):
    with pytest.raises(RequestFailed) as caught:
        fetch((status, {}, b""))
    assert not isinstance(caught.value, DisallowedByRules)


def test_unavailable_rules_pass_through():
    transport = FakeTransport()
    transport.answers[f"https://{HOST}/robots.txt"] = (503, {}, b"")
    with pytest.raises(RulesUnavailable):
        make_reader(transport).fetch(BOARD)


def test_not_modified_and_validators():
    transport = FakeTransport({SITEMAP: (304, {}, b"")})

    result = make_reader(transport).fetch(BOARD, etag='"v1"', last_modified="Mon")

    assert result.not_modified and result.etag == '"v1"' and result.last_modified == "Mon"
    sent = transport.requests[-1][1]
    assert (sent["If-None-Match"], sent["If-Modified-Since"]) == ('"v1"', "Mon")


@pytest.mark.parametrize("body", [
    b"not xml",
    b"<html><body/></html>",
    b'<!DOCTYPE urlset [<!ENTITY a "b">]><urlset/>',
    "<urlset/>".encode("utf-16"),
    b'<?xml version="1.0" encoding="nope"?><urlset/>',
    b"<urlset/>",
])
def test_unreadable_or_empty_sitemap_is_an_error_not_an_empty_board(body):
    with pytest.raises(FeedFormatError):
        fetch((200, {}, body))


def index(*children: str) -> tuple[int, dict, bytes]:
    return xml("".join(f"<sitemap><loc>{c}</loc></sitemap>" for c in children), "sitemapindex")


def test_sitemap_index_is_followed_one_level():
    one, two = f"{SITE}/one.xml", f"{SITE}/two.xml"
    transport = FakeTransport({
        SITEMAP: (200, {"ETag": '"i"'}, index(one, two)[2]),
        one: xml(url(f"{SITE}/job/A/Cook_R1")),
        two: xml(url(f"{SITE}/job/B/Baker_R2")),
    })

    result = make_reader(transport).fetch(BOARD)

    assert [p.posting_id for p in result.postings] == ["R1", "R2"]
    assert result.etag is None


@pytest.mark.parametrize(("answer", "error"), [
    (index(f"{SITE}/one.xml", f"{SITE}/missing.xml"), RequestFailed),
    (index(f"{SITE}/one.xml", "https://example.com/two.xml"), FeedFormatError),
    (index(SITEMAP), FeedFormatError),
    (index(*[f"{SITE}/one.xml"] * 11), FeedFormatError),
    (index(), FeedFormatError),
])
def test_an_index_that_cannot_be_read_in_full_returns_nothing(answer, error):
    transport = FakeTransport({SITEMAP: answer,
                               f"{SITE}/one.xml": xml(url(f"{SITE}/job/A/Cook_R1"))})
    with pytest.raises(error):
        make_reader(transport).fetch(BOARD)
