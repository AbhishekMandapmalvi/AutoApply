"""Lever feed reader tests. No network: a real guard over a fake transport."""

from __future__ import annotations

import json

import pytest

from core.clock import FakeClock
from core.request_guard import (
    ChallengeBlocked,
    DisallowedByRules,
    RequestFailed,
    RequestGuard,
)
from monitor.feeds.lever import LeverReader, create_reader
from monitor.models import BoardNotFound, FeedFormatError, Platform
from tests.real_fixtures import load_fixture

ROBOTS_URL = "https://api.lever.co/robots.txt"


def feed_url(board: str) -> str:
    return f"https://api.lever.co/v0/postings/{board}?mode=json"


class FakeTransport:
    def __init__(self, clock, answers):
        self.clock = clock
        self.answers = answers
        self.calls = []  # (url, headers, monotonic time)

    def __call__(self, url, headers, timeout, max_bytes):
        self.calls.append((url, dict(headers), self.clock.monotonic()))
        return self.answers[url]


def make(board="acme", status=200, body=b"[]", headers=None, robots=None):
    clock = FakeClock()
    robots = robots or load_fixture("lever", "robots_api")
    transport = FakeTransport(clock, {
        ROBOTS_URL: (200, {"content-type": "text/plain"}, robots.encode()),
        feed_url(board): (status, headers or {"content-type": "application/json"}, body),
    })
    guard = RequestGuard(transport=transport, clock=clock,
                         resolve_host=lambda host: ["93.184.216.34"])
    return LeverReader(guard), transport, clock


def saved(name):
    return json.dumps(load_fixture("lever", name)).encode()


def one(**changes):
    item = {"id": "p1", "text": "Role", "hostedUrl": "https://jobs.lever.co/acme/p1"}
    item.update(changes)
    reader, _, _ = make(body=json.dumps([item]).encode())
    return reader.fetch("acme").postings[0]


def test_saved_feed_parses_into_posting_records():
    raw = load_fixture("lever", "jobs_palantir")
    reader, _, _ = make("palantir", body=saved("jobs_palantir"),
                        headers={"etag": 'W/"v1"', "last-modified": "yesterday"})

    result = reader.fetch("palantir")

    assert (result.etag, result.last_modified, result.not_modified) == (
        'W/"v1"', "yesterday", False)
    assert [p.posting_id for p in result.postings] == [item["id"] for item in raw]
    for record, item in zip(result.postings, raw, strict=True):
        assert record.platform is Platform.LEVER
        assert record.board_id == "palantir"
        assert record.title == item["text"].strip()
        assert record.url == item["hostedUrl"]
        assert record.apply_url == item["applyUrl"]
        assert record.location == item["categories"]["location"]
        assert record.department == item["categories"]["team"]
        assert record.published_at.endswith("Z") and record.updated_at is None
        for heading in (entry["text"].split() for entry in item["lists"]):
            assert " ".join(heading) in record.description_text
        assert "<li>" not in record.description_text
        assert "<div" not in record.description_text
    first = result.postings[0]
    assert first.remote is False
    assert first.salary_text is None
    assert "Provide administrative support" in first.description_text


def test_empty_list_means_no_board():
    reader, _, _ = make("spotify", body=saved("jobs_spotify"))
    with pytest.raises(BoardNotFound):
        reader.fetch("spotify")


def test_404_means_no_board():
    reader, _, _ = make(status=404, body=b'{"ok":false}')
    with pytest.raises(BoardNotFound):
        reader.fetch("acme")


@pytest.mark.parametrize("board", ["", ".", ".."])
def test_unusable_board_name_makes_no_request(board):
    reader, transport, _ = make()
    with pytest.raises(BoardNotFound):
        reader.fetch(board)
    assert transport.calls == []


def test_board_name_cannot_change_the_path():
    reader, transport, _ = make("a%2F..%3Fx")
    with pytest.raises(BoardNotFound):
        reader.fetch("a/..?x")
    assert transport.calls[-1][0] == feed_url("a%2F..%3Fx")


def test_crawl_delay_is_honoured_between_requests():
    robots = load_fixture("lever", "robots_api").replace("Crawl-delay: 1", "Crawl-delay: 5")
    reader, transport, clock = make(body=saved("jobs_palantir"), robots=robots)

    reader.fetch("acme")
    reader.fetch("acme")

    times = [when for _, _, when in transport.calls]
    assert len(times) == 3  # rules once, then two feeds
    assert all(later - earlier >= 5 for earlier, later in zip(times, times[1:], strict=False))
    assert sum(clock.sleeps) >= 10


def test_saved_rules_give_one_second_between_requests():
    reader, transport, _ = make(body=saved("jobs_palantir"))
    reader.fetch("acme")
    reader.fetch("acme")
    times = [when for _, _, when in transport.calls]
    assert all(later - earlier >= 1 for earlier, later in zip(times, times[1:], strict=False))


def test_rules_refusal_passes_through():
    reader, transport, _ = make(robots="User-agent: *\nDisallow: /\n")
    with pytest.raises(DisallowedByRules):
        reader.fetch("acme")
    assert [url for url, _, _ in transport.calls] == [ROBOTS_URL]


@pytest.mark.parametrize(("status", "headers", "error"), [
    (403, {"cf-mitigated": "challenge"}, ChallengeBlocked),
    (400, {}, RequestFailed),
])
def test_other_guard_errors_pass_through(status, headers, error):
    reader, _, _ = make(status=status, headers=headers, body=b"")
    with pytest.raises(error):
        reader.fetch("acme")


def test_not_modified_keeps_the_validators():
    reader, transport, _ = make(status=304, body=b"", headers={"x": "y"})

    result = reader.fetch("acme", etag='"v1"', last_modified="then")

    assert result.not_modified and result.postings == ()
    assert (result.etag, result.last_modified) == ('"v1"', "then")
    sent = {k.lower(): v for k, v in transport.calls[-1][1].items()}
    assert sent["if-none-match"] == '"v1"'
    assert sent["if-modified-since"] == "then"


@pytest.mark.parametrize("body", [
    b"<html></html>",
    b'[{"id": "p1", "text": "Ro',
    b'{"ok": false}',
    b'["x"]',
    b'[{"id": "p1", "text": "Role"}]',
    b'[{"id": "p1", "text": "Role", "hostedUrl": "javascript:alert(1)"}]',
    b'[{"id": "p1", "text": "Role", "hostedUrl": "https://x.example/1"}, {"id": "p2"}]',
])
def test_malformed_feed_is_never_returned_in_part(body):
    reader, _, _ = make(body=body)
    with pytest.raises(FeedFormatError):
        reader.fetch("acme")


def test_optional_fields_may_be_absent():
    record = one()
    assert record.apply_url == record.url
    assert (record.location, record.department, record.description_text) == ("", "", "")
    assert record.published_at is None and record.salary_text is None
    assert record.remote is None


def test_html_is_used_when_there_is_no_plain_text():
    record = one(description="<div>One &amp; two</div><script>bad()</script>",
                 additional="<p>End</p>")
    assert record.description_text == "One & two\n\nEnd"


def test_locations_department_remote_and_date():
    record = one(categories={"location": "A", "allLocations": ["A", "B"],
                             "department": "D", "team": "T"},
                 workplaceType="remote", createdAt=0)
    assert (record.location, record.department) == ("A; B", "D")
    assert record.remote is True
    assert record.published_at == "1970-01-01T00:00:00Z"
    assert one(createdAt=10**30).published_at is None


@pytest.mark.parametrize(("changes", "expected"), [
    ({"salaryRange": {"min": 100000, "max": 150000, "currency": "USD",
                      "interval": "per-year-salary"}}, "USD 100,000 - 150,000 per year"),
    ({"salaryRange": {"min": 50, "currency": "EUR"}}, "EUR 50"),
    ({"salaryRange": {}, "salaryDescriptionPlain": " Competitive "}, "Competitive"),
    ({"salaryRange": None}, None),
])
def test_salary_text(changes, expected):
    assert one(**changes).salary_text == expected


def test_create_reader():
    guard = RequestGuard()
    reader = create_reader(guard)
    assert isinstance(reader, LeverReader) and reader.guard is guard
